"""HeroBattle 多模型共演化 PPO 训练器。

与 ``train_ppo.py`` 的区别：

* 联赛中的每个模型都是独立、可训练的 PPO 参与者；
* 每个环境随机抽取两个不同参与者，双方在下一回合都使用自己的策略；
* 一局结束后，双方分别保存轨迹和终局奖励，并在同一轮各自更新参数；
* 支持不同规模的网络。新模型可以从旧模型扩展容量后开始训练，既保留已有棋力，
  又获得额外的非线性表达能力。

训练仍然只使用终局胜负奖励（胜 +1、负 -1、平 0），不额外奖励买贵装备或攒钱。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import sys
import time
from dataclasses import dataclass, field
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
from sim.ppo_model import (
    ActorCritic,
    adapt_checkpoint_to_features,
    load_checkpoint,
    save_checkpoint,
)
from sim.scripted_berserker import (
    BERSERKER_HERO_NAME,
    HEALING_SKILL_NAME,
    BerserkerRuleState,
    scripted_berserker_actions,
    update_berserker_rule_state,
)
from sim.train_ppo import compact_action, sample_policy, unpack_results

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")


def compact_rule_action(
    action_idx: int,
    item_indices: list[int],
    actions: list[str],
) -> Any:
    action = actions[int(action_idx)]
    if not item_indices:
        return action
    return {"action": action, "buys": [int(index) for index in item_indices]}


DEFAULT_RESEARCH = REPO_DIR / "sim/runs/ppo-equipment-v24-converge-to980/ckpt_0980.pt"
DEFAULT_COUNTER = REPO_DIR / "sim/runs/ppo-equipment-v27-counter-refine/ckpt_1120.pt"
DEFAULT_HARD = REPO_DIR / "sim/runs/migrated-v19/ckpt_hard_v16_1125.pt"


def default_league_config() -> dict[str, Any]:
    """默认联赛：一个大容量新模型 + 三份可训练的既有模型副本。"""
    return {
        "name": "coevolution-v1",
        "participants": [
            {
                "name": "tactician",
                "checkpoint": str(DEFAULT_RESEARCH),
                "hidden_sizes": [256, 256],
                "lr": 1.2e-4,
                "temperature": 1.0,
            },
            {
                "name": "research",
                "checkpoint": str(DEFAULT_RESEARCH),
                "lr": 6e-5,
                "temperature": 1.0,
            },
            {
                "name": "counter",
                "checkpoint": str(DEFAULT_COUNTER),
                "lr": 6e-5,
                "temperature": 1.0,
            },
            {
                "name": "hard",
                "checkpoint": str(DEFAULT_HARD),
                "lr": 6e-5,
                "temperature": 1.0,
            },
        ],
    }


@dataclass
class PPOSettings:
    epochs: int = 4
    minibatch: int = 256
    gamma: float = 0.99
    gae_lambda: float = 0.95
    clip: float = 0.2
    entropy: float = 0.01
    value_coef: float = 0.5
    max_grad_norm: float = 0.5


@dataclass
class WindowStats:
    action_counts: np.ndarray
    buy_counts: np.ndarray
    timing_counts: np.ndarray
    basic_eligible: np.ndarray
    save_when_basic_eligible: np.ndarray

    @classmethod
    def empty(cls, num_participants: int, num_actions: int, buy_dim: int) -> "WindowStats":
        return cls(
            action_counts=np.zeros((num_participants, num_actions), dtype=np.int64),
            buy_counts=np.zeros((num_participants, buy_dim), dtype=np.int64),
            timing_counts=np.zeros((num_participants, 3, 3, 3), dtype=np.int64),
            basic_eligible=np.zeros((num_participants,), dtype=np.int64),
            save_when_basic_eligible=np.zeros((num_participants,), dtype=np.int64),
        )

    def add(self, other: "WindowStats") -> None:
        self.action_counts += other.action_counts
        self.buy_counts += other.buy_counts
        self.timing_counts += other.timing_counts
        self.basic_eligible += other.basic_eligible
        self.save_when_basic_eligible += other.save_when_basic_eligible


@dataclass
class Participant:
    name: str
    model: ActorCritic
    optimizer: torch.optim.Optimizer
    lr: float
    temperature: float = 1.0
    learn: bool = True
    human_action_coef: float = 0.0
    human_buy_coef: float = 0.0
    source_checkpoint: str | None = None
    init_mode: str = "random"
    update_count: int = 0
    initial_parameters: torch.Tensor = field(
        repr=False, default_factory=lambda: torch.empty(0)
    )

    def parameter_count(self) -> int:
        return int(sum(parameter.numel() for parameter in self.model.parameters()))

    def parameter_delta_l2(self) -> float:
        current = torch.cat([p.detach().reshape(-1).cpu() for p in self.model.parameters()])
        return float(torch.linalg.vector_norm(current - self.initial_parameters).item())


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="HeroBattle 多模型共演化 PPO 训练")
    parser.add_argument("--updates", type=int, default=30, help="共演化更新轮数")
    parser.add_argument("--envs", type=int, default=32, help="并行环境数")
    parser.add_argument(
        "--horizon",
        type=int,
        default=2048,
        help="每轮收集的双方决策总数（不是单个模型的样本数）",
    )
    parser.add_argument("--epochs", type=int, default=4)
    parser.add_argument("--minibatch", type=int, default=256)
    parser.add_argument("--gamma", type=float, default=0.99)
    parser.add_argument("--gae-lambda", type=float, default=0.95)
    parser.add_argument("--clip", type=float, default=0.2)
    parser.add_argument("--entropy", type=float, default=0.01)
    parser.add_argument("--value-coef", type=float, default=0.5)
    parser.add_argument("--max-grad-norm", type=float, default=0.5)
    parser.add_argument("--seed", type=int, default=20261801)
    parser.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
    parser.add_argument("--save-every", type=int, default=5)
    parser.add_argument("--lr-scale", type=float, default=1.0, help="统一缩放所有参与者的学习率")
    parser.add_argument("--config", type=str, default="", help="联赛参与者 JSON 配置")
    parser.add_argument("--resume", type=str, default="", help="从已有联赛目录加载参与者")
    parser.add_argument(
        "--resume-update",
        type=int,
        default=-1,
        help="续训加载的检查点编号；-1 表示加载 latest.pt",
    )
    parser.add_argument(
        "--out",
        type=str,
        default="",
        help="输出目录；全新训练默认 sim/runs/coevolution-v1，续训默认沿用 --resume",
    )
    parser.add_argument("--combos", type=str, default=str(REPO_DIR / "sim/combos.json"))
    parser.add_argument("--combo-explore", type=float, default=0.2)
    parser.add_argument(
        "--expansion-noise",
        type=float,
        default=0.002,
        help="扩展网络时用于打破重复神经元对称性的初始噪声",
    )
    parser.add_argument(
        "--anchor-prob",
        type=float,
        default=0.0,
        help="每局改为对战自己冻结起点模型的概率；其余对局仍在活跃模型间随机配对",
    )
    parser.add_argument(
        "--rule-opponent-prob",
        type=float,
        default=0.0,
        help="每局改为一任活跃模型对战内置狂战士规则模型的概率（0..1）",
    )
    parser.add_argument(
        "--human-data",
        type=str,
        default="",
        help="真人陪练 JSONL；为配置了 human_action_coef / human_buy_coef 的参与者提供低权重行为克隆辅助损失",
    )
    parser.add_argument(
        "--human-action-coef",
        type=float,
        default=0.0,
        help="未在联赛配置单独指定时，所有人使用的真人动作辅助损失系数（默认关闭）",
    )
    parser.add_argument(
        "--human-buy-coef",
        type=float,
        default=0.0,
        help="未在联赛配置单独指定时，所有人使用的真人购买辅助损失系数（默认关闭）",
    )
    parser.add_argument(
        "--human-legacy-weight",
        type=float,
        default=0.35,
        help="旧规则真人样本的降权系数；当前规则样本权重固定为 1",
    )
    parser.add_argument("--node", type=str, default=None)
    return parser.parse_args()


def resolve_device(name: str) -> torch.device:
    if name == "cuda" or (name == "auto" and torch.cuda.is_available()):
        return torch.device("cuda")
    return torch.device("cpu")


def validate_participant_name(name: str) -> str:
    clean = str(name).strip()
    if not clean or not re.fullmatch(r"[A-Za-z0-9_-]+", clean):
        raise ValueError(f"参与者名称只能包含字母、数字、下划线和连字符：{name!r}")
    return clean


def load_league_config(path: str | None) -> dict[str, Any]:
    if not path:
        return default_league_config()
    config_path = Path(path).resolve()
    data = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("participants"), list):
        raise ValueError("联赛配置必须包含 participants 数组")
    return data


def _expanded_index(source_count: int, target_count: int) -> tuple[torch.Tensor, int]:
    if target_count % source_count != 0:
        raise ValueError(
            f"目标宽度 {target_count} 必须是源宽度 {source_count} 的整数倍才能无损扩展"
        )
    ratio = target_count // source_count
    return torch.arange(target_count, dtype=torch.long) // ratio, ratio


def expand_policy(
    source: ActorCritic,
    hidden_sizes: list[int] | tuple[int, ...],
    *,
    noise_std: float = 0.0,
    seed: int = 0,
) -> ActorCritic:
    """把同深度的旧网络扩展到更宽，并保持初始函数不变。

    采用 Net2Wider 的复制与输入扇入缩放。完全相同的复制神经元会一直得到相同梯度，
    因此实际初始化可设置少量噪声打破对称性；``noise_std=0`` 时输出与原网络严格一致。
    """
    target_hidden = tuple(int(x) for x in hidden_sizes)
    source_hidden = tuple(source.hidden_sizes)
    if len(target_hidden) != len(source_hidden):
        raise ValueError(
            f"当前扩展器要求深度一致：source={source_hidden}, target={target_hidden}"
        )
    if not target_hidden:
        raise ValueError("目标 hidden_sizes 不能为空")

    target = ActorCritic(
        obs_dim=source.obs_dim,
        action_dim=source.action_dim,
        buy_dim=source.buy_dim,
        hidden_sizes=target_hidden,
    )
    new_state: dict[str, torch.Tensor] = {}
    source_widths = (source.obs_dim, *source_hidden)
    target_widths = (source.obs_dim, *target_hidden)

    for layer_index, (src_out, src_in, dst_out, dst_in) in enumerate(
        zip(source_hidden, source_widths, target_hidden, target_widths)
    ):
        out_index, _ = _expanded_index(src_out, dst_out)
        in_index, in_ratio = _expanded_index(src_in, dst_in)
        weight_key = f"trunk.{layer_index * 2}.weight"
        bias_key = f"trunk.{layer_index * 2}.bias"
        source_weight = source.state_dict()[weight_key]
        source_bias = source.state_dict()[bias_key]
        new_state[weight_key] = (
            source_weight[out_index][:, in_index] / float(in_ratio)
        )
        new_state[bias_key] = source_bias[out_index].clone()

    head_in_index, head_in_ratio = _expanded_index(
        source_hidden[-1], target_hidden[-1]
    )
    for head_name in ("action_head", "buy_head", "value_head"):
        source_weight = source.state_dict()[f"{head_name}.weight"]
        source_bias = source.state_dict()[f"{head_name}.bias"]
        new_state[f"{head_name}.weight"] = (
            source_weight[:, head_in_index] / float(head_in_ratio)
        )
        new_state[f"{head_name}.bias"] = source_bias.clone()

    if noise_std > 0.0:
        generator = torch.Generator(device="cpu")
        generator.manual_seed(int(seed))
        for key, value in new_state.items():
            value.add_(torch.randn(value.shape, generator=generator) * float(noise_std))
    target.load_state_dict(new_state)
    return target


def random_participant_pairs(
    rng: np.random.Generator, count: int, participant_count: int
) -> np.ndarray:
    """返回 [count, 2] 的随机配对索引；参与者多于一个时绝不自己配自己。"""
    if participant_count < 1:
        raise ValueError("至少需要一个参与者")
    if count < 0:
        raise ValueError("环境数不能为负")
    if participant_count == 1:
        return np.zeros((count, 2), dtype=np.int64)
    first = rng.integers(0, participant_count, size=count, dtype=np.int64)
    offset = rng.integers(1, participant_count, size=count, dtype=np.int64)
    second = (first + offset) % participant_count
    return np.stack([first, second], axis=1)


def random_training_pairs(
    rng: np.random.Generator,
    count: int,
    participant_count: int,
    anchor_prob: float,
    *,
    rule_slot: int | None = None,
    rule_prob: float = 0.0,
) -> np.ndarray:
    """生成活跃模型配对；可选让一方对战自己的冻结起点。

    槽位 ``0..P-1`` 是活跃模型，``P..2P-1`` 是对应模型冻结的初始版本。
    提供 ``rule_slot`` 时，另有 ``rule_prob`` 比例的对局改为一任活跃模型
    对战一个不训练的规则席位。
    """
    if not 0.0 <= float(anchor_prob) <= 1.0:
        raise ValueError("anchor_prob 必须在 0..1 之间")
    if not 0.0 <= float(rule_prob) <= 1.0:
        raise ValueError("rule_prob 必须在 0..1 之间")
    pairs = random_participant_pairs(rng, count, participant_count)
    if participant_count < 1 or count == 0:
        return pairs
    if anchor_prob > 0.0:
        use_anchor = rng.random(count) < float(anchor_prob)
        for env_index in np.flatnonzero(use_anchor):
            pid = int(rng.integers(0, participant_count))
            anchor_slot = participant_count + pid
            pairs[int(env_index)] = (
                [pid, anchor_slot]
                if int(rng.integers(0, 2)) == 0
                else [anchor_slot, pid]
            )
    if rule_slot is not None and rule_prob > 0.0:
        if int(rule_slot) < 2 * participant_count:
            raise ValueError("rule_slot 必须位于活跃模型和冻结锚点槽位之后")
        use_rule = rng.random(count) < float(rule_prob)
        for env_index in np.flatnonzero(use_rule):
            pid = int(rng.integers(0, participant_count))
            pairs[int(env_index)] = (
                [pid, int(rule_slot)]
                if int(rng.integers(0, 2)) == 0
                else [int(rule_slot), pid]
            )
    return pairs


def compute_gae(
    rewards: np.ndarray,
    dones: np.ndarray,
    values: np.ndarray,
    last_values: np.ndarray,
    *,
    gamma: float,
    gae_lambda: float,
) -> tuple[np.ndarray, np.ndarray]:
    """按环境轨道的两个座位分别计算 GAE；终局后断开递推。"""
    if rewards.ndim != 3 or rewards.shape[2] != 2:
        raise ValueError(f"rewards 应为 [T,E,2]，收到 {rewards.shape}")
    if values.shape != rewards.shape or last_values.shape != rewards.shape[1:]:
        raise ValueError("values / last_values 维度不匹配")
    if dones.shape != rewards.shape[:2]:
        raise ValueError("dones 应为 [T,E]")
    advantages = np.zeros_like(rewards, dtype=np.float32)
    last_gae = np.zeros(rewards.shape[1:], dtype=np.float32)
    next_values = np.asarray(last_values, dtype=np.float32)
    for t in reversed(range(rewards.shape[0])):
        nonterminal = (1.0 - dones[t].astype(np.float32))[:, None]
        delta = (
            rewards[t]
            + float(gamma) * next_values * nonterminal
            - values[t]
        )
        last_gae = delta + float(gamma) * float(gae_lambda) * nonterminal * last_gae
        advantages[t] = last_gae
        next_values = values[t]
    returns = advantages + values
    return advantages, returns


@dataclass
class ValueWindows:
    def __init__(self, window: WindowStats, total: WindowStats):
        self.window = window
        self.total = total

    def add(self, other: WindowStats) -> None:
        self.window.add(other)
        self.total.add(other)


def record_behavior(
    stats: WindowStats,
    *,
    actions: np.ndarray,
    buys: np.ndarray,
    buy_masks: np.ndarray,
    observations: np.ndarray,
    participant_ids: np.ndarray,
    basic_item_indices: list[int],
    item_prices: list[float],
    basic_price_threshold: float,
    max_rounds: int,
    active_participant_count: int | None = None,
) -> None:
    """记录每个参与者的动作、购买，以及回合×生命×购买档位联合分布。"""
    env_count, seat_count = participant_ids.shape
    for env_index in range(env_count):
        for seat in range(seat_count):
            pid = int(participant_ids[env_index, seat])
            if active_participant_count is not None and pid >= int(
                active_participant_count
            ):
                continue
            action = int(actions[env_index, seat])
            buy = int(buys[env_index, seat])
            stats.action_counts[pid, action] += 1
            stats.buy_counts[pid, buy] += 1

            round_number = int(
                round(float(observations[env_index, seat, -1]) * float(max_rounds))
            )
            round_bucket = 0 if round_number <= 5 else (1 if round_number <= 9 else 2)
            hp_ratio = float(observations[env_index, seat, 0])
            hp_bucket = 0 if hp_ratio < 0.35 else (1 if hp_ratio < 0.70 else 2)
            if buy <= 0:
                buy_class = 0
            else:
                price = float(item_prices[buy - 1])
                buy_class = 1 if price < basic_price_threshold else 2
            stats.timing_counts[pid, round_bucket, hp_bucket, buy_class] += 1

            basic_affordable = any(
                float(buy_masks[env_index, seat, item_index + 1]) > 0.5
                for item_index in basic_item_indices
            )
            if basic_affordable:
                stats.basic_eligible[pid] += 1
                if buy == 0:
                    stats.save_when_basic_eligible[pid] += 1


def _masked_categorical(
    model: ActorCritic,
    logits: torch.Tensor,
    mask: torch.Tensor,
    temperature: float,
) -> Categorical:
    scale = max(float(temperature), 1e-3)
    masked = logits / scale
    masked = masked.masked_fill(mask <= 0.5, -1e9)
    return Categorical(logits=masked)


def weighted_cross_entropy(
    logits: torch.Tensor,
    mask: torch.Tensor,
    label: torch.Tensor,
    weight: torch.Tensor,
) -> torch.Tensor:
    masked = logits.masked_fill(mask <= 0.5, -1e9)
    losses = F.cross_entropy(masked, label, reduction="none")
    # 不按权重和重新归一化：legacy_weight 才会真实降低旧规则样本的损失贡献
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
    was_training = model.training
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
    if was_training:
        model.train()
    return {
        "action_accuracy": action_accuracy,
        "buy_accuracy": buy_accuracy,
        "action_nll": action_nll,
        "buy_nll": buy_nll,
    }


def optimize_participant(
    participant: Participant,
    batch: dict[str, np.ndarray],
    settings: PPOSettings,
    device: torch.device,
    human_tensors: dict[str, tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]] | None = None,
) -> dict[str, float]:
    """用该参与者在本轮全部对局中的样本进行一次独立 PPO 更新。"""
    sample_count = int(batch["action"].shape[0])
    if sample_count == 0:
        return {
            "samples": 0.0,
            "policy_loss": 0.0,
            "value_loss": 0.0,
            "entropy": 0.0,
            "approx_kl": 0.0,
            "human_action_loss": 0.0,
            "human_buy_loss": 0.0,
        }

    model = participant.model
    model.train()
    obs = torch.from_numpy(batch["obs"]).to(device)
    action_mask = torch.from_numpy(batch["action_mask"]).to(device)
    buy_mask = torch.from_numpy(batch["buy_mask"]).to(device)
    actions = torch.from_numpy(batch["action"]).to(device)
    buys = torch.from_numpy(batch["buy"]).to(device)
    old_logp = torch.from_numpy(batch["logp"]).to(device)
    advantages = torch.from_numpy(batch["advantage"]).to(device)
    returns = torch.from_numpy(batch["return"]).to(device)
    if sample_count > 1:
        advantages = (advantages - advantages.mean()) / (advantages.std(unbiased=False) + 1e-8)

    mb_size = min(int(settings.minibatch), sample_count)
    policy_losses: list[float] = []
    value_losses: list[float] = []
    entropies: list[float] = []
    kls: list[float] = []
    human_action_losses: list[float] = []
    human_buy_losses: list[float] = []

    for _ in range(int(settings.epochs)):
        permutation = torch.randperm(sample_count, device=device)
        for start in range(0, sample_count, mb_size):
            indices = permutation[start : start + mb_size]
            action_logits, buy_logits, new_values = model(obs[indices])
            dist_a = _masked_categorical(
                model, action_logits, action_mask[indices], participant.temperature
            )
            dist_b = _masked_categorical(
                model, buy_logits, buy_mask[indices], participant.temperature
            )
            new_logp = dist_a.log_prob(actions[indices]) + dist_b.log_prob(buys[indices])
            log_ratio = new_logp - old_logp[indices]
            ratio = log_ratio.exp()
            surr1 = ratio * advantages[indices]
            surr2 = ratio.clamp(1.0 - settings.clip, 1.0 + settings.clip) * advantages[indices]
            policy_loss = -torch.min(surr1, surr2).mean()
            value_loss = 0.5 * (new_values - returns[indices]).pow(2).mean()
            entropy = dist_a.entropy().mean() + dist_b.entropy().mean()
            loss_human_action = torch.zeros((), device=device)
            loss_human_buy = torch.zeros((), device=device)
            if (
                human_tensors is not None
                and participant.human_action_coef > 0.0
                and "action" in human_tensors
            ):
                h_obs, h_mask, h_label, h_weight = human_tensors["action"]
                h_logits, _, _ = model(h_obs)
                loss_human_action = weighted_cross_entropy(
                    h_logits, h_mask, h_label, h_weight
                )
            if (
                human_tensors is not None
                and participant.human_buy_coef > 0.0
                and "buy" in human_tensors
            ):
                h_obs, h_mask, h_label, h_weight = human_tensors["buy"]
                _, h_logits, _ = model(h_obs)
                loss_human_buy = weighted_cross_entropy(
                    h_logits, h_mask, h_label, h_weight
                )
            loss = (
                policy_loss
                + settings.value_coef * value_loss
                - settings.entropy * entropy
                + participant.human_action_coef * loss_human_action
                + participant.human_buy_coef * loss_human_buy
            )

            participant.optimizer.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), settings.max_grad_norm)
            participant.optimizer.step()
            participant.update_count += 1

            with torch.no_grad():
                approx_kl = ((ratio - 1.0) - log_ratio).mean().item()
            policy_losses.append(float(policy_loss.item()))
            value_losses.append(float(value_loss.item()))
            entropies.append(float(entropy.item()))
            kls.append(float(approx_kl))
            human_action_losses.append(float(loss_human_action.item()))
            human_buy_losses.append(float(loss_human_buy.item()))

    model.eval()
    return {
        "samples": float(sample_count),
        "policy_loss": float(np.mean(policy_losses)),
        "value_loss": float(np.mean(value_losses)),
        "entropy": float(np.mean(entropies)),
        "approx_kl": float(np.mean(kls)),
        "human_action_loss": float(np.mean(human_action_losses)),
        "human_buy_loss": float(np.mean(human_buy_losses)),
    }


def _parameter_vector(model: ActorCritic) -> torch.Tensor:
    return torch.cat([p.detach().reshape(-1).cpu() for p in model.parameters()]).clone()


def _frozen_model_copy(model: ActorCritic, device: torch.device) -> ActorCritic:
    clone = ActorCritic(**model.config())
    clone.load_state_dict(
        {key: value.detach().cpu() for key, value in model.state_dict().items()}
    )
    clone.to(device)
    clone.eval()
    clone.requires_grad_(False)
    return clone


def _read_config_checkpoint(
    config: dict[str, Any],
    base_dir: Path,
    meta: dict[str, Any],
    device: torch.device,
    seed: int,
    participant_index: int,
    expansion_noise: float,
) -> tuple[ActorCritic, str | None, str]:
    checkpoint = config.get("checkpoint")
    hidden_config = config.get("hidden_sizes")
    hidden_sizes = (
        tuple(int(x) for x in hidden_config)
        if hidden_config is not None
        else (128, 128)
    )
    requested_name = validate_participant_name(str(config.get("name", "")))

    if checkpoint:
        checkpoint_path = Path(str(checkpoint))
        if not checkpoint_path.is_absolute():
            checkpoint_path = (base_dir / checkpoint_path).resolve()
        source, payload = load_checkpoint(checkpoint_path, map_location="cpu")
        added_features: list[str] = []
        if payload.get("feature_names") != meta["feature_names"]:
            try:
                source, payload, added_features = adapt_checkpoint_to_features(
                    payload, list(meta["feature_names"])
                )
            except ValueError as exc:
                raise ValueError(
                    f"{requested_name} 的特征无法迁移到当前环境：{checkpoint_path}（{exc}）"
                ) from exc
        if payload.get("actions") != meta["actions"] or payload.get("items") != meta["items"]:
            raise ValueError(f"{requested_name} 的动作或装备顺序与当前环境不一致：{checkpoint_path}")
        if source.config()["obs_dim"] != meta["feature_size"]:
            raise ValueError(f"{requested_name} 的观测维度与当前环境不一致：{checkpoint_path}")
        if hidden_config is None or tuple(source.hidden_sizes) == hidden_sizes:
            model = ActorCritic(**source.config())
            model.load_state_dict(source.state_dict())
            feature_note = (
                f"features+{','.join(added_features)}:" if added_features else ""
            )
            init_mode = feature_note + "checkpoint"
        else:
            model = expand_policy(
                source,
                hidden_sizes,
                noise_std=float(expansion_noise),
                seed=int(seed) + 1009 * (participant_index + 1),
            )
            feature_note = (
                f"features+{','.join(added_features)}:" if added_features else ""
            )
            init_mode = (
                feature_note
                + f"net2wider:{list(source.hidden_sizes)}->{list(hidden_sizes)}"
                f":noise={float(expansion_noise):g}"
            )
        return model.to(device), str(checkpoint_path), init_mode

    model = ActorCritic(
        obs_dim=int(meta["feature_size"]),
        action_dim=int(meta["num_actions"]),
        buy_dim=int(meta["num_items"]) + 1,
        hidden_sizes=hidden_sizes,
    )
    return model.to(device), None, "random"


def build_participants(
    config: dict[str, Any],
    base_dir: Path,
    meta: dict[str, Any],
    device: torch.device,
    seed: int,
    expansion_noise: float,
    lr_scale: float,
    human_action_coef: float = 0.0,
    human_buy_coef: float = 0.0,
) -> list[Participant]:
    raw_participants = config.get("participants")
    if not isinstance(raw_participants, list) or len(raw_participants) < 1:
        raise ValueError("联赛至少需要一名参与者")
    participants: list[Participant] = []
    seen_names: set[str] = set()
    for index, raw in enumerate(raw_participants):
        if not isinstance(raw, dict):
            raise ValueError("participants 每项必须是对象")
        name = validate_participant_name(str(raw.get("name", "")))
        if name in seen_names:
            raise ValueError(f"参与者名称重复：{name}")
        seen_names.add(name)
        model, source_checkpoint, init_mode = _read_config_checkpoint(
            raw,
            base_dir,
            meta,
            device,
            seed,
            index,
            expansion_noise,
        )
        lr = float(raw.get("lr", 1e-4)) * float(lr_scale)
        temperature = float(raw.get("temperature", 1.0))
        if lr <= 0:
            raise ValueError(f"{name} 的 lr 必须大于 0")
        if temperature <= 0:
            raise ValueError(f"{name} 的 temperature 必须大于 0")
        participant_human_action = float(raw.get("human_action_coef", human_action_coef))
        participant_human_buy = float(raw.get("human_buy_coef", human_buy_coef))
        if participant_human_action < 0 or participant_human_buy < 0:
            raise ValueError(f"{name} 的真人辅助损失系数不能小于 0")
        optimizer = torch.optim.Adam(model.parameters(), lr=lr)
        participants.append(
            Participant(
                name=name,
                model=model,
                optimizer=optimizer,
                lr=lr,
                temperature=temperature,
                learn=bool(raw.get("learn", True)),
                human_action_coef=participant_human_action,
                human_buy_coef=participant_human_buy,
                source_checkpoint=source_checkpoint,
                init_mode=init_mode,
                initial_parameters=_parameter_vector(model),
            )
        )
    return participants


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _participant_batch(
    participant_id: int,
    pids: np.ndarray,
    obs: np.ndarray,
    action_mask: np.ndarray,
    buy_mask: np.ndarray,
    action: np.ndarray,
    buy: np.ndarray,
    logp: np.ndarray,
    advantage: np.ndarray,
    returns: np.ndarray,
) -> dict[str, np.ndarray]:
    selected = pids == int(participant_id)
    return {
        "obs": obs[selected],
        "action_mask": action_mask[selected],
        "buy_mask": buy_mask[selected],
        "action": action[selected],
        "buy": buy[selected],
        "logp": logp[selected],
        "advantage": advantage[selected],
        "return": returns[selected],
    }


def _behavior_summary(
    stats: WindowStats,
    participant_index: int,
    actions: list[str],
    items: list[str],
) -> dict[str, Any]:
    action_counts = stats.action_counts[participant_index]
    buy_counts = stats.buy_counts[participant_index]
    action_total = int(action_counts.sum())
    buy_total = int(buy_counts.sum())
    eligible = int(stats.basic_eligible[participant_index])
    saved = int(stats.save_when_basic_eligible[participant_index])
    timing = stats.timing_counts[participant_index]
    return {
        "samples": action_total,
        "actions": {
            name: round(float(action_counts[i]) / max(1, action_total), 5)
            for i, name in enumerate(actions)
        },
        "buy_choices": {
            "none": round(float(buy_counts[0]) / max(1, buy_total), 5),
            **{
                name: round(float(buy_counts[i + 1]) / max(1, buy_total), 5)
                for i, name in enumerate(items)
            },
        },
        "basic_affordable_decisions": eligible,
        "save_rate_when_basic_affordable": round(saved / max(1, eligible), 5),
        "timing_counts": {
            "round_buckets": ["1-5", "6-9", "10+"],
            "hp_buckets": ["<35%", "35-69%", ">=70%"],
            "buy_classes": ["none", "basic_lt_800", "premium_gte_800"],
            "counts": timing.tolist(),
        },
    }


def save_participant_checkpoint(
    path: Path,
    participant: Participant,
    *,
    update: int,
    feature_names: list[str],
    actions: list[str],
    items: list[str],
    metadata: dict[str, Any],
) -> None:
    save_checkpoint(
        path,
        participant.model,
        feature_names=feature_names,
        actions=actions,
        items=items,
        update=int(update),
        metadata={
            "participant": participant.name,
            "init_mode": participant.init_mode,
            "source_checkpoint": participant.source_checkpoint,
            "parameter_count": participant.parameter_count(),
            "optimizer_steps": participant.update_count,
            **metadata,
        },
    )


def main() -> None:
    args = parse_args()
    if args.updates <= 0 or args.envs <= 0 or args.horizon <= 0:
        raise SystemExit("--updates / --envs / --horizon 必须大于 0")
    if args.epochs <= 0 or args.minibatch <= 0:
        raise SystemExit("--epochs / --minibatch 必须大于 0")
    if not 0.0 <= args.combo_explore <= 1.0:
        raise SystemExit("--combo-explore 必须在 0..1 之间")
    if args.expansion_noise < 0:
        raise SystemExit("--expansion-noise 不能小于 0")
    if not 0.0 <= args.anchor_prob <= 1.0:
        raise SystemExit("--anchor-prob 必须在 0..1 之间")
    if not 0.0 <= args.rule_opponent_prob <= 1.0:
        raise SystemExit("--rule-opponent-prob 必须在 0..1 之间")
    if args.lr_scale <= 0:
        raise SystemExit("--lr-scale 必须大于 0")
    if args.resume_update < -1:
        raise SystemExit("--resume-update 不能小于 -1")
    if args.human_action_coef < 0 or args.human_buy_coef < 0:
        raise SystemExit("--human-action-coef / --human-buy-coef 不能小于 0")
    if args.human_legacy_weight < 0:
        raise SystemExit("--human-legacy-weight 不能小于 0")

    device = resolve_device(args.device)
    if device.type == "cpu":
        torch.set_num_threads(max(1, min(4, os.cpu_count() or 1)))
    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(args.seed)

    config = load_league_config(args.config)
    config_dir = Path(args.config).resolve().parent if args.config else REPO_DIR
    resume_dir = Path(args.resume).resolve() if args.resume else None
    out_dir = Path(
        args.out
        or (str(resume_dir) if resume_dir is not None else str(REPO_DIR / "sim/runs/coevolution-v1"))
    ).resolve()
    if args.resume:
        # 续训使用输出目录中的初始配置，避免命令行重述后出现参与者漂移。
        saved_config_path = resume_dir / "league_config.json"
        if saved_config_path.exists():
            config = json.loads(saved_config_path.read_text(encoding="utf-8"))
            config_dir = resume_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    metrics_path = out_dir / "metrics.jsonl"
    if metrics_path.exists() and not args.resume:
        raise SystemExit(f"输出目录已有 metrics.jsonl；请换新目录或显式使用 --resume：{out_dir}")

    settings = PPOSettings(
        epochs=args.epochs,
        minibatch=args.minibatch,
        gamma=args.gamma,
        gae_lambda=args.gae_lambda,
        clip=args.clip,
        entropy=args.entropy,
        value_coef=args.value_coef,
        max_grad_norm=args.max_grad_norm,
    )
    rng = np.random.default_rng(args.seed)

    with WorkerBridge(node=args.node) as bridge:
        meta = bridge.meta()
        feature_names = list(meta["feature_names"])
        action_names = list(meta["actions"])
        item_names = list(meta["items"])
        num_actions = int(meta["num_actions"])
        num_items = int(meta["num_items"])
        buy_dim = num_items + 1
        max_rounds = int(meta["max_rounds"])
        item_prices = [float(item["price"]) for item in meta["equipment"]]
        basic_item_indices = [i for i, price in enumerate(item_prices) if price < 800.0]
        rule_hero_index = list(meta["heroes"]).index(BERSERKER_HERO_NAME)
        rule_skill_index = list(meta["skills"]).index(HEALING_SKILL_NAME)

        participants = build_participants(
            config,
            config_dir,
            meta,
            device,
            args.seed,
            args.expansion_noise,
            args.lr_scale,
            human_action_coef=args.human_action_coef,
            human_buy_coef=args.human_buy_coef,
        )
        participant_count = len(participants)
        rule_slot = (
            2 * participant_count
            if args.rule_opponent_prob > 0.0
            else None
        )
        human_dataset = (
            load_human_dataset(
                args.human_data,
                legacy_weight=args.human_legacy_weight,
            )
            if args.human_data
            else None
        )
        human_tensors: dict[str, tuple[torch.Tensor, ...]] | None = None
        if human_dataset is not None:
            if human_dataset.n_action and human_dataset.action_obs.shape[1] != int(meta["feature_size"]):
                raise SystemExit("--human-data 的动作特征维度与当前环境不一致")
            if human_dataset.n_buy and human_dataset.buy_obs.shape[1] != int(meta["feature_size"]):
                raise SystemExit("--human-data 的购买特征维度与当前环境不一致")
            human_tensors = {}
            if human_dataset.n_action:
                human_tensors["action"] = (
                    torch.from_numpy(human_dataset.action_obs).to(device),
                    torch.from_numpy(human_dataset.action_mask).to(device),
                    torch.from_numpy(human_dataset.action_label).to(device),
                    torch.from_numpy(human_dataset.action_weight).to(device),
                )
            if human_dataset.n_buy:
                human_tensors["buy"] = (
                    torch.from_numpy(human_dataset.buy_obs).to(device),
                    torch.from_numpy(human_dataset.buy_mask).to(device),
                    torch.from_numpy(human_dataset.buy_label).to(device),
                    torch.from_numpy(human_dataset.buy_weight).to(device),
                )
            if not human_tensors:
                human_tensors = None
        uses_human = any(
            p.human_action_coef > 0 or p.human_buy_coef > 0 for p in participants
        )
        if uses_human and human_tensors is None:
            raise SystemExit("已配置真人辅助损失，但 --human-data 没有可用样本")
        start_update = 0
        if args.resume:
            for participant in participants:
                if args.resume_update >= 0:
                    selected = (
                        resume_dir
                        / "policies"
                        / participant.name
                        / f"ckpt_{args.resume_update:04d}.pt"
                    )
                else:
                    selected = resume_dir / "policies" / participant.name / "latest.pt"
                if not selected.exists():
                    raise SystemExit(f"续训缺少 checkpoint：{selected}")
                loaded, payload = load_checkpoint(selected, map_location="cpu")
                if loaded.config() != participant.model.config():
                    raise SystemExit(f"续训网络结构与配置不一致：{selected}")
                participant.model.load_state_dict(loaded.state_dict())
                participant.model.to(device)
                participant.update_count = int(
                    (payload.get("metadata") or {}).get("optimizer_steps", 0)
                )
                start_update = max(start_update, int(payload.get("update", 0)))
                participant.initial_parameters = _parameter_vector(participant.model)
        human_before = (
            {
                p.name: human_metrics(p.model, human_dataset, device)
                for p in participants
            }
            if human_dataset is not None
            else {}
        )
        # 活跃模型对战自己的“本轮训练起点”：全新训练是原始起点，续训则选中的检查点。
        anchor_models = [_frozen_model_copy(p.model, device) for p in participants]
        slot_models: list[ActorCritic] = [p.model for p in participants] + anchor_models
        slot_temperatures = [p.temperature for p in participants] + [
            p.temperature for p in participants
        ]

        combo_sampler = load_combo_sampler(
            args.combos if args.combos else None, meta["heroes"], meta["skills"]
        )
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "league_config.json").write_text(
            json.dumps(config, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        (out_dir / "run_config.json").write_text(
            json.dumps(
                {
                    "args": vars(args),
                    "resolved_device": str(device),
                    "meta": meta,
                    "human_data": human_dataset.stats if human_dataset is not None else None,
                    "human_before": human_before,
                    "rule_opponent": {
                        "id": "berserker-rule",
                        "enabled": rule_slot is not None,
                        "slot": rule_slot,
                        "probability": args.rule_opponent_prob,
                        "hero_index": rule_hero_index,
                        "skill_index": rule_skill_index,
                    },
                    "participants": [
                        {
                            "name": p.name,
                            "architecture": p.model.config(),
                            "parameters": p.parameter_count(),
                            "lr": p.lr,
                            "temperature": p.temperature,
                            "learn": p.learn,
                            "human_action_coef": p.human_action_coef,
                            "human_buy_coef": p.human_buy_coef,
                            "init_mode": p.init_mode,
                            "source_checkpoint": p.source_checkpoint,
                            "source_sha256": (
                                _file_sha256(Path(p.source_checkpoint))
                                if p.source_checkpoint and Path(p.source_checkpoint).exists()
                                else None
                            ),
                        }
                        for p in participants
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

        total_stats = WindowStats.empty(participant_count, num_actions, buy_dim)
        pairing_counts = np.zeros((participant_count, participant_count), dtype=np.int64)
        anchor_pair_counts = np.zeros((participant_count,), dtype=np.int64)
        rule_pair_counts = np.zeros((participant_count,), dtype=np.int64)
        completed_games = np.zeros((participant_count, 3), dtype=np.int64)
        rule_completed_games = np.zeros((participant_count, 3), dtype=np.int64)
        # 每名参与者完成的一局计一次：0 负、1 平、2 胜。
        for participant in participants:
            policy_dir = out_dir / "policies" / participant.name
            policy_dir.mkdir(parents=True, exist_ok=True)
            initial_checkpoint = policy_dir / f"ckpt_{start_update:04d}.pt"
            if not initial_checkpoint.exists():
                save_participant_checkpoint(
                    initial_checkpoint,
                    participant,
                    update=start_update,
                    feature_names=feature_names,
                    actions=action_names,
                    items=item_names,
                    metadata={"league_update": start_update},
                )

        print(
            f"共演化开始：参与者={participant_count} "
            f"新模型={max(participants, key=lambda p: p.parameter_count()).name}"
            f" ({max(p.parameter_count() for p in participants):,} 参数) "
            f"环境={args.envs} horizon={args.horizon} device={device} "
            f"rule_opponent_prob={args.rule_opponent_prob:g}",
            flush=True,
        )

        next_seed = int(args.seed) + 200000

        def reset_payload(count: int, pairs: np.ndarray) -> dict[str, Any]:
            nonlocal next_seed
            seeds: list[int] = []
            for _ in range(count):
                next_seed += 1
                seeds.append(next_seed)
            payload: dict[str, Any] = {"seeds": seeds}
            if combo_sampler is not None or rule_slot is not None:
                heroes: list[list[int]] = []
                skills: list[list[int]] = []
                for index in range(count):
                    if combo_sampler is not None:
                        hero_pair, skill_pair = combo_sampler.sample_pair(
                            rng, args.combo_explore
                        )
                    else:
                        hero_pair = [
                            int(rng.integers(0, len(meta["heroes"]))),
                            int(rng.integers(0, len(meta["heroes"]))),
                        ]
                        skill_pair = [
                            int(rng.integers(0, len(meta["skills"]))),
                            int(rng.integers(0, len(meta["skills"]))),
                        ]
                    hero_pair = [int(value) for value in hero_pair]
                    skill_pair = [int(value) for value in skill_pair]
                    if rule_slot is not None:
                        for seat in range(2):
                            if int(pairs[index, seat]) == rule_slot:
                                hero_pair[seat] = rule_hero_index
                                skill_pair[seat] = rule_skill_index
                    heroes.append(hero_pair)
                    skills.append(skill_pair)
                payload["heroes"] = heroes
                payload["skills"] = skills
            return payload

        n = int(args.envs)
        steps_per_update = max(1, math.ceil(args.horizon / (2 * n)))
        pids_pair = random_training_pairs(
            rng,
            n,
            participant_count,
            args.anchor_prob,
            rule_slot=rule_slot,
            rule_prob=args.rule_opponent_prob,
        )
        initial_payload = reset_payload(n, pids_pair)
        obs_pair, action_pair, buy_pair = unpack_results(
            bridge.vec_reset(**initial_payload)["results"]
        )
        rule_states: list[BerserkerRuleState | None] = [None] * n

        def note_pairing(pair: np.ndarray) -> None:
            first, second = int(pair[0]), int(pair[1])
            if first < participant_count and second < participant_count:
                pairing_counts[first, second] += 1
            elif rule_slot is not None and rule_slot in (first, second):
                active_slot = second if first == rule_slot else first
                rule_pair_counts[active_slot] += 1
            else:
                active_slot = first if first < participant_count else second
                anchor_pair_counts[active_slot] += 1

        for pair in pids_pair:
            note_pairing(pair)
        if rule_slot is not None:
            for env_index in range(n):
                if rule_slot in (int(pids_pair[env_index, 0]), int(pids_pair[env_index, 1])):
                    rule_states[env_index] = BerserkerRuleState()

        metrics_file = metrics_path.open("a", encoding="utf-8")
        started_at = time.time()
        previous_elapsed = 0.0
        final_update = start_update
        for local_update in range(1, args.updates + 1):
            update = start_update + local_update
            window_stats = WindowStats.empty(participant_count, num_actions, buy_dim)

            observations = np.empty(
                (steps_per_update, n, 2, int(meta["feature_size"])), dtype=np.float32
            )
            action_masks = np.empty(
                (steps_per_update, n, 2, num_actions), dtype=np.float32
            )
            buy_masks = np.empty(
                (steps_per_update, n, 2, buy_dim), dtype=np.float32
            )
            actions_buf = np.zeros((steps_per_update, n, 2), dtype=np.int64)
            buys_buf = np.zeros((steps_per_update, n, 2), dtype=np.int64)
            logp_buf = np.zeros((steps_per_update, n, 2), dtype=np.float32)
            values_buf = np.zeros((steps_per_update, n, 2), dtype=np.float32)
            pids_buf = np.zeros((steps_per_update, n, 2), dtype=np.int64)
            rewards_buf = np.zeros((steps_per_update, n, 2), dtype=np.float32)
            dones_buf = np.zeros((steps_per_update, n), dtype=bool)

            for participant in participants:
                participant.model.eval()
            for anchor_model in anchor_models:
                anchor_model.eval()

            with torch.no_grad():
                for step_index in range(steps_per_update):
                    observations[step_index] = obs_pair
                    action_masks[step_index] = action_pair
                    buy_masks[step_index] = buy_pair
                    pids_buf[step_index] = pids_pair

                    actions_step = np.zeros((n, 2), dtype=np.int64)
                    buys_step = np.zeros((n, 2), dtype=np.int64)
                    logp_step = np.zeros((n, 2), dtype=np.float32)
                    values_step = np.zeros((n, 2), dtype=np.float32)
                    rule_buy_lists: dict[int, list[int]] = {}

                    for slot_id, slot_model in enumerate(slot_models):
                        env_rows, seats = np.where(pids_pair == slot_id)
                        if env_rows.size == 0:
                            continue
                        obs_group = torch.from_numpy(
                            obs_pair[env_rows, seats]
                        ).to(device)
                        am_group = torch.from_numpy(
                            action_pair[env_rows, seats]
                        ).to(device)
                        bm_group = torch.from_numpy(
                            buy_pair[env_rows, seats]
                        ).to(device)
                        a_out, b_out, lp_out, v_out = sample_policy(
                            slot_model,
                            obs_group,
                            am_group,
                            bm_group,
                            temperature=slot_temperatures[slot_id],
                        )
                        actions_step[env_rows, seats] = a_out
                        buys_step[env_rows, seats] = b_out
                        logp_step[env_rows, seats] = lp_out
                        values_step[env_rows, seats] = v_out

                    if rule_slot is not None:
                        env_rows, seats = np.where(pids_pair == rule_slot)
                        if env_rows.size:
                            states: list[BerserkerRuleState] = []
                            for env_index in env_rows:
                                state = rule_states[int(env_index)]
                                if state is None:
                                    raise RuntimeError("规则席位缺少独立状态")
                                states.append(state)
                            rule_actions, rule_buys = scripted_berserker_actions(
                                obs_pair[env_rows, seats],
                                action_pair[env_rows, seats],
                                buy_pair[env_rows, seats],
                                states,
                                rng,
                                max_rounds=max_rounds,
                            )
                            actions_step[env_rows, seats] = rule_actions
                            for env_index, seat, buys in zip(
                                env_rows, seats, rule_buys
                            ):
                                rule_buy_lists[int(env_index)] = buys
                                buys_step[int(env_index), int(seat)] = (
                                    buys[0] + 1 if buys else 0
                                )

                    actions_buf[step_index] = actions_step
                    buys_buf[step_index] = buys_step
                    logp_buf[step_index] = logp_step
                    values_buf[step_index] = values_step

                    record_behavior(
                        window_stats,
                        actions=actions_step,
                        buys=buys_step,
                        buy_masks=buy_pair,
                        observations=obs_pair,
                        participant_ids=pids_pair,
                        basic_item_indices=basic_item_indices,
                        item_prices=item_prices,
                        basic_price_threshold=800.0,
                        max_rounds=max_rounds,
                        active_participant_count=participant_count,
                    )

                    action_batch: list[list[Any]] = []
                    for env_index in range(n):
                        actions_row: list[Any] = []
                        for seat in range(2):
                            if (
                                rule_slot is not None
                                and int(pids_pair[env_index, seat]) == rule_slot
                            ):
                                actions_row.append(
                                    compact_rule_action(
                                        int(actions_step[env_index, seat]),
                                        rule_buy_lists[env_index],
                                        action_names,
                                    )
                                )
                            else:
                                actions_row.append(
                                    compact_action(
                                        int(actions_step[env_index, seat]),
                                        int(buys_step[env_index, seat]),
                                        action_names,
                                    )
                                )
                        action_batch.append(actions_row)
                    stepped = bridge.vec_step(
                        action_batch,
                        events=rule_slot is not None,
                    )
                    results = stepped["results"]
                    rewards_buf[step_index] = np.asarray(
                        [result["rewards"] for result in results], dtype=np.float32
                    )
                    dones_step = np.asarray(
                        [bool(result["done"]) for result in results], dtype=bool
                    )
                    dones_buf[step_index] = dones_step
                    if rule_slot is not None:
                        for env_index, result in enumerate(results):
                            for seat in range(2):
                                if int(pids_pair[env_index, seat]) != rule_slot:
                                    continue
                                state = rule_states[env_index]
                                if state is None:
                                    state = BerserkerRuleState()
                                    rule_states[env_index] = state
                                update_berserker_rule_state(
                                    state,
                                    result.get("events") or [],
                                    seat,
                                )

                    for env_index in np.flatnonzero(dones_step):
                        result = results[int(env_index)]
                        winner = result.get("winner")
                        for seat in range(2):
                            pid = int(pids_pair[env_index, seat])
                            if pid >= participant_count:
                                continue
                            if winner is None:
                                outcome_index = 1
                            elif int(winner) == seat:
                                outcome_index = 2
                            else:
                                outcome_index = 0
                            completed_games[pid, outcome_index] += 1
                            other_pid = int(pids_pair[env_index, 1 - seat])
                            if rule_slot is not None and other_pid == rule_slot:
                                rule_completed_games[pid, outcome_index] += 1

                    obs_pair, action_pair, buy_pair = unpack_results(results)
                    done_indices = np.flatnonzero(dones_step)
                    if done_indices.size:
                        new_pairs = random_training_pairs(
                            rng,
                            int(done_indices.size),
                            participant_count,
                            args.anchor_prob,
                            rule_slot=rule_slot,
                            rule_prob=args.rule_opponent_prob,
                        )
                        reset_info = reset_payload(
                            int(done_indices.size), new_pairs
                        )
                        reset_results = bridge.vec_reset(
                            indices=[int(i) for i in done_indices], **reset_info
                        )["results"]
                        reset_obs, reset_am, reset_bm = unpack_results(reset_results)
                        for k, env_index in enumerate(done_indices):
                            env_index = int(env_index)
                            obs_pair[env_index] = reset_obs[k]
                            action_pair[env_index] = reset_am[k]
                            buy_pair[env_index] = reset_bm[k]
                        pids_pair[done_indices] = new_pairs
                        if rule_slot is not None:
                            for k, env_index in enumerate(done_indices):
                                env_index = int(env_index)
                                pair = new_pairs[k]
                                rule_states[env_index] = (
                                    BerserkerRuleState()
                                    if rule_slot in (int(pair[0]), int(pair[1]))
                                    else None
                                )
                        for pair in new_pairs:
                            note_pairing(pair)

                last_values = np.zeros((n, 2), dtype=np.float32)
                for slot_id, slot_model in enumerate(slot_models):
                    env_rows, seats = np.where(pids_pair == slot_id)
                    if env_rows.size == 0:
                        continue
                    last_obs = torch.from_numpy(obs_pair[env_rows, seats]).to(device)
                    _, _, last_value_t = slot_model(last_obs)
                    last_values[env_rows, seats] = (
                        last_value_t.detach().cpu().numpy().astype(np.float32)
                    )

            advantages_all, returns_all = compute_gae(
                rewards_buf,
                dones_buf,
                values_buf,
                last_values,
                gamma=args.gamma,
                gae_lambda=args.gae_lambda,
            )

            participant_metrics: dict[str, Any] = {}
            for pid, participant in enumerate(participants):
                batch = _participant_batch(
                    pid,
                    pids_buf,
                    observations,
                    action_masks,
                    buy_masks,
                    actions_buf,
                    buys_buf,
                    logp_buf,
                    advantages_all,
                    returns_all,
                )
                if participant.learn:
                    train_metrics = optimize_participant(
                        participant,
                        batch,
                        settings,
                        device,
                        human_tensors=human_tensors,
                    )
                else:
                    train_metrics = {"samples": float(batch["action"].shape[0])}
                summary = _behavior_summary(
                    window_stats, pid, action_names, item_names
                )
                human_alignment = None
                if (
                    human_dataset is not None
                    and (
                        participant.human_action_coef > 0
                        or participant.human_buy_coef > 0
                    )
                ):
                    human_alignment = human_metrics(
                        participant.model, human_dataset, device
                    )
                participant_metrics[participant.name] = {
                    **train_metrics,
                    "architecture": list(participant.model.hidden_sizes),
                    "parameters": participant.parameter_count(),
                    "optimizer_steps": participant.update_count,
                    "parameter_delta_l2": round(participant.parameter_delta_l2(), 6),
                    "human_action_coef": participant.human_action_coef,
                    "human_buy_coef": participant.human_buy_coef,
                    "human_alignment": human_alignment,
                    **summary,
                }

            total_stats.add(window_stats)
            elapsed = time.time() - started_at
            update_elapsed = elapsed - previous_elapsed
            previous_elapsed = elapsed
            metrics = {
                "update": update,
                "league_update": local_update,
                "device": str(device),
                "envs": n,
                "steps_per_update": steps_per_update,
                "total_decisions": int(actions_buf.size),
                "participants": participant_metrics,
                "completed_games_by_participant": {
                    participant.name: {
                        "losses": int(completed_games[pid, 0]),
                        "draws": int(completed_games[pid, 1]),
                        "wins": int(completed_games[pid, 2]),
                        "win_rate": round(
                            float(completed_games[pid, 2])
                            / max(1, int(completed_games[pid].sum())),
                            5,
                        ),
                    }
                    for pid, participant in enumerate(participants)
                },
                "completed_games_vs_rule": {
                    participant.name: {
                        "losses": int(rule_completed_games[pid, 0]),
                        "draws": int(rule_completed_games[pid, 1]),
                        "wins": int(rule_completed_games[pid, 2]),
                        "win_rate": round(
                            float(rule_completed_games[pid, 2])
                            / max(1, int(rule_completed_games[pid].sum())),
                            5,
                        ),
                    }
                    for pid, participant in enumerate(participants)
                },
                "elapsed_sec": round(elapsed, 2),
                "update_elapsed_sec": round(update_elapsed, 2),
            }
            metrics_file.write(json.dumps(metrics, ensure_ascii=False) + "\n")
            metrics_file.flush()
            final_update = update

            tactician = next(
                (p for p in participants if p.name == "tactician"), participants[0]
            )
            tactician_stats = participant_metrics[tactician.name]
            human_alignment = tactician_stats.get("human_alignment") or {}
            human_note = ""
            if human_alignment.get("action_accuracy") is not None:
                human_note += f" hA={human_alignment['action_accuracy']:.3f}"
            if human_alignment.get("buy_accuracy") is not None:
                human_note += f" hB={human_alignment['buy_accuracy']:.3f}"
            tactician_pid = participants.index(tactician)
            rule_total = int(rule_completed_games[tactician_pid].sum())
            rule_note = (
                f" rule={rule_completed_games[tactician_pid, 2] / rule_total:.3f}"
                if rule_total
                else ""
            )
            print(
                f"[{update:03d}] big={tactician.name} "
                f"update_steps={tactician_stats.get('optimizer_steps', 0)} "
                f"ent={tactician_stats.get('entropy', 0.0):.3f} "
                f"kl={tactician_stats.get('approx_kl', 0.0):.4f} "
                f"delta={tactician_stats['parameter_delta_l2']:.4f} "
                f"buy={1.0 - tactician_stats['buy_choices']['none']:.3f} "
                f"save={tactician_stats['save_rate_when_basic_affordable']:.3f} "
                f"{human_note}{rule_note} "
                f"round={metrics['update_elapsed_sec']:.1f}s",
                flush=True,
            )

            if args.save_every > 0 and update % args.save_every == 0:
                for participant in participants:
                    policy_dir = out_dir / "policies" / participant.name
                    save_participant_checkpoint(
                        policy_dir / f"ckpt_{update:04d}.pt",
                        participant,
                        update=update,
                        feature_names=feature_names,
                        actions=action_names,
                        items=item_names,
                        metadata={"league_update": local_update},
                    )
                    save_participant_checkpoint(
                        policy_dir / "latest.pt",
                        participant,
                        update=update,
                        feature_names=feature_names,
                        actions=action_names,
                        items=item_names,
                        metadata={"league_update": local_update},
                    )

        for participant in participants:
            policy_dir = out_dir / "policies" / participant.name
            save_participant_checkpoint(
                policy_dir / f"ckpt_{final_update:04d}.pt",
                participant,
                update=final_update,
                feature_names=feature_names,
                actions=action_names,
                items=item_names,
                metadata={"league_update": args.updates},
            )
            save_participant_checkpoint(
                policy_dir / "latest.pt",
                participant,
                update=final_update,
                feature_names=feature_names,
                actions=action_names,
                items=item_names,
                metadata={"league_update": args.updates},
            )

        summary = {
            "update": final_update,
            "participants": {
                participant.name: {
                    "architecture": participant.model.config(),
                    "parameters": participant.parameter_count(),
                    "optimizer_steps": participant.update_count,
                    "init_mode": participant.init_mode,
                    "source_checkpoint": participant.source_checkpoint,
                    "parameter_delta_l2": round(participant.parameter_delta_l2(), 6),
                    "human_action_coef": participant.human_action_coef,
                    "human_buy_coef": participant.human_buy_coef,
                    "human_after": (
                        human_metrics(participant.model, human_dataset, device)
                        if human_dataset is not None
                        else None
                    ),
                    "completed_games": {
                        "losses": int(completed_games[pid, 0]),
                        "draws": int(completed_games[pid, 1]),
                        "wins": int(completed_games[pid, 2]),
                    },
                    "completed_games_vs_rule": {
                        "losses": int(rule_completed_games[pid, 0]),
                        "draws": int(rule_completed_games[pid, 1]),
                        "wins": int(rule_completed_games[pid, 2]),
                        "win_rate": round(
                            float(rule_completed_games[pid, 2])
                            / max(1, int(rule_completed_games[pid].sum())),
                            5,
                        ),
                    },
                    "total_behavior": _behavior_summary(
                        total_stats, pid, action_names, item_names
                    ),
                }
                for pid, participant in enumerate(participants)
            },
            "pairing_counts_ordered_by_seat": {
                f"{participants[a].name}_vs_{participants[b].name}": int(
                    pairing_counts[a, b]
                )
                for a in range(participant_count)
                for b in range(participant_count)
                if a != b and pairing_counts[a, b] > 0
            },
            "frozen_anchor_games": {
                participant.name: int(anchor_pair_counts[pid])
                for pid, participant in enumerate(participants)
            },
            "rule_opponent": {
                "id": "berserker-rule",
                "enabled": rule_slot is not None,
                "probability": args.rule_opponent_prob,
                "pair_games": {
                    participant.name: int(rule_pair_counts[pid])
                    for pid, participant in enumerate(participants)
                },
            },
        }
        (out_dir / "league_summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        metrics_file.close()
        print(f"共演化训练完成：{out_dir}", flush=True)


if __name__ == "__main__":
    main()
