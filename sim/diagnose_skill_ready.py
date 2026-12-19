"""诊断策略是否会响应“对手技能是否可用”这两个显式特征。

脚本随机走若干完整回合，收集真实合法局面，然后做两类反事实：

1. 只翻转 ``opp_skill_ready``，保持剩余冷却数值和其他观测不变；
2. 把对手状态整体改成“技能可用（冷却 0）”与“冷却中（数值 0.2）”。

输出行动概率的平均总变差距离，以及从冷却到可用时各行动概率的平均变化。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import torch

REPO_DIR = Path(__file__).resolve().parent.parent
if str(REPO_DIR) not in sys.path:
    sys.path.insert(0, str(REPO_DIR))

from sim.bridge import WorkerBridge
from sim.observation_schema import (
    OPP_SKILL_READY_INDEX,
    skill_ready_from_cooldown,
)
from sim.ppo_model import (
    ActorCritic,
    adapt_checkpoint_to_features,
    load_checkpoint,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="诊断模型的对手技能冷却感知")
    parser.add_argument("--model", required=True)
    parser.add_argument("--samples", type=int, default=4096)
    parser.add_argument("--seed", type=int, default=20261899)
    parser.add_argument("--temperature", type=float, default=1.0)
    parser.add_argument("--node", type=str, default=None)
    parser.add_argument("--out", type=str, default="")
    return parser.parse_args()


def load_model(path: str, feature_names: list[str]) -> ActorCritic:
    model, payload = load_checkpoint(path, map_location="cpu")
    if payload.get("feature_names") != feature_names:
        model, payload, _ = adapt_checkpoint_to_features(payload, feature_names)
    model.eval()
    return model


def masked_probabilities(
    model: ActorCritic,
    observations: np.ndarray,
    action_masks: np.ndarray,
    temperature: float,
) -> np.ndarray:
    with torch.no_grad():
        logits, _, _ = model(torch.from_numpy(observations))
        logits = logits.masked_fill(
            torch.from_numpy(action_masks) <= 0.5,
            -1e9,
        )
        return torch.softmax(
            logits / max(float(temperature), 1e-3),
            dim=-1,
        ).numpy()


def main() -> None:
    args = parse_args()
    rng = np.random.default_rng(args.seed)
    observations: list[np.ndarray] = []
    action_masks: list[np.ndarray] = []

    with WorkerBridge(node=args.node) as bridge:
        meta = bridge.meta()
        model = load_model(args.model, list(meta["feature_names"]))
        reset = bridge.reset(seed=int(rng.integers(1, 2**31 - 1)))
        obs = np.asarray(reset["obs"], dtype=np.float32)
        masks = np.asarray(reset["mask"], dtype=np.float32)

        while len(observations) < args.samples:
            for seat in range(2):
                observations.append(obs[seat].copy())
                action_masks.append(masks[seat].copy())
                if len(observations) >= args.samples:
                    break
            actions: list[int] = []
            for seat in range(2):
                legal = np.flatnonzero(masks[seat] > 0.5)
                actions.append(int(rng.choice(legal)))
            out = bridge.step(actions)
            if out.get("done"):
                reset = bridge.reset(seed=int(rng.integers(1, 2**31 - 1)))
                obs = np.asarray(reset["obs"], dtype=np.float32)
                masks = np.asarray(reset["mask"], dtype=np.float32)
            else:
                obs = np.asarray(out["obs"], dtype=np.float32)
                masks = np.asarray(out["mask"], dtype=np.float32)

    x = np.asarray(observations, dtype=np.float32)
    m = np.asarray(action_masks, dtype=np.float32)
    naturally_ready = x[:, OPP_SKILL_READY_INDEX] > 0.5
    naturally_cooling = ~naturally_ready

    base = masked_probabilities(model, x, m, args.temperature)

    flag_cool = x.copy()
    flag_cool[:, OPP_SKILL_READY_INDEX] = 0.0
    flag_ready = x.copy()
    flag_ready[:, OPP_SKILL_READY_INDEX] = 1.0
    p_flag_cool = masked_probabilities(model, flag_cool, m, args.temperature)
    p_flag_ready = masked_probabilities(model, flag_ready, m, args.temperature)
    flag_tv = 0.5 * np.abs(p_flag_ready - p_flag_cool).sum(axis=1)

    # 旧 19 维中 opp 的 skill_cd_norm 位于第 23 位，两个新标记位于第 39/40 位。
    status_cool = x.copy()
    status_ready = x.copy()
    status_cool[:, 19 + 4] = 0.2
    status_cool[:, OPP_SKILL_READY_INDEX] = skill_ready_from_cooldown(0.2)
    status_ready[:, 19 + 4] = 0.0
    status_ready[:, OPP_SKILL_READY_INDEX] = skill_ready_from_cooldown(0.0)
    p_status_cool = masked_probabilities(
        model, status_cool, m, args.temperature
    )
    p_status_ready = masked_probabilities(
        model, status_ready, m, args.temperature
    )
    status_tv = 0.5 * np.abs(p_status_ready - p_status_cool).sum(axis=1)
    action_delta = (p_status_ready - p_status_cool).mean(axis=0)

    result: dict[str, Any] = {
        "model": args.model,
        "samples": int(len(x)),
        "naturally_ready": int(naturally_ready.sum()),
        "naturally_cooling": int(naturally_cooling.sum()),
        "flag_only_tv": {
            "mean": float(flag_tv.mean()),
            "max": float(flag_tv.max()),
            "nonzero_rate": float((flag_tv > 1e-6).mean()),
        },
        "ready_vs_cooling_tv": {
            "mean": float(status_tv.mean()),
            "max": float(status_tv.max()),
            "nonzero_rate": float((status_tv > 1e-6).mean()),
        },
        "action_probability_delta_ready_minus_cooling": {
            name: float(value) for name, value in zip(meta["actions"], action_delta)
        },
        "natural_action_probability_mean": {
            name: float(value) for name, value in zip(meta["actions"], base.mean(axis=0))
        },
    }
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
