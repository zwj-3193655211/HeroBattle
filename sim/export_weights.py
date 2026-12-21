"""把 PPO checkpoint 导出成 Node/浏览器可直接读取的纯 JSON 权重。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import torch
import torch.nn as nn

REPO_DIR = Path(__file__).resolve().parent.parent
if str(REPO_DIR) not in sys.path:
    sys.path.insert(0, str(REPO_DIR))

from sim.bridge import WorkerBridge
from sim.ppo_model import (
    ActorCritic,
    checkpoint_buy_mode,
    checkpoint_max_buys,
    load_checkpoint,
)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="导出 HeroBattle PPO JSON 权重")
    p.add_argument("--checkpoint", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--id", dest="policy_id", default="")
    p.add_argument("--label", default="")
    p.add_argument("--description", default="")
    p.add_argument("--temperature", type=float, default=0.35)
    p.add_argument("--random-action-rate", type=float, default=0.0)
    p.add_argument("--random-buy-rate", type=float, default=0.0)
    p.add_argument("--specialist-hero", default="", help="专精模型绑定的英雄名（技能仍随机）")
    p.add_argument("--precision", type=int, default=7)
    return p.parse_args()


def rounded_list(tensor, digits: int) -> list[Any]:
    data = tensor.detach().cpu().tolist()

    def walk(value: Any) -> Any:
        if isinstance(value, list):
            return [walk(v) for v in value]
        return round(float(value), digits)

    return walk(data)


def linear_json(layer: nn.Linear, digits: int) -> dict[str, Any]:
    return {
        "weight": rounded_list(layer.weight, digits),
        "bias": rounded_list(layer.bias, digits),
    }


def main() -> None:
    args = parse_args()
    model, payload = load_checkpoint(args.checkpoint, map_location="cpu")
    model.eval()

    with WorkerBridge() as bridge:
        meta = bridge.meta()
    if payload.get("feature_names") != meta["feature_names"]:
        raise SystemExit("checkpoint 的特征顺序与当前 hb-env.mjs 不一致，请先核对规则特征")
    if payload.get("actions") != meta["actions"] or payload.get("items") != meta["items"]:
        raise SystemExit("checkpoint 的动作/装备顺序与当前环境不一致")
    specialist_hero = args.specialist_hero.strip()
    if specialist_hero and specialist_hero not in meta["heroes"]:
        raise SystemExit(f"未知的专精英雄：{specialist_hero}")

    trunk_layers = [layer for layer in model.trunk if isinstance(layer, nn.Linear)]
    out_path = Path(args.out)
    policy_id = args.policy_id or out_path.stem
    expert_meta = getattr(model, "expert_meta", None)
    architecture: dict[str, Any] = {
        "input": model.obs_dim,
        "hidden_sizes": list(model.hidden_sizes),
        "activation": "tanh",
        "action_outputs": model.action_dim,
        "buy_outputs": model.buy_dim,
    }
    result: dict[str, Any] = {
        "version": 1,
        "id": policy_id,
        "label": args.label or policy_id,
        "description": args.description,
        "format": "herobattle-policy-v1",
        **({"specialist_hero": specialist_hero} if specialist_hero else {}),
        "feature_names": meta["feature_names"],
        "actions": meta["actions"],
        "items": meta["items"],
        "architecture": architecture,
        "buy_mode": checkpoint_buy_mode(payload),
        "max_buys": checkpoint_max_buys(payload),
        "trunk": [linear_json(layer, args.precision) for layer in trunk_layers],
        "inference": {
            "temperature": args.temperature,
            "random_action_rate": args.random_action_rate,
            "random_buy_rate": args.random_buy_rate,
            "buy_none_index": 0,
            "max_buys": checkpoint_max_buys(payload),
        },
        "source": {
            "checkpoint": str(Path(args.checkpoint)),
            "update": int(payload.get("update", 0)),
            "metadata": payload.get("metadata", {}),
        },
    }
    if expert_meta:
        # MoE：共享主干 + 每英雄一个专家，推理时按 self_trait one-hot 硬路由
        architecture["arch"] = "moe"
        architecture["expert_hidden"] = int(model.expert_hidden)
        architecture["trait_ids"] = list(model.trait_ids)
        architecture["trait_columns"] = list(model.trait_columns)
        result["experts"] = [
            {
                "hero": meta_expert["hero"],
                "trait": meta_expert["trait"],
                "hidden": linear_json(expert.hidden, args.precision),
                "action": linear_json(expert.action, args.precision),
                "buy": linear_json(expert.buy, args.precision),
            }
            for meta_expert, expert in zip(model.expert_meta, model.experts)
        ]
        result["heads"] = {"value": linear_json(model.value_head, args.precision)}
    else:
        result["heads"] = {
            "action": linear_json(model.action_head, args.precision),
            "buy": linear_json(model.buy_head, args.precision),
            "value": linear_json(model.value_head, args.precision),
        }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(result, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    print(f"导出完成：{out_path}（{out_path.stat().st_size / 1024:.1f} KB）")


if __name__ == "__main__":
    main()
