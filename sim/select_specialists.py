"""Evaluate per-hero specialist checkpoints and merge them into the pool manifest.

Each specialist is evaluated with its hero fixed (skill random) against random,
berserker-rule, and the v12 research u050 reference. All run directories of a hero
(e.g. first round ``-rule`` and second round ``-rule-r2``) are scanned; the best
checkpoint per hero is chosen by 0.5 * vs_berserker_rule + 0.5 * vs_random
(ties broken by the reference score, then update), exported with
``specialist_hero`` metadata, and written to the manifest's ``specialists`` list.
The generalist ``models`` list is left untouched.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
PY = sys.executable
WEIGHTS_DIR = REPO / "sim" / "weights"
POOL_DIR = WEIGHTS_DIR / "pool"
MANIFEST_PATH = POOL_DIR / "manifest.json"
REF = REPO / "sim/runs/coevolution-v12-mixed-refine/policies/research/ckpt_0050.pt"
DEFAULT_EVAL_DIR = "sim/runs/specialist-pilot/eval"
DEFAULT_REPORT_DIR = "sim/runs/pool-selection"
DEFAULT_UPDATES = "120,140,160,180,200,220,240,260"

SPECIALISTS = [
    {
        "hero": "圣骑士",
        "slug": "paladin",
        "runs": [
            "sim/runs/specialist-paladin-v12u100-rule",
            "sim/runs/specialist-paladin-v12u100-rule-r2",
        ],
    },
    {
        "hero": "游侠",
        "slug": "ranger",
        "runs": [
            "sim/runs/specialist-ranger-v12u100-rule",
            "sim/runs/specialist-ranger-v12u100-rule-r2",
        ],
    },
    {
        "hero": "法师",
        "slug": "mage",
        "runs": [
            "sim/runs/specialist-mage-v12u100-rule",
            "sim/runs/specialist-mage-v12u100-rule-r2",
        ],
    },
    {
        "hero": "狂战士",
        "slug": "berserker",
        "runs": [
            "sim/runs/specialist-berserker-v12u100-rule",
            "sim/runs/specialist-berserker-v12u100-rule-r2",
        ],
    },
    {
        "hero": "牧师",
        "slug": "priest",
        "runs": [
            "sim/runs/specialist-priest-v12u100-rule",
            "sim/runs/specialist-priest-v12u100-rule-r2",
        ],
    },
    {
        "hero": "刺客",
        "slug": "assassin",
        "runs": [
            "sim/runs/specialist-assassin-v12u100-rule",
            "sim/runs/specialist-assassin-v12u100-rule-r2",
        ],
    },
    {
        "hero": "战士",
        "slug": "warrior",
        "runs": [
            "sim/runs/specialist-warrior-v12u100-rule",
            "sim/runs/specialist-warrior-v12u100-rule-r2",
        ],
    },
]

OPPONENTS = [
    ("random", ["--opponent", "random"], 20262811),
    ("rule", ["--opponent", "berserker-rule"], 20262812),
    ("refu050", ["--opponent", str(REF), "--opponent-temperature", "1.0"], 20262813),
]


def rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO).as_posix()
    except ValueError:
        return str(path)


def load_json(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def score_of(result: dict[str, Any]) -> float:
    if isinstance(result.get("score"), (int, float)):
        return float(result["score"])
    games = int(result.get("games") or 0)
    if games <= 0:
        return 0.0
    wins = int(result.get("wins") or 0)
    draws = int(result.get("draws") or 0)
    return (wins + 0.5 * draws) / games


def run_short_tag(run_dir: Path, slug: str) -> str:
    """短标签：...-v12u100-rule → rule，...-v12u100-rule-r2 → rule-r2（兼容首轮评估缓存文件名）。"""
    prefix = f"specialist-{slug}-"
    name = run_dir.name
    rest = name[len(prefix):] if name.startswith(prefix) else name
    return re.sub(r"^v\d+u\d+-", "", rest)


def candidate_id(slug: str, run_tag: str, update: int) -> str:
    mid = "" if run_tag == "rule" else "-" + re.sub(r"^rule-", "", run_tag)
    return f"specialist-{slug}{mid}-u{update:03d}"


def resumed_update(run_dir: Path) -> int | None:
    config = load_json(run_dir / "run_config.json") or {}
    resume = str((config.get("args") or {}).get("resume") or "")
    match = re.search(r"ckpt_(\d+)\.pt$", resume)
    return int(match.group(1)) if match else None


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="筛选各英雄专精检查点并写入随机池 manifest")
    ap.add_argument("--updates", default=DEFAULT_UPDATES)
    ap.add_argument("--games", type=int, default=1000)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--eval-dir", default=DEFAULT_EVAL_DIR)
    ap.add_argument("--report-dir", default=DEFAULT_REPORT_DIR)
    ap.add_argument("--apply", action="store_true", help="导出选中专精到 pool 并更新 manifest")
    return ap.parse_args()


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = parse_args()
    eval_dir = (REPO / args.eval_dir).resolve()
    eval_dir.mkdir(parents=True, exist_ok=True)
    report_dir = (REPO / args.report_dir).resolve()
    report_dir.mkdir(parents=True, exist_ok=True)
    updates = [int(x) for x in args.updates.split(",") if x.strip()]

    tasks: list[dict[str, Any]] = []
    for spec in SPECIALISTS:
        seen_paths: set[Path] = set()
        for run_rel in spec["runs"]:
            run_dir = (REPO / run_rel).resolve()
            if not run_dir.is_dir():
                continue
            rtag = run_short_tag(run_dir, spec["slug"])
            skip_update = resumed_update(run_dir)
            for update in updates:
                checkpoint = run_dir / f"ckpt_{update:04d}.pt"
                if not checkpoint.exists():
                    continue
                if skip_update is not None and update == skip_update:
                    # 续训目录里的初始检查点是上一轮权重副本，跳过避免重复候选。
                    continue
                resolved = checkpoint.resolve()
                if resolved in seen_paths:
                    continue
                seen_paths.add(resolved)
                for tag, extra, seed in OPPONENTS:
                    out = eval_dir / (
                        f"{spec['slug']}-{rtag}-u{update:03d}-{spec['hero']}-vs-{tag}.json"
                    )
                    tasks.append(
                        {
                            "hero": spec["hero"],
                            "slug": spec["slug"],
                            "run_tag": rtag,
                            "run_rel": run_rel,
                            "update": update,
                            "checkpoint": checkpoint,
                            "tag": tag,
                            "extra": extra,
                            "seed": seed,
                            "out": out,
                        }
                    )

    def run_eval(task: dict[str, Any]) -> dict[str, Any]:
        out: Path = task["out"]
        if out.exists():
            cached = load_json(out)
            if cached is not None and int(cached.get("games") or 0) == args.games:
                return cached
        out.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            PY,
            "sim/eval.py",
            "--model",
            str(task["checkpoint"]),
            "--model-hero",
            task["hero"],
            "--games",
            str(args.games),
            "--seed",
            str(task["seed"]),
            "--temperature",
            "1.0",
            "--combos",
            "sim/combos.json",
            "--combo-explore",
            "0.2",
            "--out",
            str(out),
            *task["extra"],
        ]
        subprocess.run(cmd, cwd=REPO, check=True, stdout=subprocess.DEVNULL)
        result = load_json(out)
        if result is None:
            raise RuntimeError(f"评估未生成结果：{out}")
        return result

    results: dict[tuple[str, str, int, str], dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        future_map = {
            pool.submit(run_eval, task): (
                task["slug"],
                task["run_tag"],
                task["update"],
                task["tag"],
            )
            for task in tasks
        }
        for future in concurrent.futures.as_completed(future_map):
            results[future_map[future]] = future.result()

    candidates_by_hero: dict[str, list[dict[str, Any]]] = {spec["hero"]: [] for spec in SPECIALISTS}
    for spec in SPECIALISTS:
        hero = spec["hero"]
        for run_rel in spec["runs"]:
            run_dir = (REPO / run_rel).resolve()
            if not run_dir.is_dir():
                continue
            rtag = run_short_tag(run_dir, spec["slug"])
            skip_update = resumed_update(run_dir)
            for update in updates:
                if skip_update is not None and update == skip_update:
                    continue
                checkpoint = run_dir / f"ckpt_{update:04d}.pt"
                if not checkpoint.exists():
                    continue
                keys = [(spec["slug"], rtag, update, tag) for tag, _, _ in OPPONENTS]
                if not all(key in results for key in keys):
                    continue
                rule = results[(spec["slug"], rtag, update, "rule")]
                rnd = results[(spec["slug"], rtag, update, "random")]
                ref = results[(spec["slug"], rtag, update, "refu050")]
                rule_score = score_of(rule)
                random_score = score_of(rnd)
                ref_score = score_of(ref)
                cid = candidate_id(spec["slug"], rtag, update)
                candidates_by_hero[hero].append(
                    {
                        "id": cid,
                        "hero": hero,
                        "slug": spec["slug"],
                        "run_tag": rtag,
                        "run": run_rel,
                        "update": update,
                        "checkpoint": rel(checkpoint),
                        "checkpoint_path": str(checkpoint.resolve()),
                        "rule_score": rule_score,
                        "random_score": random_score,
                        "reference_score": ref_score,
                        "combined_score": 0.5 * (rule_score + random_score),
                        "win_rate_rule": float(rule.get("win_rate", 0.0)),
                        "win_rate_random": float(rnd.get("win_rate", 0.0)),
                        "win_rate_reference": float(ref.get("win_rate", 0.0)),
                        "eval_files": {
                            "rule": rel(eval_dir / f"{spec['slug']}-{rtag}-u{update:03d}-{hero}-vs-rule.json"),
                            "random": rel(eval_dir / f"{spec['slug']}-{rtag}-u{update:03d}-{hero}-vs-random.json"),
                            "reference": rel(eval_dir / f"{spec['slug']}-{rtag}-u{update:03d}-{hero}-vs-refu050.json"),
                        },
                    }
                )

    selected: list[dict[str, Any]] = []
    print("\n专精检查点排名（0.5×对规则 + 0.5×对随机；同分看参考 u050）：", flush=True)
    for spec in SPECIALISTS:
        hero = spec["hero"]
        ranked = sorted(
            candidates_by_hero[hero],
            key=lambda item: (
                -item["combined_score"],
                -item["reference_score"],
                -item["update"],
                "-r2-" in item["id"],
                item["id"],
            ),
        )
        for index, item in enumerate(ranked, start=1):
            mark = "*" if index == 1 else " "
            print(
                f"{mark}{hero:3s} {item['id']:32s} rule={item['rule_score']:.4f} "
                f"random={item['random_score']:.4f} ref={item['reference_score']:.4f} "
                f"combined={item['combined_score']:.4f}",
                flush=True,
            )
        if not ranked:
            print(f"！{hero} 没有可用专精检查点", flush=True)
            continue
        best = dict(ranked[0])
        suffix = best["id"].split(f"specialist-{best['slug']}-", 1)[-1]
        best["label"] = f"{hero}专精 {suffix}"
        best["temperature"] = 1.0
        best["random_action_rate"] = 0.0
        best["random_buy_rate"] = 0.0
        best["specialist_hero"] = hero
        best["description"] = (
            f"英雄专精：{hero}（技能随机）；对规则 {best['rule_score']:.1%} / "
            f"对随机 {best['random_score']:.1%} / 对参考 u050 {best['reference_score']:.1%}"
        )
        selected.append(best)

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    report = {
        "created_at": timestamp,
        "settings": {
            "games": args.games,
            "updates": updates,
            "metric": "0.5 * vs_berserker_rule + 0.5 * vs_random; tie-break vs_reference_then_update",
            "seeds": {tag: seed for tag, _, seed in OPPONENTS},
            "eval_dir": rel(eval_dir),
        },
        "selected": selected,
        "candidates": candidates_by_hero,
    }
    report_path = report_dir / f"specialists-{timestamp}.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (report_dir / "specialists-latest.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\n报告：{rel(report_path)}", flush=True)

    if args.apply:
        POOL_DIR.mkdir(parents=True, exist_ok=True)
        manifest = load_json(MANIFEST_PATH) or {"version": 1, "models": []}
        previous_specialists = (
            manifest.get("specialists") if isinstance(manifest.get("specialists"), list) else []
        )
        for item in selected:
            out_path = POOL_DIR / f"{item['id']}.json"
            command = [
                PY,
                "sim/export_weights.py",
                "--checkpoint",
                item["checkpoint_path"],
                "--out",
                str(out_path),
                "--id",
                item["id"],
                "--label",
                item["label"],
                "--description",
                item["description"],
                "--temperature",
                str(item["temperature"]),
                "--random-action-rate",
                str(item["random_action_rate"]),
                "--random-buy-rate",
                str(item["random_buy_rate"]),
                "--specialist-hero",
                item["specialist_hero"],
            ]
            subprocess.run(command, cwd=REPO, check=True, stdout=subprocess.DEVNULL)
        manifest["version"] = 1
        manifest["updated_at"] = timestamp
        manifest["specialists_selection"] = {
            "metric": report["settings"]["metric"],
            "games": args.games,
            "updates": updates,
            "report": rel(report_path),
        }
        manifest["specialists"] = [
            {
                "id": item["id"],
                "label": item["label"],
                "file": f"pool/{item['id']}.json",
                "checkpoint": item["checkpoint"],
                "update": item["update"],
                "family": "specialist",
                "specialist_hero": item["specialist_hero"],
                "hero_slug": item["slug"],
                "run": item["run"],
                "temperature": item["temperature"],
                "random_action_rate": item["random_action_rate"],
                "random_buy_rate": item["random_buy_rate"],
                "rule_score": item["rule_score"],
                "random_score": item["random_score"],
                "reference_score": item["reference_score"],
                "combined_score": item["combined_score"],
            }
            for item in selected
        ]
        # Drop exports from the previous specialist list that are no longer selected.
        keep_ids = {item["id"] for item in selected}
        for old in previous_specialists:
            if not isinstance(old, dict):
                continue
            old_id = old.get("id")
            if old_id and old_id not in keep_ids:
                old_file = POOL_DIR / f"{old_id}.json"
                if old_file.exists():
                    old_file.unlink()
        MANIFEST_PATH.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"已导出 {len(selected)} 个专精模型并更新 {rel(MANIFEST_PATH)}", flush=True)


if __name__ == "__main__":
    main()
