"""HeroBattle PPO 自博弈训练脚本。

结构：
  - 当前策略只控制每个环境中的 learner 座位，另一座位由历史 checkpoint 池或随机策略控制。
  - 策略同时输出 5 个行动（attack/skill/pray/heal/block）与动态数量的购买选择（不买 + 当前全部装备）。
  - 规则与网页服务端共用 game.mjs，通过 sim/hb-env.mjs worker 批量交互。
  - 所有环境每回合同时选动作，终局奖励胜 +1 / 负 -1 / 平 0。
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
import random
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch
from torch.distributions import Categorical, kl_divergence

REPO_DIR = Path(__file__).resolve().parent.parent
if str(REPO_DIR) not in sys.path:
    sys.path.insert(0, str(REPO_DIR))

from sim.action_shaping import (
    apply_action_bonus,
    apply_pray_bonus,
    format_action_bonus_text,
    format_action_target_text,
    parse_action_bonus,
    parse_action_target,
)
from sim.bridge import WorkerBridge
from sim.combos import load_combo_sampler
from sim.multibuy import (
    sample_actions_and_buys,
    sequence_slot_masks,
    unpack_gold,
)
from sim.ppo_model import (
    ActorCritic,
    adapt_checkpoint_to_features,
    checkpoint_max_buys,
    load_checkpoint,
    save_checkpoint,
)
from sim.scripted_counter import scripted_counter_actions
from sim.scripted_berserker import (
    BERSERKER_HERO_NAME,
    HEALING_SKILL_NAME,
    BerserkerRuleState,
    scripted_berserker_actions,
    update_berserker_rule_state,
)
from sim.scripted_prayer import scripted_prayer_actions

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="HeroBattle PPO 自博弈训练")
    p.add_argument("--updates", type=int, default=160)
    p.add_argument("--envs", type=int, default=64)
    p.add_argument("--horizon", type=int, default=2048, help="每次 PPO 更新前收集的 learner 决策步数")
    p.add_argument("--epochs", type=int, default=4)
    p.add_argument("--minibatch", type=int, default=256)
    p.add_argument("--hidden", type=int, nargs="+", default=[128, 128])
    p.add_argument("--lr", type=float, default=2.5e-4)
    p.add_argument("--gamma", type=float, default=0.99)
    p.add_argument("--gae-lambda", type=float, default=0.95)
    p.add_argument("--clip", type=float, default=0.2)
    p.add_argument("--entropy", type=float, default=0.01)
    p.add_argument("--value-coef", type=float, default=0.5)
    p.add_argument("--max-grad-norm", type=float, default=0.5)
    p.add_argument("--seed", type=int, default=20261217)
    p.add_argument("--device", choices=["auto", "cpu", "cuda"], default="cpu")
    p.add_argument("--snapshot-every", type=int, default=10)
    p.add_argument("--pool-size", type=int, default=12)
    p.add_argument("--save-every", type=int, default=25)
    p.add_argument(
        "--target-games",
        type=int,
        default=0,
        help="累计完成训练对局数达到该值后结束（0 表示不限制，仅按 --updates 结束）",
    )
    p.add_argument("--out", type=str, default=str(REPO_DIR / "sim" / "runs" / "ppo-selfplay"))
    p.add_argument("--node", type=str, default=None)
    p.add_argument("--resume", type=str, default="", help="从已有 checkpoint 继续训练")
    p.add_argument(
        "--policy-kl",
        type=float,
        default=0.0,
        help="相对续训起点策略的动作与购买分布 KL 正则系数，0 表示关闭",
    )
    p.add_argument(
        "--berserker-rule-prob",
        type=float,
        default=0.0,
        help="每局对手为 berserker-rule 规则模型的概率（需配合 --specialist-hero）",
    )
    p.add_argument(
        "--policy-kl-anchor",
        type=str,
        default="",
        help="KL 正则使用的固定参考 checkpoint，省略时使用 --resume 模型",
    )
    p.add_argument("--anchors", type=str, nargs="*", default=[], help="永久保留在对手池中的历史 checkpoint")
    p.add_argument("--anchor-prob", type=float, default=0.5, help="非随机对手中抽到锚点池的概率")
    p.add_argument(
        "--random-prob",
        type=float,
        default=0.15,
        help="每局对手直接采用随机策略的概率（独立于锚点/最近快照池）",
    )
    p.add_argument(
        "--teacher-prob",
        type=float,
        default=0.0,
        help="每局对手为祈福规则教师的概率（0..1，独立于随机对手与快照池）",
    )
    p.add_argument(
        "--teacher-kind",
        choices=["prayer", "counter"],
        default="prayer",
        help="规则教师类型：prayer=旧祈福神装教师，counter=先防守后段反打教师",
    )
    p.add_argument(
        "--hard-opponent",
        type=str,
        default="",
        help="固定困难对手 checkpoint；使用其实际部署温度采样",
    )
    p.add_argument(
        "--hard-opponent-prob",
        type=float,
        default=0.0,
        help="每局遇到固定困难对手的概率（在教师选择之后、随机对手之前抽取）",
    )
    p.add_argument(
        "--hard-opponent-temperature",
        type=float,
        default=0.35,
        help="固定困难对手的动作与购买温度",
    )
    p.add_argument("--start-update", type=int, default=-1, help="续训时的全局更新编号，-1 表示从 checkpoint 读取")
    p.add_argument("--combos", type=str, default="", help="英雄/技能组合池 JSON；省略时双方均完全随机选将")
    p.add_argument(
        "--specialist-hero",
        type=str,
        default="",
        help="英雄专精训练：learner 固定使用该英雄，对手仍随机全英雄与技能",
    )
    p.add_argument("--combo-explore", type=float, default=-1.0, help="组合池训练时全随机探索比例，-1 表示使用 JSON 内设置")
    p.add_argument("--adaptive-combos", action="store_true", help="按训练对局的平滑胜率自适应调整各英雄内部的技能权重")
    p.add_argument("--combo-update-every", type=int, default=10, help="每隔多少次更新重算一次组合权重")
    p.add_argument("--combo-decay", type=float, default=0.85, help="组合统计滚动衰减系数")
    p.add_argument("--combo-floor", type=float, default=0.35, help="自适应组合权重下限，保证所有组合仍可被采样")
    p.add_argument("--combo-min-games", type=int, default=4, help="重算单个组合权重前至少需要的平滑样本局数")
    p.add_argument("--adaptive-heroes", action="store_true", help="提高近期低胜率英雄的采样率，帮助补足训练")
    p.add_argument("--hero-floor", type=float, default=0.5, help="弱势英雄采样权重下限，越大则采样差异越温和")
    p.add_argument(
        "--moe",
        action="store_true",
        help="MoE 训练：共享主干 + 每英雄一个专家，按 self_trait one-hot 硬路由",
    )
    p.add_argument("--moe-expert-hidden", type=int, default=32, help="每个英雄专家的隐藏层宽度")
    p.add_argument(
        "--moe-trunk-init",
        type=str,
        default="",
        help="用同一主干尺寸的普通 checkpoint 预热 MoE 主干（专家头仍随机初始化）",
    )
    p.add_argument(
        "--moe-freeze-trunk",
        action="store_true",
        help="冻结 MoE 共享主干（只训练被路由到的专家），用于逐专家专精训练",
    )
    p.add_argument(
        "--pray-bonus",
        type=float,
        default=0.0,
        help="祈福奖励塑形（--action-bonus pray=X 的简写）：learner 每次成功祈福额外获得该奖励",
    )
    p.add_argument(
        "--action-bonus",
        type=str,
        default="",
        help=(
            "动作奖励强化：如 3,0.03 或 3,0.03;4,0.04 或 all,0.02（多个动作用分号隔开）；"
            "不给规则改数值，只在训练期为“成功的动作”额外加奖励"
        ),
    )
    p.add_argument(
        "--anchor-heroes",
        nargs="*",
        default=[],
        help=(
            "与 --anchors 一一对应的专精英雄名（random 表示不固定）；"
            "让陪练锚点用自己的专精英雄出场，例如 战士 圣骑士"
        ),
    )
    p.add_argument(
        "--action-target",
        type=str,
        default="",
        help=(
            "动作预期训练：如 3,0.05 或 3,5%;4,3%（小数 / 百分数均可，多个动作用分号隔开），"
            "也可 all,0.05；训练期把指定动作的平均出现概率拉向目标值"
        ),
    )
    p.add_argument(
        "--action-target-coef",
        type=float,
        default=None,
        help="--action-target 辅助损失系数（默认 1.0）",
    )
    p.add_argument(
        "--pray-target",
        type=float,
        default=0.0,
        help="旧参数：等价于 --action-target pray=X（0..1，0 关闭）",
    )
    p.add_argument(
        "--pray-target-coef",
        type=float,
        default=None,
        help="旧参数：等价于 --action-target-coef",
    )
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


def compact_action_buys(action_idx: int, buys: list[int] | None, actions: list[str]) -> Any:
    action = actions[int(action_idx)]
    if not buys:
        return action
    return {"action": action, "buys": [int(item) for item in buys]}


def sample_policy(
    model: ActorCritic,
    obs: torch.Tensor,
    action_mask: torch.Tensor,
    buy_mask: torch.Tensor,
    temperature: float = 1.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    with torch.no_grad():
        action_logits, buy_logits, value = model(obs)
        scale = max(float(temperature), 1e-3)
        dist_a, dist_b = model.masked_distributions(
            action_logits / scale,
            buy_logits / scale,
            action_mask,
            buy_mask,
        )
        action = dist_a.sample()
        buy = dist_b.sample()
        logp = dist_a.log_prob(action) + dist_b.log_prob(buy)
    return (
        action.cpu().numpy().astype(np.int64),
        buy.cpu().numpy().astype(np.int64),
        logp.cpu().numpy().astype(np.float32),
        value.cpu().numpy().astype(np.float32),
    )


def random_opponent_actions(
    action_mask: np.ndarray,
    buy_mask: np.ndarray,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    n = action_mask.shape[0]
    action = np.zeros(n, dtype=np.int64)
    buy = np.zeros(n, dtype=np.int64)
    for i in range(n):
        legal = np.flatnonzero(action_mask[i] > 0.5)
        action[i] = int(rng.choice(legal))
        if rng.random() < 0.3:
            affordable = np.flatnonzero(buy_mask[i, 1:] > 0.5)
            if affordable.size:
                buy[i] = int(1 + rng.choice(affordable))
    return action, buy


def _opponent_compatible(learner_config: dict, opponent_config: dict) -> bool:
    """对手只作陪练、不要求与 learner 同构（普通模型 ↔ MoE 可以互相当对手）。

    只校验接口维度：观测、动作、购买三个维度一致即可，隐藏层/专家结构可以不同。
    """
    for key in ("obs_dim", "action_dim", "buy_dim"):
        if learner_config.get(key) != opponent_config.get(key):
            return False
    return True


def frozen_copy(model: ActorCritic) -> ActorCritic:
    """深拷贝一份冻结模型（ActorCritic / MoEActorCritic 都适用）。"""
    clone = copy.deepcopy(model)
    clone.to(next(model.parameters()).device)
    clone.eval()
    clone.requires_grad_(False)
    return clone


def anchor_policy_kl(
    policy: ActorCritic,
    anchor: ActorCritic,
    obs: torch.Tensor,
    action_mask: torch.Tensor,
    buy_mask: torch.Tensor,
) -> torch.Tensor:
    """Return the mean joint action/buy KL from the frozen anchor to policy."""
    action_logits, buy_logits, _ = policy(obs)
    with torch.no_grad():
        anchor_action_logits, anchor_buy_logits, _ = anchor(obs)
    policy_a, policy_b = policy.masked_distributions(
        action_logits, buy_logits, action_mask, buy_mask
    )
    anchor_a, anchor_b = anchor.masked_distributions(
        anchor_action_logits, anchor_buy_logits, action_mask, buy_mask
    )
    return (
        kl_divergence(anchor_a, policy_a).mean()
        + kl_divergence(anchor_b, policy_b).mean()
    )


def masked_action_probability(
    probs: torch.Tensor, action_mask: torch.Tensor, action_index: int
) -> torch.Tensor:
    """可用该动作的回合里的平均选择概率（该动作被掩码的回合不计入分母）。"""
    legal = action_mask[:, action_index]
    return (probs[:, action_index] * legal).sum() / legal.sum().clamp(min=1.0)


def masked_pray_probability(
    probs: torch.Tensor, action_mask: torch.Tensor, pray_index: int
) -> torch.Tensor:
    """兼容旧接口：可祈福局面的平均祈福概率。"""
    return masked_action_probability(probs, action_mask, pray_index)


def sequence_buy_logprob_entropy(
    buy_logits_slots: torch.Tensor,
    slot_masks: torch.Tensor,
    tokens: torch.Tensor,
) -> tuple[torch.Tensor, torch.Tensor]:
    """按每个购买槽位的掩码求 logp 与熵；buy_logits_slots 形状 (B, S, buy_dim)。"""
    masked = buy_logits_slots.masked_fill(slot_masks <= 0.5, -1e9)
    dist = Categorical(logits=masked)
    return dist.log_prob(tokens.clamp(min=0)), dist.entropy()


def anchor_policy_kl_sequence(
    policy: ActorCritic,
    anchor: ActorCritic,
    slot_obs: torch.Tensor,
    action_mask: torch.Tensor,
    slot_masks: torch.Tensor,
    valid: torch.Tensor,
    tokens: torch.Tensor,
) -> torch.Tensor:
    """动作 + 多购买序列相对固定 anchor 的平均 KL；slot_obs 形状 (B, S, obs_dim)。"""
    batch, slots, obs_dim = slot_obs.shape
    flat = slot_obs.reshape(-1, obs_dim)
    policy_action_flat, policy_buy_flat, _ = policy(flat)
    with torch.no_grad():
        anchor_action_flat, anchor_buy_flat, _ = anchor(flat)
    policy_action_logits = policy_action_flat.view(batch, slots, -1)[:, 0, :]
    policy_buy_logits = policy_buy_flat.view(batch, slots, -1)
    anchor_action_logits = anchor_action_flat.view(batch, slots, -1)[:, 0, :]
    anchor_buy_logits = anchor_buy_flat.view(batch, slots, -1)

    policy_a, _ = policy.masked_distributions(
        policy_action_logits, policy_buy_logits[:, 0, :], action_mask, slot_masks[:, 0, :]
    )
    anchor_a, _ = anchor.masked_distributions(
        anchor_action_logits, anchor_buy_logits[:, 0, :], action_mask, slot_masks[:, 0, :]
    )
    action_kl = kl_divergence(anchor_a, policy_a).mean()

    mask = slot_masks <= 0.5
    policy_b = Categorical(logits=policy_buy_logits.masked_fill(mask, -1e9))
    anchor_b = Categorical(logits=anchor_buy_logits.masked_fill(mask, -1e9))
    valid_f = valid.float()
    denom = valid_f.sum(dim=1).clamp(min=1.0)
    buy_kl = (kl_divergence(anchor_b, policy_b) * valid_f).sum(dim=1) / denom
    return action_kl + buy_kl.mean()


_RANDOM_HERO_TOKENS = ("", "random", "-", "none", "随机")


def parse_anchor_heroes(
    anchor_heroes: list[str], hero_names: list[str]
) -> list[int | None]:
    """把 --anchor-heroes 的英雄名解析为英雄下标；random 等占位返回 None。"""
    result: list[int | None] = []
    for hero_name in anchor_heroes:
        if hero_name in _RANDOM_HERO_TOKENS:
            result.append(None)
        elif hero_name in hero_names:
            result.append(hero_names.index(hero_name))
        else:
            raise ValueError(f"未知的 anchor 英雄：{hero_name}")
    return result


def place_anchor_hero(
    heroes: list[list[int]],
    index: int,
    learner_seats: np.ndarray,
    opponent_id: int,
    anchor_hero_indices: list[int | None],
) -> None:
    """把专精陪练锚点（opponent_id 为锚点下标）安排到它自己的英雄上。"""
    if 0 <= opponent_id < len(anchor_hero_indices):
        fixed_hero = anchor_hero_indices[opponent_id]
        if fixed_hero is not None:
            heroes[index][1 - int(learner_seats[index])] = int(fixed_hero)


def sample_opponent_id(
    pool: list[ActorCritic],
    rng: np.random.Generator,
    anchor_count: int = 0,
    anchor_prob: float = 0.5,
    random_prob: float = 0.15,
    teacher_prob: float = 0.0,
    hard_opponent_prob: float = 0.0,
    berserker_rule_prob: float = 0.0,
) -> int:
    if berserker_rule_prob > 0.0 and rng.random() < berserker_rule_prob:
        return -4
    if teacher_prob > 0.0 and rng.random() < teacher_prob:
        return -2
    if hard_opponent_prob > 0.0 and rng.random() < hard_opponent_prob:
        return -3
    if not pool or rng.random() < random_prob:
        return -1
    recent_count = len(pool) - anchor_count
    if anchor_count > 0 and (recent_count == 0 or rng.random() < anchor_prob):
        return int(rng.integers(0, anchor_count))
    if recent_count > 0:
        return int(rng.integers(anchor_count, len(pool)))
    return int(rng.integers(0, anchor_count))


def main() -> None:
    args = parse_args()
    device = resolve_device(args.device)
    if device.type == "cpu":
        torch.set_num_threads(max(1, min(4, os.cpu_count() or 1)))
    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(args.seed)

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    metrics_path = out_dir / "metrics.jsonl"

    rng = np.random.default_rng(args.seed)
    next_seed_counter = args.seed + 100000

    def next_env_seed() -> int:
        nonlocal next_seed_counter
        next_seed_counter += 1
        return int(next_seed_counter)

    with WorkerBridge(node=args.node) as bridge:
        meta = bridge.meta()
        feature_names = meta["feature_names"]
        action_names = meta["actions"]
        item_names = meta["items"]
        num_actions = int(meta["num_actions"])
        num_items = int(meta["num_items"])
        max_buys = max(1, int(meta.get("max_buys_per_round", 4)))
        slot_index = (
            feature_names.index("self_buy_slot_norm")
            if "self_buy_slot_norm" in feature_names
            else -1
        )
        prices = np.asarray(
            [int(item["price"]) for item in meta["equipment"]], dtype=np.int64
        )
        combo_sampler = load_combo_sampler(args.combos, meta["heroes"], meta["skills"])
        specialist_hero_index = None
        if args.specialist_hero:
            if args.specialist_hero not in meta["heroes"]:
                raise SystemExit(f"未知的专精英雄：{args.specialist_hero}")
            specialist_hero_index = list(meta["heroes"]).index(args.specialist_hero)
        hero_count = len(meta["heroes"])
        skill_count = len(meta["skills"])
        combo_explore = (
            combo_sampler.explore_rate
            if combo_sampler is not None and args.combo_explore < 0
            else args.combo_explore
        )
        if combo_explore >= 0 and not 0.0 <= combo_explore <= 1.0:
            raise SystemExit("--combo-explore 应在 0..1 之间")
        if args.adaptive_combos and combo_sampler is None:
            raise SystemExit("--adaptive-combos 需要同时指定 --combos")
        if args.combo_update_every <= 0:
            raise SystemExit("--combo-update-every 必须大于 0")
        if not 0.0 <= args.combo_decay <= 1.0:
            raise SystemExit("--combo-decay 应在 0..1 之间")
        if args.combo_floor <= 0.0:
            raise SystemExit("--combo-floor 必须大于 0")
        if args.combo_min_games < 1:
            raise SystemExit("--combo-min-games 必须至少为 1")
        if args.adaptive_heroes and combo_sampler is None:
            raise SystemExit("--adaptive-heroes 需要同时指定 --combos")
        if args.hero_floor <= 0.0:
            raise SystemExit("--hero-floor 必须大于 0")
        if not 0.0 <= args.random_prob <= 1.0:
            raise SystemExit("--random-prob 应在 0..1 之间")
        if not 0.0 <= args.teacher_prob <= 1.0:
            raise SystemExit("--teacher-prob 应在 0..1 之间")
        if not 0.0 <= args.hard_opponent_prob <= 1.0:
            raise SystemExit("--hard-opponent-prob 应在 0..1 之间")
        if args.hard_opponent_prob > 0.0 and not args.hard_opponent:
            raise SystemExit("启用 --hard-opponent-prob 时必须指定 --hard-opponent")
        if args.hard_opponent_temperature <= 0.05:
            raise SystemExit("--hard-opponent-temperature 必须大于 0.05")
        if not 0.0 <= args.berserker_rule_prob <= 1.0:
            raise SystemExit("--berserker-rule-prob 应在 0..1 之间")
        if args.berserker_rule_prob > 0.0 and specialist_hero_index is None and not args.moe:
            # 非专精 learner 也能配规则对手，但此时必须把 learner 固定在 0 号座位（见 learner_seats）
            pass
        berserker_hero_index = list(meta["heroes"]).index(BERSERKER_HERO_NAME)
        healing_skill_index = list(meta["skills"]).index(HEALING_SKILL_NAME)
        max_rounds = int(meta["max_rounds"])
        if args.policy_kl < 0.0:
            raise SystemExit("--policy-kl 必须大于或等于 0")
        if args.policy_kl > 0.0 and not args.resume:
            raise SystemExit("启用 --policy-kl 时必须通过 --resume 指定固定参考策略")
        if args.policy_kl_anchor and args.policy_kl <= 0.0:
            raise SystemExit("--policy-kl-anchor 需要同时启用正数 --policy-kl")
        if args.target_games < 0:
            raise SystemExit("--target-games 必须大于或等于 0")
        try:
            action_targets = parse_action_target(args.action_target)
        except ValueError as exc:
            raise SystemExit(str(exc))
        legacy_target = float(args.pray_target or 0.0)
        if not 0.0 <= legacy_target <= 1.0:
            raise SystemExit("--pray-target 应在 0..1 之间")
        if legacy_target > 0.0:
            action_targets["pray"] = legacy_target
        target_coef_raw = (
            args.action_target_coef
            if args.action_target_coef is not None
            else args.pray_target_coef
        )
        action_target_coef = 1.0 if target_coef_raw is None else float(target_coef_raw)
        if action_targets and action_target_coef <= 0.0:
            raise SystemExit("启用 --action-target 时 --action-target-coef 必须大于 0")
        for target_action in action_targets:
            if target_action not in action_names:
                raise SystemExit(f"动作预期包含未知动作：{target_action}")
        if not math.isfinite(args.pray_bonus):
            raise SystemExit("--pray-bonus 必须是有限数值")
        try:
            action_bonuses = parse_action_bonus(args.action_bonus)
        except ValueError as exc:
            raise SystemExit(str(exc))
        if args.pray_bonus != 0.0:
            merged = float(action_bonuses.get("pray", 0.0)) + float(args.pray_bonus)
            if merged == 0.0:
                action_bonuses.pop("pray", None)
            else:
                action_bonuses["pray"] = merged
        pray_index = action_names.index("pray") if "pray" in action_names else 2
        target_indices = {
            action: action_names.index(action) for action in action_targets
        }

        policy = ActorCritic(
            obs_dim=int(meta["feature_size"]),
            action_dim=num_actions,
            buy_dim=num_items + 1,
            hidden_sizes=args.hidden,
        ).to(device)
        if args.moe:
            from sim.moe_model import MoEActorCritic

            hero_traits = meta.get("hero_traits")
            if not hero_traits or len(hero_traits) != len(meta["heroes"]):
                raise SystemExit("环境 meta 缺少 hero_traits，无法构建 MoE 专家路由")
            trait_set = set(hero_traits)
            trait_ids = [
                name[len("self_trait_") :]
                for name in feature_names
                if name.startswith("self_trait_") and name[len("self_trait_") :] in trait_set
            ]
            trait_columns = [feature_names.index(f"self_trait_{trait}") for trait in trait_ids]
            experts = [
                {"hero": hero, "trait": trait}
                for hero, trait in zip(meta["heroes"], hero_traits)
            ]
            if len(trait_ids) != len(experts):
                raise SystemExit("英雄数量与特性列数量不一致，无法一一对应专家")
            policy = MoEActorCritic(
                obs_dim=int(meta["feature_size"]),
                action_dim=num_actions,
                buy_dim=num_items + 1,
                hidden_sizes=args.hidden,
                expert_hidden=args.moe_expert_hidden,
                experts=experts,
                trait_ids=trait_ids,
                trait_columns=trait_columns,
            ).to(device)
            if args.moe_trunk_init:
                warm, warm_payload = load_checkpoint(args.moe_trunk_init, map_location="cpu")
                warm_config = warm.config()
                if tuple(warm_config.get("hidden_sizes") or ()) != tuple(args.hidden):
                    raise SystemExit(
                        f"--moe-trunk-init 的主干尺寸与当前不一致：{warm_config.get('hidden_sizes')} != {list(args.hidden)}"
                    )
                trunk_state = {
                    key[len("trunk.") :]: value
                    for key, value in warm.state_dict().items()
                    if key.startswith("trunk.")
                }
                policy.trunk.load_state_dict(trunk_state)
                print(
                    f"MoE 主干预热完成：{args.moe_trunk_init}（专家头随机初始化）",
                    flush=True,
                )
        start_update = args.start_update
        if args.resume:
            loaded, payload = load_checkpoint(args.resume, map_location="cpu")
            if payload.get("feature_names") != feature_names:
                loaded, payload, _ = adapt_checkpoint_to_features(
                    payload, feature_names
                )
            if loaded.config() != policy.config():
                raise SystemExit(f"resume checkpoint 结构不匹配：{loaded.config()} != {policy.config()}")
            policy.load_state_dict(loaded.state_dict())
            if start_update < 0:
                start_update = int(payload.get("update", 0))
        hard_opponent_model = None
        hard_opponent_max_buys = 1
        if args.hard_opponent:
            hard_opponent_model, hard_payload = load_checkpoint(
                args.hard_opponent, map_location="cpu"
            )
            if hard_payload.get("feature_names") != feature_names:
                hard_opponent_model, hard_payload, _ = adapt_checkpoint_to_features(
                    hard_payload, feature_names
                )
            if hard_opponent_model.config() != policy.config() and not _opponent_compatible(
                policy.config(), hard_opponent_model.config()
            ):
                raise SystemExit(
                    f"固定困难对手结构不兼容：{hard_opponent_model.config()} != {policy.config()}"
                )
            hard_opponent_max_buys = checkpoint_max_buys(hard_payload)
            hard_opponent_model = frozen_copy(hard_opponent_model.to(device))
        policy_anchor = None
        if args.policy_kl > 0.0:
            anchor_path = args.policy_kl_anchor or args.resume
            anchor_model, anchor_payload = load_checkpoint(
                anchor_path, map_location="cpu"
            )
            if anchor_payload.get("feature_names") != feature_names:
                anchor_model, anchor_payload, _ = adapt_checkpoint_to_features(
                    anchor_payload, feature_names
                )
            if anchor_model.config() != policy.config():
                raise SystemExit(
                    f"KL 参考模型结构不匹配：{anchor_path}"
                )
            policy_anchor = frozen_copy(anchor_model.to(device))
        if args.moe_freeze_trunk:
            if not args.moe:
                raise SystemExit("--moe-freeze-trunk 只能与 --moe 一起使用")
            for parameter in policy.trunk.parameters():
                parameter.requires_grad_(False)
            frozen_trunk_params = sum(p.numel() for p in policy.trunk.parameters())
            print(
                f"MoE 主干已冻结（{frozen_trunk_params} 参数），只训练被路由到的专家头",
                flush=True,
            )
        if start_update < 0:
            start_update = 0
        optimizer = torch.optim.Adam(
            [p for p in policy.parameters() if p.requires_grad], lr=args.lr
        )

        run_config = {
            "args": vars(args),
            "resolved_device": str(device),
            "meta": meta,
        }
        (out_dir / "run_config.json").write_text(
            json.dumps(run_config, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        save_checkpoint(
            out_dir / f"ckpt_{start_update:04d}.pt",
            policy,
            feature_names=feature_names,
            actions=action_names,
            items=item_names,
            update=start_update,
            metadata={"seed": args.seed, "resume": args.resume or None},
            buy_mode="sequence",
            max_buys=max_buys,
        )

        n = args.envs
        opponent_pool: list[ActorCritic] = []
        opponent_pool_max_buys: list[int] = []
        for anchor_path in args.anchors:
            anchor_model, anchor_payload = load_checkpoint(
                anchor_path, map_location="cpu"
            )
            if anchor_payload.get("feature_names") != feature_names:
                anchor_model, anchor_payload, _ = adapt_checkpoint_to_features(
                    anchor_payload, feature_names
                )
            if anchor_model.config() != policy.config() and not _opponent_compatible(
                policy.config(), anchor_model.config()
            ):
                # 对手只作陪练，不要求与 learner 同构（如普通模型 vs MoE），但输入输出维度必须一致
                raise SystemExit(f"anchor 结构不兼容：{anchor_path}")
            opponent_pool.append(frozen_copy(anchor_model.to(device)))
            opponent_pool_max_buys.append(checkpoint_max_buys(anchor_payload))
        anchor_count = len(opponent_pool)
        anchor_hero_indices: list[int | None] = []
        if args.anchor_heroes:
            if len(args.anchor_heroes) != len(args.anchors):
                raise SystemExit(
                    f"--anchor-heroes 数量（{len(args.anchor_heroes)}）"
                    f"必须与 --anchors（{len(args.anchors)}）一致"
                )
            try:
                anchor_hero_indices = parse_anchor_heroes(
                    list(args.anchor_heroes), list(meta["heroes"])
                )
            except ValueError as exc:
                raise SystemExit(str(exc))
        anchor_has_fixed_hero = any(hero is not None for hero in anchor_hero_indices)
        print(
            f"续训起点={start_update} 锚点={anchor_count} 最近快照上限={args.pool_size}",
            flush=True,
        )
        if anchor_has_fixed_hero:
            fixed_desc = [
                f"{hero}({Path(path).stem})"
                for hero, path in zip(args.anchor_heroes, args.anchors)
                if hero not in ("", "random", "-", "none", "随机")
            ]
            print("陪练英雄固定=" + ", ".join(fixed_desc), flush=True)
        if combo_sampler is not None:
            info = combo_sampler.describe()
            print(
                f"组合池={info['name']} 构筑数={info['combos']} 全随机探索={combo_explore:.0%}",
                flush=True,
            )
        if specialist_hero_index is not None:
            print(f"英雄专精={args.specialist_hero} learner 固定 0 号座位", flush=True)
        if args.berserker_rule_prob > 0.0:
            print(
                f"狂战士规则对手={args.berserker_rule_prob:.0%}",
                flush=True,
            )
        if hard_opponent_model is not None:
            print(
                f"固定困难对手={args.hard_opponent} 温度={args.hard_opponent_temperature:.2f} "
                f"出场概率={args.hard_opponent_prob:.0%}",
                flush=True,
            )
        if action_bonuses:
            print(
                f"动作奖励强化={format_action_bonus_text(action_bonuses)}"
                "（仅训练期奖励，不改游戏规则）",
                flush=True,
            )
        if action_targets:
            print(
                f"动作预期训练={format_action_target_text(action_targets)}"
                f"（辅助损失系数 {action_target_coef}，仅训练期）",
                flush=True,
            )

        def sample_opp_ids(count: int) -> np.ndarray:
            return np.asarray(
                [
                    sample_opponent_id(
                        opponent_pool,
                        rng,
                        anchor_count,
                        args.anchor_prob,
                        args.random_prob,
                        args.teacher_prob,
                        args.hard_opponent_prob,
                        args.berserker_rule_prob,
                    )
                    for _ in range(count)
                ],
                dtype=np.int64,
            )

        def make_reset_kwargs(
            count: int,
            reset_opp_ids: np.ndarray,
            seats: np.ndarray,
        ) -> dict[str, Any]:
            payload: dict[str, Any] = {"seeds": [next_env_seed() for _ in range(count)]}
            if (
                combo_sampler is not None
                or specialist_hero_index is not None
                or args.moe
                or anchor_has_fixed_hero
            ):
                heroes: list[list[int]] = []
                skills: list[list[int]] = []
                for index in range(count):
                    if combo_sampler is not None:
                        h, s = combo_sampler.sample_pair(rng, combo_explore)
                    else:
                        h = [int(rng.integers(0, hero_count)), int(rng.integers(0, hero_count))]
                        s = [int(rng.integers(0, skill_count)), int(rng.integers(0, skill_count))]
                    if specialist_hero_index is not None:
                        # 专精/MoE/狂战士规则时 learner 固定 0 号座位
                        h[0] = int(specialist_hero_index)
                        s[0] = int(rng.integers(0, skill_count))
                    opp_id = int(reset_opp_ids[index])
                    if opp_id == -4:
                        if (
                            specialist_hero_index is None
                            and not args.moe
                            and args.berserker_rule_prob <= 0.0
                        ):
                            raise RuntimeError("狂战士规则对手需要 learner 固定 0 号座位")
                        h[1] = int(berserker_hero_index)
                        s[1] = int(healing_skill_index)
                    else:
                        place_anchor_hero(
                            [h], 0, seats, opp_id, anchor_hero_indices
                        )
                    heroes.append(h)
                    skills.append(s)
                payload["heroes"] = heroes
                payload["skills"] = skills
            return payload

        opp_ids = sample_opp_ids(n)
        learner_seats = (
            np.zeros(n, dtype=np.int64)
            if (specialist_hero_index is not None or args.moe or args.berserker_rule_prob > 0.0)
            else rng.integers(0, 2, size=n, dtype=np.int64)
        )
        initial_reset = make_reset_kwargs(n, opp_ids, learner_seats)
        initial_results = bridge.vec_reset(**initial_reset)["results"]
        obs_pair, action_pair, buy_pair = unpack_results(initial_results)
        gold_pair = unpack_gold(initial_results)
        active_heroes = np.zeros((n, 2), dtype=np.int64)
        active_skills = np.zeros((n, 2), dtype=np.int64)
        if "heroes" in initial_reset:
            active_heroes[:] = np.asarray(initial_reset["heroes"], dtype=np.int64)
            active_skills[:] = np.asarray(initial_reset["skills"], dtype=np.int64)
        rule_states = [BerserkerRuleState() for _ in range(n)]
        episode_rounds = np.zeros(n, dtype=np.int64)

        total_episodes = 0
        total_wins = 0
        total_losses = 0
        total_draws = 0
        combo_wins = np.zeros((len(meta["heroes"]), len(meta["skills"])), dtype=np.float64)
        combo_draws = np.zeros_like(combo_wins)
        combo_games = np.zeros_like(combo_wins)
        hero_wins = np.zeros(len(meta["heroes"]), dtype=np.float64)
        hero_draws = np.zeros_like(hero_wins)
        hero_games = np.zeros_like(hero_wins)
        started_at = time.time()
        metrics_file = metrics_path.open("a", encoding="utf-8")
        last_update = start_update

        for local_update in range(1, args.updates + 1):
            update = start_update + local_update
            last_update = update
            policy.eval()
            (obs_buf, action_mask_buf, buy_mask_buf, gold_buf, action_buf, buy_token_buf,
             logp_buf, value_buf, reward_buf, done_buf) = ([] for _ in range(10))
            batch_wins = batch_losses = batch_draws = 0
            batch_rounds: list[int] = []
            batch_returns: list[float] = []
            buy_count = 0
            buy_any = 0
            pray_actions = 0
            action_bonus_triggers: dict[str, int] = {}
            steps_per_update = max(1, math.ceil(args.horizon / n))

            with torch.no_grad():
                for _ in range(steps_per_update):
                    row = np.arange(n)
                    obs_l_np = obs_pair[row, learner_seats]
                    am_l_np = action_pair[row, learner_seats]
                    bm_l_np = buy_pair[row, learner_seats]
                    gold_l_np = gold_pair[row, learner_seats]

                    obs_l = torch.from_numpy(obs_l_np).to(device)
                    am_l = torch.from_numpy(am_l_np).to(device)

                    learner_sample = sample_actions_and_buys(
                        policy,
                        obs_l,
                        am_l,
                        bm_l_np,
                        gold_l_np,
                        prices,
                        max_buys,
                        slot_index=slot_index,
                    )
                    action_l = learner_sample["action"]
                    buy_tokens_l = learner_sample["tokens"]
                    learner_buys = learner_sample["items"]
                    logp_l = learner_sample["logp"]
                    value_l = learner_sample["value"]
                    pray_actions += int(np.count_nonzero(action_l == pray_index))

                    opp_action = np.zeros(n, dtype=np.int64)
                    opp_buy_map: dict[int, list[int]] = {}
                    opp_steps = 1 - learner_seats
                    obs_o_np = obs_pair[row, opp_steps]
                    am_o_np = action_pair[row, opp_steps]
                    bm_o_np = buy_pair[row, opp_steps]
                    gold_o_np = gold_pair[row, opp_steps]

                    def set_single_buys(buy_choices: np.ndarray, env_indices: np.ndarray) -> None:
                        for k, env_index in enumerate(env_indices):
                            choice = int(buy_choices[k])
                            if choice > 0:
                                opp_buy_map[int(env_index)] = [choice - 1]

                    # 祈福规则教师陪练
                    teacher_idx = np.flatnonzero(opp_ids == -2)
                    if teacher_idx.size:
                        teacher_fn = (
                            scripted_counter_actions
                            if args.teacher_kind == "counter"
                            else scripted_prayer_actions
                        )
                        ta, tb = teacher_fn(
                            obs_o_np[teacher_idx],
                            am_o_np[teacher_idx],
                            bm_o_np[teacher_idx],
                            rng,
                        )
                        opp_action[teacher_idx] = ta
                        set_single_buys(tb, teacher_idx)

                    hard_idx = np.flatnonzero(opp_ids == -3)
                    if hard_idx.size:
                        if hard_opponent_model is None:
                            raise RuntimeError("抽到了固定困难对手，但未加载模型")
                        sample = sample_actions_and_buys(
                            hard_opponent_model,
                            torch.from_numpy(obs_o_np[hard_idx]).to(device),
                            torch.from_numpy(am_o_np[hard_idx]).to(device),
                            bm_o_np[hard_idx],
                            gold_o_np[hard_idx],
                            prices,
                            hard_opponent_max_buys,
                            slot_index=slot_index,
                            temperature=args.hard_opponent_temperature,
                        )
                        opp_action[hard_idx] = sample["action"]
                        for k, env_index in enumerate(hard_idx):
                            opp_buy_map[int(env_index)] = sample["items"][k]

                    # 随机基线
                    rand_idx = np.flatnonzero(opp_ids == -1)
                    if rand_idx.size:
                        ra, rb = random_opponent_actions(am_o_np[rand_idx], bm_o_np[rand_idx], rng)
                        opp_action[rand_idx] = ra
                        set_single_buys(rb, rand_idx)

                    # 狂战士规则对手（可一次购买多件）
                    rule_idx = np.flatnonzero(opp_ids == -4)
                    if rule_idx.size:
                        rule_action, rule_buys = scripted_berserker_actions(
                            obs_o_np[rule_idx],
                            am_o_np[rule_idx],
                            bm_o_np[rule_idx],
                            [rule_states[int(i)] for i in rule_idx],
                            rng,
                            max_rounds=max_rounds,
                        )
                        opp_action[rule_idx] = rule_action
                        for position, env_index in enumerate(rule_idx):
                            opp_buy_map[int(env_index)] = [
                                int(item) for item in rule_buys[position]
                            ]

                    # 历史快照按模型分组批量推理
                    model_opp_ids = np.unique(opp_ids[opp_ids >= 0])
                    for oid in model_opp_ids:
                        idxs = np.flatnonzero(opp_ids == oid)
                        obs_o = torch.from_numpy(obs_o_np[idxs]).to(device)
                        am_o = torch.from_numpy(am_o_np[idxs]).to(device)
                        sample = sample_actions_and_buys(
                            opponent_pool[int(oid)],
                            obs_o,
                            am_o,
                            bm_o_np[idxs],
                            gold_o_np[idxs],
                            prices,
                            opponent_pool_max_buys[int(oid)],
                            slot_index=slot_index,
                        )
                        opp_action[idxs] = sample["action"]
                        for k, env_index in enumerate(idxs):
                            opp_buy_map[int(env_index)] = sample["items"][k]

                    obs_buf.append(obs_l_np.copy())
                    action_mask_buf.append(am_l_np.copy())
                    buy_mask_buf.append(bm_l_np.copy())
                    gold_buf.append(gold_l_np.copy())
                    action_buf.append(action_l.copy())
                    buy_token_buf.append(buy_tokens_l.copy())
                    logp_buf.append(logp_l.copy())
                    value_buf.append(value_l.copy())
                    buy_count += int(sum(len(buys) for buys in learner_buys))
                    buy_any += int(sum(1 for buys in learner_buys if buys))

                    actions_batch: list[list[Any]] = []
                    for i in range(n):
                        la = compact_action_buys(action_l[i], learner_buys[i], action_names)
                        oa = compact_action_buys(
                            opp_action[i], opp_buy_map.get(i, []), action_names
                        )
                        actions_batch.append([la, oa] if learner_seats[i] == 0 else [oa, la])

                    stepped = bridge.vec_step(
                        actions_batch,
                        events=bool(args.berserker_rule_prob > 0.0 or action_bonuses),
                    )
                    results = stepped["results"]
                    if rule_idx.size:
                        for env_index in rule_idx:
                            update_berserker_rule_state(
                                rule_states[int(env_index)],
                                results[int(env_index)].get("events") or [],
                                1,
                            )
                    rewards = np.asarray(
                        [r["rewards"][int(learner_seats[i])] for i, r in enumerate(results)],
                        dtype=np.float32,
                    )
                    if action_bonuses:
                        triggers = apply_action_bonus(
                            rewards,
                            results,
                            learner_seats,
                            action_l,
                            action_names,
                            action_bonuses,
                        )
                        for action_name, count in triggers.items():
                            action_bonus_triggers[action_name] = (
                                action_bonus_triggers.get(action_name, 0) + count
                            )
                    dones = np.asarray([bool(r["done"]) for r in results], dtype=np.float32)
                    reward_buf.append(rewards)
                    done_buf.append(dones)

                    new_obs, new_action_mask, new_buy_mask = unpack_results(results)
                    obs_pair[:] = new_obs
                    action_pair[:] = new_action_mask
                    buy_pair[:] = new_buy_mask
                    gold_pair[:] = unpack_gold(results)
                    episode_rounds += 1

                    done_indices = np.flatnonzero(dones > 0.5)
                    if done_indices.size:
                        for i in done_indices:
                            winner = results[int(i)].get("winner")
                            seat = int(learner_seats[i])
                            if combo_sampler is not None:
                                hero = int(active_heroes[i, seat])
                                skill = int(active_skills[i, seat])
                                combo_games[hero, skill] += 1
                                hero_games[hero] += 1
                                if winner is None:
                                    combo_draws[hero, skill] += 1
                                    hero_draws[hero] += 1
                                elif int(winner) == seat:
                                    combo_wins[hero, skill] += 1
                                    hero_wins[hero] += 1
                            if winner is None:
                                batch_draws += 1
                            elif int(winner) == seat:
                                batch_wins += 1
                            else:
                                batch_losses += 1
                            episode_rounds[i] = 0

                        new_opp_ids = sample_opp_ids(int(done_indices.size))
                        for env_idx in done_indices:
                            learner_seats[env_idx] = (
                                0
                                if (
                                    specialist_hero_index is not None
                                    or args.moe
                                    or args.berserker_rule_prob > 0.0
                                )
                                else int(rng.integers(0, 2))
                            )
                        reset_kwargs = make_reset_kwargs(
                            int(done_indices.size),
                            new_opp_ids,
                            learner_seats[done_indices],
                        )
                        reset_results = bridge.vec_reset(
                            indices=[int(i) for i in done_indices],
                            **reset_kwargs,
                        )["results"]
                        r_obs, r_am, r_bm = unpack_results(reset_results)
                        r_gold = unpack_gold(reset_results)
                        for k, env_idx in enumerate(done_indices):
                            obs_pair[env_idx] = r_obs[k]
                            action_pair[env_idx] = r_am[k]
                            buy_pair[env_idx] = r_bm[k]
                            gold_pair[env_idx] = r_gold[k]
                            if "heroes" in reset_kwargs:
                                active_heroes[env_idx] = np.asarray(
                                    reset_kwargs["heroes"][k], dtype=np.int64
                                )
                                active_skills[env_idx] = np.asarray(
                                    reset_kwargs["skills"][k], dtype=np.int64
                                )
                            opp_ids[env_idx] = int(new_opp_ids[k])
                            rule_states[env_idx] = BerserkerRuleState()

                row = np.arange(n)
                last_obs = torch.from_numpy(obs_pair[row, learner_seats]).to(device)
                _, _, last_values_t = policy(last_obs)
                last_values = last_values_t.cpu().numpy().astype(np.float32)

            # 向量化 GAE（各环境独立递推）
            t_len = len(reward_buf)
            rewards_t = np.stack(reward_buf)
            dones_t = np.stack(done_buf)
            values_t = np.stack(value_buf)
            advantages = np.zeros((t_len, n), dtype=np.float32)
            last_gae = np.zeros(n, dtype=np.float32)
            next_values = last_values
            for t in reversed(range(t_len)):
                nonterminal = 1.0 - dones_t[t]
                delta = rewards_t[t] + args.gamma * next_values * nonterminal - values_t[t]
                last_gae = delta + args.gamma * args.gae_lambda * nonterminal * last_gae
                advantages[t] = last_gae
                next_values = values_t[t]
            returns = advantages + values_t

            obs_flat = torch.from_numpy(np.stack(obs_buf).reshape(-1, policy.obs_dim)).to(device)
            am_flat = torch.from_numpy(np.stack(action_mask_buf).reshape(-1, num_actions)).to(device)
            bm_flat = torch.from_numpy(np.stack(buy_mask_buf).reshape(-1, num_items + 1)).to(device)
            act_flat = torch.from_numpy(np.stack(action_buf).reshape(-1)).to(device)
            tokens_np = np.stack(buy_token_buf).reshape(-1, max_buys)
            gold_np = np.stack(gold_buf).reshape(-1)
            bm_np = np.stack(buy_mask_buf).reshape(-1, num_items + 1)
            slot_masks_np, valid_np = sequence_slot_masks(bm_np, gold_np, tokens_np, prices)
            tokens_flat = torch.from_numpy(tokens_np).to(device)
            slot_masks_flat = torch.from_numpy(slot_masks_np).to(device)
            valid_flat = torch.from_numpy(valid_np.astype(np.float32)).to(device)
            slot_obs_all = obs_flat.unsqueeze(1).expand(-1, max_buys, -1).clone()
            if slot_index >= 0 and max_buys > 1:
                for slot_no in range(1, max_buys):
                    slot_obs_all[:, slot_no, slot_index] = slot_no / (max_buys - 1)
            old_logp_flat = torch.from_numpy(np.stack(logp_buf).reshape(-1)).to(device)
            adv_flat = torch.from_numpy(advantages.reshape(-1)).to(device)
            ret_flat = torch.from_numpy(returns.reshape(-1)).to(device)
            adv_flat = (adv_flat - adv_flat.mean()) / (adv_flat.std(unbiased=False) + 1e-8)

            total_episodes += batch_wins + batch_losses + batch_draws
            total_wins += batch_wins
            total_losses += batch_losses
            total_draws += batch_draws

            policy.train()
            batch_size = adv_flat.shape[0]
            mb_size = min(args.minibatch, batch_size)
            policy_losses: list[float] = []
            value_losses: list[float] = []
            entropies: list[float] = []
            kls: list[float] = []
            anchor_kls: list[float] = []
            clip_fracs: list[float] = []
            pray_probs: list[float] = []
            target_prob_logs: dict[str, list[float]] = {
                action: [] for action in action_targets
            }

            for _epoch in range(args.epochs):
                perm = torch.randperm(batch_size, device=device)
                for start in range(0, batch_size, mb_size):
                    idx = perm[start:start + mb_size]
                    slot_obs_batch = slot_obs_all[idx]
                    batch_obs = int(idx.shape[0])
                    slot_action_logits, slot_buy_logits, slot_values = policy(
                        slot_obs_batch.reshape(-1, policy.obs_dim)
                    )
                    action_logits = slot_action_logits.view(batch_obs, max_buys, -1)[:, 0, :]
                    buy_logits_slots = slot_buy_logits.view(batch_obs, max_buys, -1)
                    new_values = slot_values.view(batch_obs, max_buys)[:, 0]
                    dist_a, _ = policy.masked_distributions(
                        action_logits, buy_logits_slots[:, 0, :], am_flat[idx], bm_flat[idx]
                    )
                    mean_pray_prob = masked_pray_probability(
                        dist_a.probs, am_flat[idx], pray_index
                    )
                    buy_logp, buy_entropy_slots = sequence_buy_logprob_entropy(
                        buy_logits_slots,
                        slot_masks_flat[idx],
                        tokens_flat[idx],
                    )
                    valid_f = valid_flat[idx]
                    slot_denom = valid_f.sum(dim=1).clamp(min=1.0)
                    new_logp = dist_a.log_prob(act_flat[idx]) + (
                        buy_logp * valid_f
                    ).sum(dim=1)
                    log_ratio = new_logp - old_logp_flat[idx]
                    ratio = log_ratio.exp()
                    surr1 = ratio * adv_flat[idx]
                    surr2 = ratio.clamp(1.0 - args.clip, 1.0 + args.clip) * adv_flat[idx]
                    policy_loss = -torch.min(surr1, surr2).mean()
                    value_loss = 0.5 * (new_values - ret_flat[idx]).pow(2).mean()
                    buy_entropy = ((buy_entropy_slots * valid_f).sum(dim=1) / slot_denom).mean()
                    entropy = dist_a.entropy().mean() + buy_entropy
                    if policy_anchor is not None:
                        anchor_kl = anchor_policy_kl_sequence(
                            policy,
                            policy_anchor,
                            slot_obs_batch,
                            am_flat[idx],
                            slot_masks_flat[idx],
                            valid_f,
                            tokens_flat[idx],
                        )
                    else:
                        anchor_kl = policy_loss.new_zeros(())
                    loss = (
                        policy_loss
                        + args.value_coef * value_loss
                        - args.entropy * entropy
                        + args.policy_kl * anchor_kl
                    )
                    if action_targets:
                        for target_action, target_value in action_targets.items():
                            avg_prob = masked_action_probability(
                                dist_a.probs,
                                am_flat[idx],
                                target_indices[target_action],
                            )
                            target_prob_logs[target_action].append(float(avg_prob.item()))
                            loss = loss + action_target_coef * (
                                avg_prob - target_value
                            ).pow(2)

                    optimizer.zero_grad(set_to_none=True)
                    loss.backward()
                    torch.nn.utils.clip_grad_norm_(policy.parameters(), args.max_grad_norm)
                    optimizer.step()

                    with torch.no_grad():
                        approx_kl = ((ratio - 1.0) - log_ratio).mean().item()
                        clip_frac = ((ratio - 1.0).abs() > args.clip).float().mean().item()
                    policy_losses.append(float(policy_loss.item()))
                    value_losses.append(float(value_loss.item()))
                    entropies.append(float(entropy.item()))
                    kls.append(float(approx_kl))
                    anchor_kls.append(float(anchor_kl.item()))
                    clip_fracs.append(float(clip_frac))
                    pray_probs.append(float(mean_pray_prob.item()))

            combo_updates = 0
            hero_updates = 0
            combo_games_window = int(combo_games.sum())
            hero_games_window = int(hero_games.sum())
            hero_scores: dict[int, float] = {}
            if (
                combo_sampler is not None
                and args.adaptive_combos
                and update % args.combo_update_every == 0
            ):
                scores: dict[tuple[int, int], float] = {}
                for hero, skill in combo_sampler.builds:
                    games = float(combo_games[hero, skill])
                    if games >= args.combo_min_games:
                        wins = float(combo_wins[hero, skill])
                        draws = float(combo_draws[hero, skill])
                        scores[(hero, skill)] = (wins + 0.5 * draws + 1.0) / (games + 2.0)
                combo_updates = combo_sampler.update_weights(scores, floor=args.combo_floor)
            if (
                combo_sampler is not None
                and args.adaptive_heroes
                and update % args.combo_update_every == 0
            ):
                for hero in range(len(meta["heroes"])):
                    games = float(hero_games[hero])
                    if games >= args.combo_min_games:
                        wins = float(hero_wins[hero])
                        draws = float(hero_draws[hero])
                        # Beta(2, 2) 先验让小样本得分收敛在 0.5 附近。
                        hero_scores[hero] = (wins + 0.5 * draws + 2.0) / (games + 4.0)
                hero_updates = combo_sampler.update_hero_weights(
                    hero_scores,
                    floor=args.hero_floor,
                )
            if combo_updates or hero_updates:
                snapshot = {
                    "update": update,
                    "games_window": combo_games_window,
                    "decay": args.combo_decay,
                    "floor": args.combo_floor,
                    "builds": combo_sampler.weights_snapshot(),
                    "hero_games_window": hero_games_window,
                    "hero_floor": args.hero_floor,
                    "hero_scores": {
                        meta["heroes"][hero]: round(score, 6)
                        for hero, score in hero_scores.items()
                    },
                    "heroes": combo_sampler.hero_weights_snapshot(),
                }
                (out_dir / "combo_weights.json").write_text(
                    json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
            if args.adaptive_combos and combo_updates:
                combo_wins *= args.combo_decay
                combo_draws *= args.combo_decay
                combo_games *= args.combo_decay
            if args.adaptive_heroes and hero_updates:
                hero_wins *= args.combo_decay
                hero_draws *= args.combo_decay
                hero_games *= args.combo_decay

            policy.eval()
            elapsed = time.time() - started_at
            metrics = {
                "update": update,
                "device": str(device),
                "envs": n,
                "steps": batch_size,
                "episodes_batch": batch_wins + batch_losses + batch_draws,
                "win_rate_batch": batch_wins / max(1, batch_wins + batch_losses + batch_draws),
                "wins": batch_wins,
                "losses": batch_losses,
                "draws": batch_draws,
                "win_rate_total": total_wins / max(1, total_episodes),
                "total_episodes": total_episodes,
                "mean_return": float(ret_flat.mean().item()),
                "policy_loss": float(np.mean(policy_losses)),
                "value_loss": float(np.mean(value_losses)),
                "entropy": float(np.mean(entropies)),
                "approx_kl": float(np.mean(kls)),
                "anchor_policy_kl": float(np.mean(anchor_kls)),
                "clip_frac": float(np.mean(clip_fracs)),
                "buy_rate": buy_any / max(1, batch_size),
                "buys_per_round": buy_count / max(1, batch_size),
                "pray_rate": pray_actions / max(1, batch_size),
                "pray_prob": float(np.mean(pray_probs)),
                "action_target_probs": {
                    action: float(np.mean(values)) if values else None
                    for action, values in target_prob_logs.items()
                },
                "pray_bonus_triggers": int(action_bonus_triggers.get("pray", 0)),
                "action_bonus_triggers": action_bonus_triggers,
                "pool_size": len(opponent_pool),
                "combo_games_window": combo_games_window,
                "combo_weight_updates": combo_updates,
                "hero_games_window": hero_games_window,
                "hero_weight_updates": hero_updates,
                "hero_scores": {
                    meta["heroes"][hero]: round(score, 6)
                    for hero, score in hero_scores.items()
                },
                "hero_sampling_weights": (
                    combo_sampler.hero_weights_snapshot()
                    if combo_sampler is not None and args.adaptive_heroes
                    else []
                ),
                "elapsed_sec": round(elapsed, 2),
            }
            metrics_file.write(json.dumps(metrics, ensure_ascii=False) + "\n")
            metrics_file.flush()
            if args.target_games > 0:
                progress = f"[u{update} 目标{args.target_games}局 已完成{total_episodes}局]"
            else:
                progress = f"[{update:03d}/{start_update + args.updates}]"
            print(
                f"{progress} "
                f"win={metrics['win_rate_batch']:.3f} "
                f"ret={metrics['mean_return']:.3f} "
                f"ent={metrics['entropy']:.3f} "
                f"kl={metrics['approx_kl']:.4f} "
                f"anchor_kl={metrics['anchor_policy_kl']:.4f} "
                f"buy={metrics['buy_rate']:.3f} "
                f"buys={metrics['buys_per_round']:.2f} "
                f"pray={metrics['pray_rate']:.3f} "
                f"pool={len(opponent_pool)} "
                f"elapsed={elapsed:.1f}s",
                flush=True,
            )

            if args.snapshot_every > 0 and update % args.snapshot_every == 0:
                opponent_pool.append(frozen_copy(policy))
                opponent_pool_max_buys.append(max_buys)
                if len(opponent_pool) > anchor_count + args.pool_size:
                    opponent_pool.pop(anchor_count)
                    opponent_pool_max_buys.pop(anchor_count)

            final_update = start_update + args.updates
            reached_target = args.target_games > 0 and total_episodes >= args.target_games
            if (
                (args.save_every > 0 and update % args.save_every == 0)
                or update == final_update
                or reached_target
            ):
                save_checkpoint(
                    out_dir / f"ckpt_{update:04d}.pt",
                    policy,
                    feature_names=feature_names,
                    actions=action_names,
                    items=item_names,
                    update=update,
                    metadata={"seed": args.seed, "metrics": metrics, "total_episodes": total_episodes},
                    buy_mode="sequence",
                    max_buys=max_buys,
                )
            if reached_target:
                print(
                    f"已达到目标训练局数：{total_episodes}/{args.target_games} 局，停止训练",
                    flush=True,
                )
                break

        save_checkpoint(
            out_dir / "latest.pt",
            policy,
            feature_names=feature_names,
            actions=action_names,
            items=item_names,
            update=last_update,
            metadata={
                "seed": args.seed,
                "anchors": args.anchors,
                "total_episodes": total_episodes,
                "target_games": args.target_games,
            },
            buy_mode="sequence",
            max_buys=max_buys,
        )
        metrics_file.close()
        print(f"训练完成：{out_dir}（更新至 u{last_update}，累计 {total_episodes} 局）", flush=True)


if __name__ == "__main__":
    main()
