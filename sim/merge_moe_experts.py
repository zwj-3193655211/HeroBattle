"""把逐英雄专精训练出来的 MoE 专家头合并成一份完整的 MoE checkpoint。

用法：
    python sim/merge_moe_experts.py \
        --base sim/runs/moe-v1-tactician-rule/ckpt_0120.pt \
        --expert 圣骑士=sim/runs/moe-v3-expert-paladin/ckpt_0260.pt \
        --expert 游侠=sim/runs/moe-v3-expert-ranger/ckpt_0260.pt \
        ... \
        --out sim/runs/moe-v3-merged/ckpt_0000.pt

合并规则：
  - 共享主干（trunk.*）、value 头、routing 缓冲全部取自 base；
  - 第 i 个专家的 hidden/action/buy 参数取自 --expert 里对应英雄的那份 checkpoint。
专家顺序由 base 的 experts 列表（英雄顺序）决定。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import torch

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from sim.ppo_model import load_checkpoint, save_checkpoint


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="合并逐英雄专精训练得到的 MoE 专家头")
    ap.add_argument("--base", required=True, help="基础 MoE checkpoint（提供主干/value/专家顺序）")
    ap.add_argument(
        "--expert",
        action="append",
        default=[],
        required=True,
        help="英雄名=checkpoint 路径，可重复；英雄名需与 base 的 experts 一致",
    )
    ap.add_argument("--out", required=True, help="合并后 checkpoint 输出路径")
    ap.add_argument("--update", type=int, default=0, help="合并后 checkpoint 记录的 update 编号")
    ap.add_argument("--report", default="", help="可选：合并明细 JSON 输出路径")
    return ap.parse_args()


def main() -> None:
    args = parse_args()
    base_model, base_payload = load_checkpoint(args.base, map_location="cpu")
    config = base_model.config()
    if config.get("arch") != "moe":
        raise SystemExit(f"--base 不是 MoE checkpoint：{args.base}")
    heroes = [str(item.get("hero")) for item in config.get("experts", [])]

    mapping: dict[str, str] = {}
    for item in args.expert:
        if "=" not in item:
            raise SystemExit(f"--expert 格式应为 英雄名=路径：{item}")
        hero, path = item.split("=", 1)
        mapping[hero.strip()] = path.strip()
    missing = [hero for hero in heroes if hero not in mapping]
    if missing:
        raise SystemExit(f"缺少这些英雄的专家 checkpoint：{missing}")

    base_state = base_model.state_dict()
    merged_state = {key: value.clone() for key, value in base_state.items()}
    details = []
    for index, hero in enumerate(heroes):
        expert_model, expert_payload = load_checkpoint(mapping[hero], map_location="cpu")
        expert_config = expert_model.config()
        if expert_config.get("arch") != "moe":
            raise SystemExit(f"{hero} 的 checkpoint 不是 MoE：{mapping[hero]}")
        if [str(x.get("hero")) for x in expert_config.get("experts", [])] != heroes:
            raise SystemExit(f"{hero} 的 checkpoint 专家顺序与 base 不一致")
        expert_state = expert_model.state_dict()
        copied = []
        for key in base_state:
            if not key.startswith(f"experts.{index}."):
                continue
            if key not in expert_state:
                raise SystemExit(f"{hero} 的 checkpoint 缺少参数 {key}")
            merged_state[key] = expert_state[key].clone()
            copied.append(key)
        details.append(
            {
                "hero": hero,
                "expert_index": index,
                "source": mapping[hero],
                "source_update": int(expert_payload.get("update", 0)),
                "params": copied,
            }
        )

    base_model.load_state_dict(merged_state)
    out_path = Path(args.out)
    metadata = dict(base_payload.get("metadata") or {})
    metadata["merged_experts"] = details
    metadata["merge_base"] = str(args.base)
    save_checkpoint(
        out_path,
        base_model,
        feature_names=list(base_payload["feature_names"]),
        actions=list(base_payload["actions"]),
        items=list(base_payload["items"]),
        update=args.update,
        metadata=metadata,
    )
    print(f"合并完成：{out_path}")
    for item in details:
        print(f"  {item['hero']:6s} ← {item['source']} (u{item['source_update']:04d})")

    if args.report:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps({"base": args.base, "experts": details}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"明细：{report_path}")


if __name__ == "__main__":
    main()
