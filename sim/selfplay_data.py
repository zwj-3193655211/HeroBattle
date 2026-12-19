"""读取后台模型互搏积累的 ``herobattle-selfplay-v1`` 训练素材。

每局一行 JSON，包含双方随机抽到的模型与英雄、逐回合观测、掩码、动作、购买、
行为概率、logits、价值和终局胜负。这里把一局拆成逐个模型决策样本，供行为克隆、
离线强化学习或偏好分析使用。它是行为策略采样数据，不应直接冒充当前 PPO
learner 的同策略 on-policy rollout。
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from sim.observation_schema import FEATURE_SIZE, upgrade_observation


REPO_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SELFPLAY_FILE = REPO_DIR / "data" / "selfplay-decisions.jsonl.gz"
SELFPLAY_SCHEMA = "herobattle-selfplay-v1"


@dataclass
class SelfplayDataset:
    obs: np.ndarray
    action_mask: np.ndarray
    buy_mask: np.ndarray
    action_label: np.ndarray
    buy_label: np.ndarray
    outcome: np.ndarray
    action_behavior_probability: np.ndarray
    buy_behavior_probability: np.ndarray
    policy_ids: list[str] = field(default_factory=list)
    seats: np.ndarray = field(default_factory=lambda: np.zeros((0,), dtype=np.int8))
    rounds: np.ndarray = field(default_factory=lambda: np.zeros((0,), dtype=np.int16))
    stats: dict[str, Any] = field(default_factory=dict)

    @property
    def n_samples(self) -> int:
        return int(self.action_label.size)


def _empty_dataset(stats: dict[str, Any]) -> SelfplayDataset:
    return SelfplayDataset(
        obs=np.zeros((0, FEATURE_SIZE), dtype=np.float32),
        action_mask=np.zeros((0, 5), dtype=np.float32),
        buy_mask=np.zeros((0, 10), dtype=np.float32),
        action_label=np.zeros((0,), dtype=np.int64),
        buy_label=np.zeros((0,), dtype=np.int64),
        outcome=np.zeros((0,), dtype=np.int8),
        action_behavior_probability=np.zeros((0,), dtype=np.float32),
        buy_behavior_probability=np.zeros((0,), dtype=np.float32),
        stats=stats,
    )


def _optional_probability(value: Any) -> float:
    if value is None:
        return math.nan
    number = float(value)
    return number if math.isfinite(number) else math.nan


def _read_lines(source: Path, stats: dict[str, Any]) -> list[str]:
    if source.suffix != ".gz":
        return source.read_text(encoding="utf-8").splitlines()
    lines: list[str] = []
    try:
        with gzip.open(source, "rt", encoding="utf-8") as stream:
            while True:
                try:
                    line = stream.readline()
                except (EOFError, OSError):
                    stats["corrupt_lines"] += 1
                    break
                if not line:
                    break
                lines.append(line.rstrip("\r\n"))
    except (EOFError, OSError):
        stats["corrupt_lines"] += 1
    return lines


def load_selfplay_dataset(path: str | Path = DEFAULT_SELFPLAY_FILE) -> SelfplayDataset:
    source = Path(path)
    stats: dict[str, Any] = {
        "path": str(source),
        "games": 0,
        "samples": 0,
        "skipped": 0,
        "corrupt_lines": 0,
        "policies": {},
        "results": {},
    }
    if not source.exists():
        return _empty_dataset(stats)

    obs_rows: list[np.ndarray] = []
    action_masks: list[np.ndarray] = []
    buy_masks: list[np.ndarray] = []
    action_labels: list[int] = []
    buy_labels: list[int] = []
    outcomes: list[int] = []
    action_probs: list[float] = []
    buy_probs: list[float] = []
    policy_ids: list[str] = []
    seats: list[int] = []
    rounds: list[int] = []

    for line in _read_lines(source, stats):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            stats["corrupt_lines"] += 1
            continue
        if not isinstance(record, dict) or record.get("schema") != SELFPLAY_SCHEMA:
            continue
        stats["games"] += 1
        result = record.get("result") if isinstance(record.get("result"), dict) else {}
        winner = result.get("winnerSeat")
        if not isinstance(winner, int) or winner not in (0, 1):
            winner = None
        result_type = str(result.get("type") or "unknown")
        stats["results"][result_type] = stats["results"].get(result_type, 0) + 1

        for round_record in record.get("rounds") or []:
            if not isinstance(round_record, dict):
                continue
            round_no = round_record.get("round")
            for decision in round_record.get("decisions") or []:
                try:
                    if not isinstance(decision, dict) or decision.get("kind") != "ai-policy":
                        raise ValueError("决策类型错误")
                    seat = int(decision.get("seat"))
                    if seat not in (0, 1):
                        raise ValueError("席位错误")
                    features = upgrade_observation(decision.get("features") or [])
                    action_mask = np.asarray(decision.get("actionMask"), dtype=np.float32)
                    buy_mask = np.asarray(decision.get("buyMask"), dtype=np.float32)
                    if not np.isfinite(features).all():
                        raise ValueError("特征维度或数值错误")
                    if action_mask.shape != (5,) or buy_mask.shape != (10,):
                        raise ValueError("掩码维度错误")
                    chosen = decision.get("chosen") or {}
                    action_label = int(chosen.get("actionIndex"))
                    buy_label = int(chosen.get("buyChoice"))
                    if (
                        not 0 <= action_label < 5
                        or action_mask[action_label] <= 0.5
                        or not 0 <= buy_label < 10
                        or buy_mask[buy_label] <= 0.5
                    ):
                        raise ValueError("非法动作或购买标签")
                    policy_id = str(decision.get("policyId") or "unknown")
                    outcome = 0 if winner is None else (1 if seat == winner else -1)
                except (TypeError, ValueError):
                    stats["skipped"] += 1
                    continue

                obs_rows.append(features)
                action_masks.append(action_mask)
                buy_masks.append(buy_mask)
                action_labels.append(action_label)
                buy_labels.append(buy_label)
                outcomes.append(outcome)
                action_probs.append(
                    _optional_probability(decision.get("actionBehaviorProbability"))
                )
                buy_probs.append(
                    _optional_probability(decision.get("buyBehaviorProbability"))
                )
                policy_ids.append(policy_id)
                seats.append(seat)
                rounds.append(int(round_no) if isinstance(round_no, int) else 0)
                stats["policies"][policy_id] = stats["policies"].get(policy_id, 0) + 1

    stats["samples"] = len(action_labels)
    if not action_labels:
        return _empty_dataset(stats)
    return SelfplayDataset(
        obs=np.asarray(obs_rows, dtype=np.float32).reshape(-1, FEATURE_SIZE),
        action_mask=np.asarray(action_masks, dtype=np.float32).reshape(-1, 5),
        buy_mask=np.asarray(buy_masks, dtype=np.float32).reshape(-1, 10),
        action_label=np.asarray(action_labels, dtype=np.int64),
        buy_label=np.asarray(buy_labels, dtype=np.int64),
        outcome=np.asarray(outcomes, dtype=np.int8),
        action_behavior_probability=np.asarray(action_probs, dtype=np.float32),
        buy_behavior_probability=np.asarray(buy_probs, dtype=np.float32),
        policy_ids=policy_ids,
        seats=np.asarray(seats, dtype=np.int8),
        rounds=np.asarray(rounds, dtype=np.int16),
        stats=stats,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="汇总模型互搏训练素材")
    parser.add_argument("--path", type=str, default=str(DEFAULT_SELFPLAY_FILE))
    args = parser.parse_args()
    dataset = load_selfplay_dataset(args.path)
    print(json.dumps({**dataset.stats, "samples": dataset.n_samples}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
