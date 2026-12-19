"""把旧 PPO checkpoint 的购买头迁移到当前装备表。

只按装备名称复制 logits：原有装备保留其购买行；规则中新增的装备追加一行零权重、
强负偏置，先保持“不买”。共享主干、行动头、价值头及训练状态原样保留。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import torch

REPO_DIR = Path(__file__).resolve().parent.parent
if str(REPO_DIR) not in sys.path:
    sys.path.insert(0, str(REPO_DIR))

from sim.bridge import WorkerBridge
from sim.ppo_model import ActorCritic


def migrate_payload(
    payload: dict[str, Any],
    target_items: list[str],
    *,
    missing_bias: float = -20.0,
) -> tuple[ActorCritic, dict[str, Any]]:
    source_items = list(payload.get("items") or [])
    if len(set(source_items)) != len(source_items):
        raise ValueError("源 checkpoint 的装备名称有重复")
    if len(set(target_items)) != len(target_items):
        raise ValueError("目标装备名称有重复")

    source_state = payload["state_dict"]
    old_weight = source_state["buy_head.weight"]
    old_bias = source_state["buy_head.bias"]
    if old_weight.shape[0] != len(source_items) + 1 or old_bias.shape[0] != len(source_items) + 1:
        raise ValueError("源 checkpoint 的购买头维度与 items 不一致")

    source_index = {name: index + 1 for index, name in enumerate(source_items)}
    new_weight = torch.zeros(
        (len(target_items) + 1, old_weight.shape[1]),
        dtype=old_weight.dtype,
    )
    new_bias = torch.full((len(target_items) + 1,), float(missing_bias), dtype=old_bias.dtype)
    new_weight[0] = old_weight[0]
    new_bias[0] = old_bias[0]
    added_items: list[str] = []
    for target_index, name in enumerate(target_items, start=1):
        old_index = source_index.get(name)
        if old_index is None:
            added_items.append(name)
            continue
        new_weight[target_index] = old_weight[old_index]
        new_bias[target_index] = old_bias[old_index]

    config = dict(payload["config"])
    config["buy_dim"] = len(target_items) + 1
    model = ActorCritic(**config)
    new_state = dict(source_state)
    new_state["buy_head.weight"] = new_weight
    new_state["buy_head.bias"] = new_bias
    model.load_state_dict(new_state)

    new_payload = dict(payload)
    new_payload["config"] = config
    new_payload["items"] = list(target_items)
    new_payload["state_dict"] = new_state
    new_payload["metadata"] = {
        **dict(payload.get("metadata") or {}),
        "migrated_from_items": source_items,
        "migrated_added_items": added_items,
        "migrated_missing_bias": float(missing_bias),
    }
    return model, new_payload


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="按当前装备表迁移 PPO checkpoint 的购买头")
    p.add_argument("--input", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--missing-bias", type=float, default=-20.0)
    return p.parse_args()


def main() -> None:
    args = parse_args()
    with WorkerBridge() as bridge:
        meta = bridge.meta()
    target_items = list(meta["items"])
    payload = torch.load(Path(args.input), map_location="cpu", weights_only=False)
    model, migrated = migrate_payload(payload, target_items, missing_bias=args.missing_bias)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    torch.save(migrated, out)
    print(
        f"已迁移 {args.input} -> {out}；购买头 {payload['config']['buy_dim']} -> "
        f"{model.config()['buy_dim']}，新增装备：{migrated['metadata']['migrated_added_items']}"
    )


if __name__ == "__main__":
    main()
