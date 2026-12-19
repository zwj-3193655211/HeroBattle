"""用祈福规则教师做示范学习，为 PPO 注入「防守/祈福 → 1100 金 → 神装」记忆。

收集三类对局中的教师轨迹：
  - 教师自对弈：最密集地展示连续祈福、攒钱和购买神装
  - 教师 vs 随机：覆盖更多合法动作与局面
  - 教师 vs 初始 checkpoint：覆盖对手会主动进攻、打断祈福的局面

教师会在 1100 金示范泰坦之心或攻防混合的荆棘护盾，也会示范健康刺客提前购买
700 金命运圣剑的路线。

随后对动作头与购买头做带权行为克隆（祈福动作与神装购买加权），保存为新的
PPO checkpoint，后续仍由 `sim/train_ppo.py` 在真实胜负奖励下继续精修。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn.functional as F
from torch.distributions import Categorical

REPO_DIR = Path(__file__).resolve().parent.parent
if str(REPO_DIR) not in sys.path:
    sys.path.insert(0, str(REPO_DIR))

from sim.bridge import WorkerBridge
from sim.combos import load_combo_sampler
from sim.human_data import HumanDataset, load_human_dataset
from sim.ppo_model import ActorCritic, load_checkpoint, save_checkpoint
from sim.scripted_counter import scripted_counter_actions
from sim.scripted_prayer import PRAY, scripted_prayer_actions

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

BUY_TITAN_HEART = 7
BUY_THORN_SHIELD = 8
GOD_BUYS = (BUY_TITAN_HEART, BUY_THORN_SHIELD)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="用祈福规则教师做行为克隆预训练")
    p.add_argument("--init", required=True, help="初始 PPO checkpoint")
    p.add_argument("--out", required=True, help="输出目录")
    p.add_argument(
        "--teacher-kind",
        choices=["prayer", "counter"],
        default="prayer",
        help="示范教师：prayer=旧祈福神装教师，counter=先格挡技能、后段祈福买装的反打教师",
    )
    p.add_argument("--envs", type=int, default=64)
    p.add_argument("--steps", type=int, default=32768, help="采集的教师决策步数")
    p.add_argument("--epochs", type=int, default=12)
    p.add_argument("--batch", type=int, default=512)
    p.add_argument("--lr", type=float, default=3e-4)
    p.add_argument("--seed", type=int, default=20261410)
    p.add_argument("--device", choices=["auto", "cpu", "cuda"], default="cpu")
    p.add_argument("--combos", default=str(REPO_DIR / "sim" / "combos.json"))
    p.add_argument("--combo-explore", type=float, default=0.0)
    p.add_argument("--teacher-self-prob", type=float, default=0.55)
    p.add_argument("--random-opponent-prob", type=float, default=0.25)
    p.add_argument("--model-opponent-prob", type=float, default=0.20)
    p.add_argument("--pray-weight", type=float, default=2.0)
    p.add_argument("--god-buy-weight", type=float, default=3.0)
    p.add_argument("--action-weight", type=float, default=1.0, help="行为克隆行动损失系数；0 表示只训练购买头")
    p.add_argument("--buy-weight", type=float, default=1.0, help="行为克隆购买损失系数")
    p.add_argument(
        "--include-model-demos",
        action="store_true",
        help="把初始模型对手的决策也作为旧策略示范，保留低金币时的买装习惯",
    )
    p.add_argument(
        "--old-buy-max-gold",
        type=float,
        default=899.0,
        help="旧策略购买示范仅在此金币以下参与购买损失；默认 <900 才学习旧买装，900 起由教师教囤神装",
    )
    p.add_argument(
        "--teacher-buy-min-gold",
        type=float,
        default=900.0,
        help="有旧模型示范时，教师只在达到此金币后参与购买监督，避免用教师低金购买覆盖旧策略",
    )
    p.add_argument("--old-demo-weight", type=float, default=1.0, help="旧策略示范样本权重")
    p.add_argument(
        "--freeze-trunk",
        action="store_true",
        help="冻结共享主干与价值头，只训练动作头/购买头，尽量保留原策略战力",
    )
    p.add_argument("--pray-bias", type=float, default=0.0, help="初始化时给祈福动作 logit 加偏置")
    p.add_argument(
        "--human-data",
        type=str,
        default="",
        help="真人陪练 JSONL；作为独立、低权重的动作/购买辅助损失纳入行为克隆",
    )
    p.add_argument(
        "--human-action-coef",
        type=float,
        default=0.25,
        help="真人动作交叉熵的独立损失系数",
    )
    p.add_argument(
        "--human-buy-coef",
        type=float,
        default=0.25,
        help="真人购买交叉熵的独立损失系数",
    )
    p.add_argument(
        "--human-legacy-weight",
        type=float,
        default=0.35,
        help="旧规则真人样本的权重；新规则记录的权重固定为 1",
    )
    p.add_argument(
        "--prior-kl",
        type=float,
        default=0.0,
        help="动作头相对初始 checkpoint 的 KL 约束系数；用于保留原强策略、只注入祈福习惯",
    )
    p.add_argument(
        "--buy-prior-kl",
        type=float,
        default=0.0,
        help="购买头相对初始 checkpoint 的 KL 约束系数",
    )
    p.add_argument(
        "--low-gold-buy-kl",
        type=float,
        default=0.0,
        help="金币低于教师接管阈值时，购买头相对初始 checkpoint 的分布 KL 系数；用于保住旧策略的常规买装习惯",
    )
    p.add_argument("--node", default=None)
    return p.parse_args()


def resolve_device(name: str) -> torch.device:
    if name == "cuda" or (name == "auto" and torch.cuda.is_available()):
        return torch.device("cuda")
    return torch.device("cpu")


def unpack_results(results: list[dict[str, Any]]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    obs = np.asarray([r["obs"] for r in results], dtype=np.float32)
    action_mask = np.asarray([r["mask"] for r in results], dtype=np.float32)
    item_buy_mask = np.asarray([r["buyMask"] for r in results], dtype=np.float32)
    buy_mask = np.concatenate(
        [np.ones((item_buy_mask.shape[0], item_buy_mask.shape[1], 1), dtype=np.float32), item_buy_mask],
        axis=2,
    )
    return obs, action_mask, buy_mask


def compact_action(action_idx: int, buy_idx: int, actions: list[str]) -> Any:
    action = actions[int(action_idx)]
    if buy_idx <= 0:
        return action
    return {"action": action, "buys": [int(buy_idx) - 1]}


def random_actions(
    action_mask: np.ndarray,
    buy_mask: np.ndarray,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    n = action_mask.shape[0]
    actions = np.zeros(n, dtype=np.int64)
    buys = np.zeros(n, dtype=np.int64)
    for i in range(n):
        legal_a = np.flatnonzero(action_mask[i] > 0.5)
        actions[i] = int(rng.choice(legal_a)) if legal_a.size else 0
        if rng.random() < 0.3:
            legal_b = np.flatnonzero(buy_mask[i, 1:] > 0.5)
            if legal_b.size:
                buys[i] = int(1 + rng.choice(legal_b))
    return actions, buys


def model_actions(
    model: ActorCritic,
    obs: np.ndarray,
    action_mask: np.ndarray,
    buy_mask: np.ndarray,
    device: torch.device,
    temperature: float = 0.35,
) -> tuple[np.ndarray, np.ndarray]:
    with torch.no_grad():
        action_logits, buy_logits, _ = model(torch.from_numpy(obs).to(device))
        a = action_logits.masked_fill(torch.from_numpy(action_mask).to(device) <= 0.5, -1e9)
        b = buy_logits.masked_fill(torch.from_numpy(buy_mask).to(device) <= 0.5, -1e9)
        action = Categorical(logits=a / max(temperature, 1e-3)).sample().cpu().numpy()
        buy = Categorical(logits=b / max(temperature, 1e-3)).sample().cpu().numpy()
    return action.astype(np.int64), buy.astype(np.int64)


def weighted_cross_entropy(
    logits: torch.Tensor,
    mask: torch.Tensor,
    label: torch.Tensor,
    weight: torch.Tensor,
) -> torch.Tensor:
    masked = logits.masked_fill(mask <= 0.5, -1e9)
    losses = F.cross_entropy(masked, label, reduction="none")
    # 不按权重和归一化：legacy_weight 才会真实降低旧规则样本的损失贡献。
    return (losses * weight).mean()


def human_metrics(
    model: ActorCritic,
    dataset: HumanDataset,
    device: torch.device,
) -> dict[str, float | None]:
    if dataset.n_action == 0 and dataset.n_buy == 0:
        return {
            "action_accuracy": None,
            "buy_accuracy": None,
            "action_nll": None,
            "buy_nll": None,
        }
    model.eval()
    with torch.no_grad():
        action_accuracy = None
        action_nll = None
        if dataset.n_action:
            obs = torch.from_numpy(dataset.action_obs).to(device)
            mask = torch.from_numpy(dataset.action_mask).to(device)
            label = torch.from_numpy(dataset.action_label).to(device)
            weight = torch.from_numpy(dataset.action_weight).to(device)
            logits, _, _ = model(obs)
            masked = logits.masked_fill(mask <= 0.5, -1e9)
            action_accuracy = float((masked.argmax(dim=-1) == label).float().mean().item())
            action_nll = float(weighted_cross_entropy(logits, mask, label, weight).item())
        buy_accuracy = None
        buy_nll = None
        if dataset.n_buy:
            obs = torch.from_numpy(dataset.buy_obs).to(device)
            mask = torch.from_numpy(dataset.buy_mask).to(device)
            label = torch.from_numpy(dataset.buy_label).to(device)
            weight = torch.from_numpy(dataset.buy_weight).to(device)
            _, logits, _ = model(obs)
            masked = logits.masked_fill(mask <= 0.5, -1e9)
            buy_accuracy = float((masked.argmax(dim=-1) == label).float().mean().item())
            buy_nll = float(weighted_cross_entropy(logits, mask, label, weight).item())
    model.train()
    return {
        "action_accuracy": action_accuracy,
        "buy_accuracy": buy_accuracy,
        "action_nll": action_nll,
        "buy_nll": buy_nll,
    }


def main() -> None:
    args = parse_args()
    if not 0.0 <= args.combo_explore <= 1.0:
        raise SystemExit("--combo-explore 应在 0..1 之间")
    opp_probs = [
        args.teacher_self_prob,
        args.random_opponent_prob,
        args.model_opponent_prob,
    ]
    if any(p < 0.0 for p in opp_probs) or sum(opp_probs) <= 0.0:
        raise SystemExit("对手分布概率必须非负且总和大于 0")
    opp_probs = [p / sum(opp_probs) for p in opp_probs]

    device = resolve_device(args.device)
    if device.type == "cpu":
        torch.set_num_threads(max(1, min(4, os.cpu_count() or 1)))
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    rng = np.random.default_rng(args.seed)
    teacher_actions = (
        scripted_counter_actions
        if args.teacher_kind == "counter"
        else scripted_prayer_actions
    )

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    init_model, payload = load_checkpoint(args.init, map_location="cpu")
    model = ActorCritic(**init_model.config()).to(device)
    model.load_state_dict(init_model.state_dict())
    if args.action_weight <= 0.0:
        model.action_head.requires_grad_(False)
    if args.buy_weight <= 0.0:
        model.buy_head.requires_grad_(False)
    if args.freeze_trunk:
        model.trunk.requires_grad_(False)
        model.value_head.requires_grad_(False)
    if args.pray_bias != 0.0:
        with torch.no_grad():
            model.action_head.bias[PRAY] += args.pray_bias
    model.eval()
    prior_model: ActorCritic | None = None
    if args.prior_kl > 0.0 or args.buy_prior_kl > 0.0 or args.low_gold_buy_kl > 0.0:
        prior_model = ActorCritic(**init_model.config()).to(device)
        prior_model.load_state_dict(model.state_dict())
        prior_model.eval()
        prior_model.requires_grad_(False)
    init_update = int(payload.get("update", 0))
    feature_names = list(payload.get("feature_names") or [])
    action_names = list(payload.get("actions") or [])
    item_names = list(payload.get("items") or [])

    with WorkerBridge(node=args.node) as bridge:
        meta = bridge.meta()
        if int(meta["feature_size"]) != model.obs_dim:
            raise SystemExit("checkpoint 与被训练环境的观测维度不匹配")
        if list(meta["actions"]) != action_names:
            raise SystemExit("checkpoint 与被训练环境的动作顺序不匹配")
        if list(meta["items"]) != item_names:
            raise SystemExit("checkpoint 与被训练环境的装备顺序不匹配")

        human_dataset = (
            load_human_dataset(args.human_data, legacy_weight=args.human_legacy_weight)
            if args.human_data
            else HumanDataset(
                action_obs=np.zeros(
                    (0, int(meta["feature_size"])), dtype=np.float32
                ),
                action_mask=np.zeros((0, 5), dtype=np.float32),
                action_label=np.zeros((0,), dtype=np.int64),
                action_weight=np.zeros((0,), dtype=np.float32),
                buy_obs=np.zeros(
                    (0, int(meta["feature_size"])), dtype=np.float32
                ),
                buy_mask=np.zeros((0, 10), dtype=np.float32),
                buy_label=np.zeros((0,), dtype=np.int64),
                buy_weight=np.zeros((0,), dtype=np.float32),
                stats={},
            )
        )
        if human_dataset.n_action and human_dataset.action_obs.shape[1] != model.obs_dim:
            raise SystemExit("真人动作样本与 checkpoint 观测维度不匹配")
        if human_dataset.n_buy and human_dataset.buy_obs.shape[1] != model.obs_dim:
            raise SystemExit("真人购买样本与 checkpoint 观测维度不匹配")
        human_before = human_metrics(model, human_dataset, device)

        combo_sampler = load_combo_sampler(args.combos, meta["heroes"], meta["skills"])
        if combo_sampler is None:
            raise SystemExit("行为克隆需要 --combos，以覆盖全部 42 种构筑")

        next_seed = args.seed + 100000

        def make_reset(count: int) -> tuple[list[int], list[list[int]], list[list[int]]]:
            nonlocal next_seed
            seeds: list[int] = []
            heroes: list[list[int]] = []
            skills: list[list[int]] = []
            for _ in range(count):
                next_seed += 1
                seeds.append(next_seed)
                h, s = combo_sampler.sample_pair(rng, args.combo_explore)
                heroes.append(h)
                skills.append(s)
            return seeds, heroes, skills

        n = max(1, min(args.envs, args.steps))
        seeds, heroes, skills = make_reset(n)
        obs_pair, am_pair, bm_pair = unpack_results(
            bridge.vec_reset(seeds=seeds, heroes=heroes, skills=skills)["results"]
        )
        teacher_seats = rng.integers(0, 2, size=n, dtype=np.int64)
        # 0=教师自对弈，1=随机对手，2=初始模型对手
        opponent_types = rng.choice(3, size=n, p=np.asarray(opp_probs))

        obs_buf: list[np.ndarray] = []
        am_buf: list[np.ndarray] = []
        bm_buf: list[np.ndarray] = []
        act_buf: list[np.ndarray] = []
        buy_buf: list[np.ndarray] = []
        old_obs_buf: list[np.ndarray] = []
        old_am_buf: list[np.ndarray] = []
        old_bm_buf: list[np.ndarray] = []
        old_act_buf: list[np.ndarray] = []
        old_buy_buf: list[np.ndarray] = []
        by_source = np.zeros(3, dtype=np.int64)
        collected = 0

        while collected < args.steps:
            row = np.arange(n)
            t_seat = teacher_seats
            o_seat = 1 - t_seat
            t_obs = obs_pair[row, t_seat]
            t_am = am_pair[row, t_seat]
            t_bm = bm_pair[row, t_seat]
            o_obs = obs_pair[row, o_seat]
            o_am = am_pair[row, o_seat]
            o_bm = bm_pair[row, o_seat]

            t_action, t_buy = teacher_actions(t_obs, t_am, t_bm, rng)
            o_action = np.zeros(n, dtype=np.int64)
            o_buy = np.zeros(n, dtype=np.int64)

            idx_scripted = np.flatnonzero(opponent_types == 0)
            if idx_scripted.size:
                oa, ob = teacher_actions(
                    o_obs[idx_scripted], o_am[idx_scripted], o_bm[idx_scripted], rng
                )
                o_action[idx_scripted] = oa
                o_buy[idx_scripted] = ob

            idx_random = np.flatnonzero(opponent_types == 1)
            if idx_random.size:
                oa, ob = random_actions(o_am[idx_random], o_bm[idx_random], rng)
                o_action[idx_random] = oa
                o_buy[idx_random] = ob

            idx_model = np.flatnonzero(opponent_types == 2)
            if idx_model.size:
                oa, ob = model_actions(
                    model, o_obs[idx_model], o_am[idx_model], o_bm[idx_model], device
                )
                o_action[idx_model] = oa
                o_buy[idx_model] = ob
                if args.include_model_demos:
                    old_obs_buf.append(o_obs[idx_model].copy())
                    old_am_buf.append(o_am[idx_model].copy())
                    old_bm_buf.append(o_bm[idx_model].copy())
                    old_act_buf.append(oa.copy())
                    old_buy_buf.append(ob.copy())

            obs_buf.append(t_obs.copy())
            am_buf.append(t_am.copy())
            bm_buf.append(t_bm.copy())
            act_buf.append(t_action.copy())
            buy_buf.append(t_buy.copy())
            by_source += np.bincount(opponent_types, minlength=3)
            collected += n

            actions_batch: list[list[Any]] = []
            for i in range(n):
                ta = compact_action(t_action[i], t_buy[i], action_names)
                oa = compact_action(o_action[i], o_buy[i], action_names)
                actions_batch.append([ta, oa] if t_seat[i] == 0 else [oa, ta])

            results = bridge.vec_step(actions_batch)["results"]
            obs_pair, am_pair, bm_pair = unpack_results(results)
            done_indices = [i for i, r in enumerate(results) if r.get("done")]
            if done_indices:
                seeds, heroes, skills = make_reset(len(done_indices))
                reset = bridge.vec_reset(
                    indices=done_indices, seeds=seeds, heroes=heroes, skills=skills
                )["results"]
                r_obs, r_am, r_bm = unpack_results(reset)
                for k, idx in enumerate(done_indices):
                    obs_pair[idx] = r_obs[k]
                    am_pair[idx] = r_am[k]
                    bm_pair[idx] = r_bm[k]
                    teacher_seats[idx] = int(rng.integers(0, 2))
                    opponent_types[idx] = int(rng.choice(3, p=np.asarray(opp_probs)))

    obs_np = np.stack(obs_buf)
    am_np = np.stack(am_buf)
    bm_np = np.stack(bm_buf)
    act_np = np.stack(act_buf)
    buy_np = np.stack(buy_buf)
    teacher_n = int(act_np.size)

    teacher_obs = obs_np.reshape(teacher_n, -1)
    teacher_am = am_np.reshape(teacher_n, -1)
    teacher_bm = bm_np.reshape(teacher_n, -1)
    teacher_act = act_np.reshape(-1)
    teacher_buy = buy_np.reshape(-1)
    old_n = 0
    if args.include_model_demos and old_obs_buf:
        old_obs = np.concatenate(old_obs_buf, axis=0)
        old_am = np.concatenate(old_am_buf, axis=0)
        old_bm = np.concatenate(old_bm_buf, axis=0)
        old_act = np.concatenate(old_act_buf, axis=0)
        old_buy = np.concatenate(old_buy_buf, axis=0)
        old_n = int(old_act.size)
        obs_all = np.concatenate([teacher_obs, old_obs], axis=0)
        am_all = np.concatenate([teacher_am, old_am], axis=0)
        bm_all = np.concatenate([teacher_bm, old_bm], axis=0)
        act_all = np.concatenate([teacher_act, old_act], axis=0)
        buy_all = np.concatenate([teacher_buy, old_buy], axis=0)
    else:
        obs_all, am_all, bm_all = teacher_obs, teacher_am, teacher_bm
        act_all, buy_all = teacher_act, teacher_buy
    flat_n = int(act_all.size)

    obs_t = torch.from_numpy(obs_all).to(device)
    am_t = torch.from_numpy(am_all).to(device)
    bm_t = torch.from_numpy(bm_all).to(device)
    act_t = torch.from_numpy(act_all).to(device)
    buy_t = torch.from_numpy(buy_all).to(device)
    human_action_tensors = None
    if human_dataset.n_action:
        human_action_tensors = (
            torch.from_numpy(human_dataset.action_obs).to(device),
            torch.from_numpy(human_dataset.action_mask).to(device),
            torch.from_numpy(human_dataset.action_label).to(device),
            torch.from_numpy(human_dataset.action_weight).to(device),
        )
    human_buy_tensors = None
    if human_dataset.n_buy:
        human_buy_tensors = (
            torch.from_numpy(human_dataset.buy_obs).to(device),
            torch.from_numpy(human_dataset.buy_mask).to(device),
            torch.from_numpy(human_dataset.buy_label).to(device),
            torch.from_numpy(human_dataset.buy_weight).to(device),
        )

    teacher_act_t = act_t[:teacher_n]
    teacher_buy_t = buy_t[:teacher_n]
    teacher_weight = torch.ones(teacher_n, device=device)
    teacher_weight[teacher_act_t == PRAY] = max(1.0, args.pray_weight)
    god_buy = (teacher_buy_t == GOD_BUYS[0]) | (teacher_buy_t == GOD_BUYS[1])
    teacher_weight[god_buy] = torch.maximum(
        teacher_weight[god_buy],
        torch.tensor(max(1.0, args.god_buy_weight), device=device),
    )
    if old_n > 0:
        sample_weight = torch.cat(
            [
                teacher_weight,
                torch.full((old_n,), max(0.0, args.old_demo_weight), device=device),
            ]
        )
    else:
        sample_weight = teacher_weight
    buy_loss_weight = torch.ones(flat_n, device=device)
    if old_n > 0:
        teacher_gold = obs_t[:teacher_n, 3] * 1500.0
        buy_loss_weight[:teacher_n] = (
            teacher_gold >= args.teacher_buy_min_gold - 1e-3
        ).float()
        old_gold = obs_t[teacher_n:, 3] * 1500.0
        buy_loss_weight[teacher_n:] = (old_gold <= args.old_buy_max_gold).float()
    if args.low_gold_buy_kl > 0.0:
        # 低于教师接管阈值时改用相对旧购买头的 KL，避免把高熵旧策略压成单一的「不买」
        all_gold = obs_t[:, 3] * 1500.0
        buy_loss_weight[all_gold < args.teacher_buy_min_gold - 1e-3] = 0.0

    optimizer = torch.optim.Adam(model.parameters(), lr=args.lr)
    model.train()
    losses: list[float] = []
    for epoch in range(args.epochs):
        perm = torch.randperm(flat_n, device=device)
        epoch_loss = 0.0
        batches = 0
        for start in range(0, flat_n, args.batch):
            idx = perm[start:start + args.batch]
            action_logits, buy_logits, _ = model(obs_t[idx])
            masked_a = action_logits.masked_fill(am_t[idx] <= 0.5, -1e9)
            masked_b = buy_logits.masked_fill(bm_t[idx] <= 0.5, -1e9)
            loss_a = F.cross_entropy(masked_a, act_t[idx], reduction="none")
            loss_b = F.cross_entropy(masked_b, buy_t[idx], reduction="none")
            loss_behavior = (
                sample_weight[idx]
                * (
                    args.action_weight * loss_a
                    + args.buy_weight * buy_loss_weight[idx] * loss_b
                )
            ).mean()
            loss_prior = torch.zeros((), device=device)
            loss_buy_prior = torch.zeros((), device=device)
            loss_low_gold_buy = torch.zeros((), device=device)
            loss_human_action = torch.zeros((), device=device)
            loss_human_buy = torch.zeros((), device=device)
            if human_action_tensors is not None and args.human_action_coef > 0.0:
                h_obs, h_mask, h_label, h_weight = human_action_tensors
                h_logits, _, _ = model(h_obs)
                loss_human_action = weighted_cross_entropy(
                    h_logits, h_mask, h_label, h_weight
                )
            if human_buy_tensors is not None and args.human_buy_coef > 0.0:
                h_obs, h_mask, h_label, h_weight = human_buy_tensors
                _, h_logits, _ = model(h_obs)
                loss_human_buy = weighted_cross_entropy(
                    h_logits, h_mask, h_label, h_weight
                )
            if prior_model is not None and args.prior_kl > 0.0:
                with torch.no_grad():
                    prior_a_logits, _, _ = prior_model(obs_t[idx])
                prior_a = prior_a_logits.masked_fill(am_t[idx] <= 0.5, -1e9)
                logp_new = F.log_softmax(masked_a, dim=-1)
                logp_prior = F.log_softmax(prior_a, dim=-1)
                loss_prior = (logp_new.exp() * (logp_new - logp_prior)).sum(-1).mean()
            if prior_model is not None and args.buy_prior_kl > 0.0:
                with torch.no_grad():
                    _, prior_b_logits, _ = prior_model(obs_t[idx])
                prior_b = prior_b_logits.masked_fill(bm_t[idx] <= 0.5, -1e9)
                logp_new = F.log_softmax(masked_b, dim=-1)
                logp_prior = F.log_softmax(prior_b, dim=-1)
                loss_buy_prior = (logp_new.exp() * (logp_new - logp_prior)).sum(-1).mean()
            if prior_model is not None and args.low_gold_buy_kl > 0.0:
                with torch.no_grad():
                    _, prior_b_logits, _ = prior_model(obs_t[idx])
                    low_mask = (obs_t[idx, 3] * 1500.0) < args.teacher_buy_min_gold - 1e-3
                if bool(low_mask.any().item()):
                    prior_b = prior_b_logits.masked_fill(bm_t[idx] <= 0.5, -1e9)
                    logp_new_b = F.log_softmax(masked_b, dim=-1)
                    logp_prior_b = F.log_softmax(prior_b, dim=-1)
                    kl = (logp_new_b.exp() * (logp_new_b - logp_prior_b)).sum(-1)
                    loss_low_gold_buy = kl[low_mask].mean()
            loss = (
                loss_behavior
                + args.prior_kl * loss_prior
                + args.buy_prior_kl * loss_buy_prior
                + args.low_gold_buy_kl * loss_low_gold_buy
                + max(0.0, args.human_action_coef) * loss_human_action
                + max(0.0, args.human_buy_coef) * loss_human_buy
            )

            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 0.5)
            optimizer.step()
            epoch_loss += float(loss.item())
            batches += 1
        losses.append(epoch_loss / max(1, batches))
        print(
            f"epoch {epoch + 1}/{args.epochs} loss={losses[-1]:.4f}",
            flush=True,
        )

    model.eval()
    with torch.no_grad():
        a_logits, b_logits, _ = model(obs_t)
        a_pred = a_logits.masked_fill(am_t <= 0.5, -1e9).argmax(dim=-1)
        b_pred = b_logits.masked_fill(bm_t <= 0.5, -1e9).argmax(dim=-1)
        a_prob = torch.softmax(a_logits.masked_fill(am_t <= 0.5, -1e9), dim=-1)
        teacher_a_pred = a_pred[:teacher_n]
        teacher_b_pred = b_pred[:teacher_n]
        action_accuracy = float((teacher_a_pred == teacher_act_t).float().mean().item())
        buy_accuracy = float((teacher_b_pred == teacher_buy_t).float().mean().item())
        old_buy_accuracy = 0.0
        old_gold_low_mask = torch.zeros(0, dtype=torch.bool, device=device)
        if old_n > 0:
            old_buy_slice = slice(teacher_n, flat_n)
            old_gold_low_mask = (
                obs_t[old_buy_slice, 3] * 1500.0
            ) <= args.old_buy_max_gold + 1e-3
            if bool(old_gold_low_mask.any().item()):
                old_buy_accuracy = float(
                    (b_pred[old_buy_slice][old_gold_low_mask] == buy_t[old_buy_slice][old_gold_low_mask])
                    .float()
                    .mean()
                    .item()
                )
        predicted_pray_share = float((teacher_a_pred == PRAY).float().mean().item())
        teacher_pray_share = float((teacher_act_t == PRAY).float().mean().item())
        mean_pray_prob = float(a_prob[:teacher_n, PRAY].mean().item())
        action_kl_to_init = 0.0
        if prior_model is not None:
            with torch.no_grad():
                prior_a_logits, _, _ = prior_model(obs_t)
            prior_a = prior_a_logits.masked_fill(am_t <= 0.5, -1e9)
            logp_new = F.log_softmax(a_logits.masked_fill(am_t <= 0.5, -1e9), dim=-1)
            logp_prior = F.log_softmax(prior_a, dim=-1)
            action_kl_to_init = float(
                (logp_new.exp() * (logp_new - logp_prior)).sum(-1).mean().item()
            )
        buy_kl_to_init = 0.0
        if prior_model is not None and args.buy_prior_kl > 0.0:
            with torch.no_grad():
                _, prior_b_logits, _ = prior_model(obs_t)
            prior_b = prior_b_logits.masked_fill(bm_t <= 0.5, -1e9)
            logp_new_b = F.log_softmax(b_logits.masked_fill(bm_t <= 0.5, -1e9), dim=-1)
            logp_prior_b = F.log_softmax(prior_b, dim=-1)
            buy_kl_to_init = float(
                (logp_new_b.exp() * (logp_new_b - logp_prior_b)).sum(-1).mean().item()
            )
        low_gold_buy_kl_to_init = 0.0
        if prior_model is not None and args.low_gold_buy_kl > 0.0:
            with torch.no_grad():
                _, prior_b_logits, _ = prior_model(obs_t)
                low_mask = (obs_t[:, 3] * 1500.0) < args.teacher_buy_min_gold - 1e-3
            if bool(low_mask.any().item()):
                prior_b = prior_b_logits.masked_fill(bm_t <= 0.5, -1e9)
                logp_new_b = F.log_softmax(b_logits.masked_fill(bm_t <= 0.5, -1e9), dim=-1)
                logp_prior_b = F.log_softmax(prior_b, dim=-1)
                kl = (logp_new_b.exp() * (logp_new_b - logp_prior_b)).sum(-1)
                low_gold_buy_kl_to_init = float(kl[low_mask].mean().item())
        god_pred = (teacher_b_pred == GOD_BUYS[0]) | (teacher_b_pred == GOD_BUYS[1])
        teacher_god = god_buy.float().mean().item()
        predicted_god = god_pred.float().mean().item()
        god_true_positive = (god_pred & god_buy).sum().item()
        god_precision = god_true_positive / max(1, god_pred.sum().item())
        god_recall = god_true_positive / max(1, god_buy.sum().item())
        teacher_buy_rates = {
            name: float((teacher_buy_t == i).float().mean().item())
            for i, name in enumerate(["none", *item_names])
        }
        predicted_buy_rates = {
            name: float((teacher_b_pred == i).float().mean().item())
            for i, name in enumerate(["none", *item_names])
        }

    human_after = human_metrics(model, human_dataset, device)
    metrics = {
        "steps": flat_n,
        "teacher_steps": teacher_n,
        "old_model_steps": old_n,
        "teacher_kind": args.teacher_kind,
        "teacher_buy_supervised_steps": int(
            buy_loss_weight[:teacher_n].sum().item()
        ),
        "old_buy_supervised_steps": int(buy_loss_weight[teacher_n:].sum().item()) if old_n > 0 else 0,
        "epochs": args.epochs,
        "final_loss": losses[-1] if losses else None,
        "teacher_action_rates": {
            name: float((teacher_act_t == i).float().mean().item())
            for i, name in enumerate(action_names)
        },
        "teacher_god_buy_rate": float(teacher_god),
        "teacher_buy_rates": teacher_buy_rates,
        "action_accuracy": action_accuracy,
        "buy_accuracy": buy_accuracy,
        "old_buy_accuracy_low_gold": old_buy_accuracy,
        "predicted_pray_share_greedy": predicted_pray_share,
        "teacher_pray_share": teacher_pray_share,
        "mean_pray_probability": mean_pray_prob,
        "prior_kl": args.prior_kl,
        "action_kl_to_init": action_kl_to_init,
        "buy_prior_kl": args.buy_prior_kl,
        "buy_kl_to_init": buy_kl_to_init,
        "low_gold_buy_kl": args.low_gold_buy_kl,
        "low_gold_buy_kl_to_init": low_gold_buy_kl_to_init,
        "low_gold_buy_kl_steps": int(
            ((obs_t[:, 3] * 1500.0) < args.teacher_buy_min_gold - 1e-3).sum().item()
        ),
        "action_weight": args.action_weight,
        "buy_weight": args.buy_weight,
        "include_model_demos": bool(args.include_model_demos),
        "old_buy_max_gold": args.old_buy_max_gold,
        "old_demo_weight": args.old_demo_weight,
        "freeze_trunk": bool(args.freeze_trunk),
        "pray_bias": args.pray_bias,
        "predicted_god_buy_rate_greedy": float(predicted_god),
        "predicted_buy_rates": predicted_buy_rates,
        "god_buy_precision": float(god_precision),
        "god_buy_recall": float(god_recall),
        "human_data": human_dataset.stats,
        "human_before": human_before,
        "human_after": human_after,
        "human_action_coef": args.human_action_coef,
        "human_buy_coef": args.human_buy_coef,
        "opponent_sources": {
            "teacher_self": int(by_source[0]),
            "random": int(by_source[1]),
            "model": int(by_source[2]),
        },
    }
    (out_dir / "run_config.json").write_text(
        json.dumps({"args": vars(args), "meta": meta}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (out_dir / "metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (out_dir / "human_data_stats.json").write_text(
        json.dumps(human_dataset.stats, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    save_checkpoint(
        out_dir / f"ckpt_{init_update:04d}.pt",
        model.cpu(),
        feature_names=feature_names,
        actions=action_names,
        items=item_names,
        update=init_update,
        metadata={
            "seed": args.seed,
            "method": (
                "scripted_counter_behavior_cloning_with_human_aux"
                if args.teacher_kind == "counter" and args.human_data
                else "scripted_counter_behavior_cloning"
                if args.teacher_kind == "counter"
                else "scripted_prayer_behavior_cloning_with_human_aux"
                if args.human_data
                else "scripted_prayer_behavior_cloning"
            ),
            "init": str(Path(args.init)),
            "metrics": metrics,
        },
    )
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    print(f"保存：{out_dir / f'ckpt_{init_update:04d}.pt'}")


if __name__ == "__main__":
    main()
