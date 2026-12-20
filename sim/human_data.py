"""真人陪练决策样本加载与规则特征校正。

`data/human-decisions.jsonl` 由统一人机入口持续追加。每个 ``human-action`` 样本
提供一个动作克隆标签，每个 ``human-buy`` 样本提供一个购买克隆标签。

历史记录产生于多个规则版本，包括治疗 240、旧穿隙/旧狂怒，以及“穿隙不加攻击”
的上一版。这里不丢弃它们，而是利用记录里的原始 ``state`` 重新计算受规则变化
影响的 39 维前缀特征；它们仍按低权重参与训练，避免旧规则特征与当前环境错位。
旧记录经 ``upgrade_observation`` 补齐技能可用标记并零填历史/槽位特征，升级到当前 96 维布局。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from sim.observation_schema import FEATURE_SIZE, upgrade_observation


CURRENT_HEAL_SKILL = {
    "沐浴神光": 220.0,
}
CURRENT_BASE_CRIT_CHANCE = 0.3
CURRENT_FRENZY_CHANCE_STEP = 0.02
CURRENT_FRENZY_MULT_STEP = 0.04
CURRENT_GRAZE_BASE = 20
CURRENT_GRAZE_STEP = 3
CURRENT_GRAZE_ATTACK_STEP = 3
CURRENT_GRAZE_MAX = 6


def _infer_rule_version(record: dict[str, Any]) -> str:
    rules = record.get("rules") or {}
    skills = rules.get("skills") or []
    traits = rules.get("traits") or {}
    heal = next((skill.get("heal") for skill in skills if skill.get("name") == "沐浴神光"), None)
    graze = traits.get("graze") or {}
    frenzy = traits.get("frenzy") or {}
    is_current = (
        heal == 220
        and graze.get("basePenetrationPct") == CURRENT_GRAZE_BASE
        and graze.get("penetrationStepPct") == CURRENT_GRAZE_STEP
        and graze.get("attackStep") == CURRENT_GRAZE_ATTACK_STEP
        and graze.get("maxStacks") == CURRENT_GRAZE_MAX
        and graze.get("triggersOnAnyBlock") is True
        and math.isclose(float(frenzy.get("chanceStep", -1)), CURRENT_FRENZY_CHANCE_STEP)
        and math.isclose(float(frenzy.get("multStep", -1)), CURRENT_FRENZY_MULT_STEP)
    )
    return "current" if is_current else "legacy-pre-graze-attack-stack"


def normalize_features(
    features: Iterable[float],
    state: dict[str, Any] | None,
    *,
    feature_size: int = FEATURE_SIZE,
    recorded_graze_attack_step: float = CURRENT_GRAZE_ATTACK_STEP,
) -> np.ndarray:
    """把记录的特征校正到当前 96 维编码；缺少 state 时保留原特征值。

    ``recorded_graze_attack_step`` 是样本产生时穿隙每层提供的攻击力。旧样本为 0、1 或 2；
    当前规则为 3，用于补齐旧观测中尚未计入的攻击力特征。
    """
    arr = upgrade_observation(features)
    if arr.shape != (feature_size,):
        raise ValueError(f"真人样本特征应为 {feature_size} 维")
    if not isinstance(state, dict):
        return arr

    for offset, side in ((0, "self"), (19, "opp")):
        fighter = state.get(side)
        if not isinstance(fighter, dict):
            continue
        skill = fighter.get("skill")
        if skill in CURRENT_HEAL_SKILL:
            arr[offset + 7] = CURRENT_HEAL_SKILL[skill] / 250.0

        trait = fighter.get("trait")
        if trait == "frenzy":
            initial = max(1.0, float(fighter.get("initialHealth", 0.0)))
            lost = max(0.0, float(fighter.get("healthLost", 0.0)))
            layers = min(20, int(math.floor((lost / initial) * 10.0 + 1e-9)))
            arr[offset + 11] = layers / 20.0
            arr[offset + 9] = CURRENT_BASE_CRIT_CHANCE + CURRENT_FRENZY_CHANCE_STEP * layers
            arr[offset + 10] = (
                1.5 + CURRENT_FRENZY_MULT_STEP * layers
            ) / 2.0
        elif trait == "graze":
            attack_gap = CURRENT_GRAZE_ATTACK_STEP - float(recorded_graze_attack_step)
            attack = fighter.get("attackPower")
            if attack_gap != 0.0 and isinstance(attack, (int, float)):
                stacks = min(
                    CURRENT_GRAZE_MAX,
                    max(0, int(fighter.get("traitStacks") or 0)),
                )
                arr[offset + 1] = (float(attack) + attack_gap * stacks) / 300.0
    return arr


@dataclass
class HumanDataset:
    action_obs: np.ndarray
    action_mask: np.ndarray
    action_label: np.ndarray
    action_weight: np.ndarray
    buy_obs: np.ndarray
    buy_mask: np.ndarray
    buy_label: np.ndarray
    buy_weight: np.ndarray
    stats: dict[str, Any] = field(default_factory=dict)

    @property
    def n_action(self) -> int:
        return int(self.action_label.size)

    @property
    def n_buy(self) -> int:
        return int(self.buy_label.size)


def _empty_dataset(stats: dict[str, Any]) -> HumanDataset:
    return HumanDataset(
        action_obs=np.zeros((0, FEATURE_SIZE), dtype=np.float32),
        action_mask=np.zeros((0, 5), dtype=np.float32),
        action_label=np.zeros((0,), dtype=np.int64),
        action_weight=np.zeros((0,), dtype=np.float32),
        buy_obs=np.zeros((0, FEATURE_SIZE), dtype=np.float32),
        buy_mask=np.zeros((0, 10), dtype=np.float32),
        buy_label=np.zeros((0,), dtype=np.int64),
        buy_weight=np.zeros((0,), dtype=np.float32),
        stats=stats,
    )


def _normalize_buy_mask(raw: list[int] | list[float]) -> np.ndarray | None:
    values = [float(value) for value in raw]
    if len(values) == 9:
        values = [1.0, *values]
    if len(values) != 10 or values[0] < 0.5:
        return None
    return np.asarray(values, dtype=np.float32)


def load_human_dataset(
    path: str | Path,
    *,
    legacy_weight: float = 0.35,
    current_weight: float = 1.0,
) -> HumanDataset:
    """读取 JSONL，并返回按动作/购买拆分的带权训练张量。"""
    path = Path(path)
    base_stats: dict[str, Any] = {
        "path": str(path),
        "games": 0,
        "action_samples": 0,
        "buy_samples": 0,
        "skipped_action": 0,
        "skipped_buy": 0,
        "rule_versions": {},
        "policy_ids": {},
        "legacy_weight": float(legacy_weight),
        "current_weight": float(current_weight),
    }
    if not path.exists():
        return _empty_dataset(base_stats)

    action_obs: list[np.ndarray] = []
    action_masks: list[np.ndarray] = []
    action_labels: list[int] = []
    action_weights: list[float] = []
    buy_obs: list[np.ndarray] = []
    buy_masks: list[np.ndarray] = []
    buy_labels: list[int] = []
    buy_weights: list[float] = []

    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        if record.get("schema") != "herobattle-human-v1":
            continue
        base_stats["games"] += 1
        rule_version = _infer_rule_version(record)
        graze_rules = ((record.get("rules") or {}).get("traits") or {}).get("graze") or {}
        recorded_graze_attack_step = float(graze_rules.get("attackStep") or 0.0)
        base_stats["rule_versions"][rule_version] = (
            base_stats["rule_versions"].get(rule_version, 0) + 1
        )
        policy_id = str((record.get("policy") or {}).get("id") or "unknown")
        base_stats["policy_ids"][policy_id] = base_stats["policy_ids"].get(policy_id, 0) + 1
        weight = current_weight if rule_version == "current" else legacy_weight
        weight = max(0.0, float(weight))

        for decision in record.get("decisions") or []:
            kind = decision.get("kind")
            if kind not in ("human-action", "human-buy"):
                continue
            try:
                obs = normalize_features(
                    decision.get("features") or [],
                    decision.get("state"),
                    recorded_graze_attack_step=recorded_graze_attack_step,
                )
            except (TypeError, ValueError):
                if kind == "human-action":
                    base_stats["skipped_action"] += 1
                else:
                    base_stats["skipped_buy"] += 1
                continue
            chosen = decision.get("chosen") or {}

            if kind == "human-action":
                mask = np.asarray(decision.get("actionMask") or [], dtype=np.float32)
                label = chosen.get("actionIndex")
                if (
                    mask.shape != (5,)
                    or not isinstance(label, int)
                    or not 0 <= label < 5
                    or mask[label] <= 0.5
                    or weight <= 0.0
                ):
                    base_stats["skipped_action"] += 1
                    continue
                action_obs.append(obs)
                action_masks.append(mask)
                action_labels.append(label)
                action_weights.append(weight)
                continue

            mask = _normalize_buy_mask(decision.get("buyMask") or [])
            label = chosen.get("buyChoice")
            if label is None and isinstance(chosen.get("buyIndex"), int):
                label = int(chosen["buyIndex"]) + 1
            if (
                mask is None
                or not isinstance(label, int)
                or not 0 <= label < 10
                or mask[label] <= 0.5
                or weight <= 0.0
            ):
                base_stats["skipped_buy"] += 1
                continue
            buy_obs.append(obs)
            buy_masks.append(mask)
            buy_labels.append(label)
            buy_weights.append(weight)

    base_stats["action_samples"] = len(action_labels)
    base_stats["buy_samples"] = len(buy_labels)
    return HumanDataset(
        action_obs=np.asarray(action_obs, dtype=np.float32).reshape(-1, FEATURE_SIZE),
        action_mask=np.asarray(action_masks, dtype=np.float32).reshape(-1, 5),
        action_label=np.asarray(action_labels, dtype=np.int64),
        action_weight=np.asarray(action_weights, dtype=np.float32),
        buy_obs=np.asarray(buy_obs, dtype=np.float32).reshape(-1, FEATURE_SIZE),
        buy_mask=np.asarray(buy_masks, dtype=np.float32).reshape(-1, 10),
        buy_label=np.asarray(buy_labels, dtype=np.int64),
        buy_weight=np.asarray(buy_weights, dtype=np.float32),
        stats=base_stats,
    )
