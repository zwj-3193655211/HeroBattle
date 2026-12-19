"""Pick the best N trained policies for the unified human-vs-AI pool.

Ranking: 50% score vs berserker-rule + 50% score vs random, with a penalty when
the full quality gate is not passed.  Selected policies are exported into
``sim/weights/pool/`` and listed in ``sim/weights/pool/manifest.json``; the
legacy six weight files are left untouched.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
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

LEGACY_SLOTS = ["easy", "normal", "hard", "research", "counter", "tactician"]
LEGACY_CHECKPOINT_OVERRIDES = {
    "easy": "sim/runs/berserker-rule-eval/migrated/easy.pt",
    "normal": "sim/runs/berserker-rule-eval/migrated/normal.pt",
    "hard": "sim/runs/migrated-v19/ckpt_hard_v16_1125.pt",
}
MODEL_LABELS = {
    "research": "研究",
    "tactician": "战术家",
    "easy": "简单",
    "normal": "一般",
    "hard": "困难",
    "counter": "反打",
}
DEFAULT_RULE_SEED = 20262101
DEFAULT_RANDOM_SEED = 20269408


def rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO).as_posix()
    except ValueError:
        return str(path)


def slug(text: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]+", "-", text).strip("-").lower()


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


def short_run_tag(run_dir: Path) -> str:
    config = load_json(run_dir / "run_config.json") or {}
    name = str(config.get("name") or run_dir.name)
    match = re.search(r"v(\d+)", name)
    if match:
        return f"v{match.group(1)}"
    return slug(name)


def candidate_from_checkpoint(
    checkpoint: Path,
    *,
    cid: str,
    label: str,
    family: str,
    update: int | None,
    temperature: float = 1.0,
    random_action_rate: float = 0.0,
    random_buy_rate: float = 0.0,
    label_override: str | None = None,
) -> dict[str, Any]:
    return {
        "id": cid,
        "label": label_override or label,
        "family": family,
        "checkpoint": rel(checkpoint),
        "checkpoint_path": str(checkpoint.resolve()),
        "update": update,
        "temperature": float(temperature),
        "random_action_rate": float(random_action_rate),
        "random_buy_rate": float(random_buy_rate),
    }


def discover_run_candidates(
    run_dir: Path,
    models: list[str] | None,
    updates: list[str],
    default_temperature: float,
) -> list[dict[str, Any]]:
    config = load_json(run_dir / "run_config.json") or {}
    participants = {
        str(item.get("name")): item
        for item in config.get("participants", [])
        if isinstance(item, dict) and item.get("name")
    }
    run_tag = short_run_tag(run_dir)
    model_names = models or sorted(p.name for p in (run_dir / "policies").iterdir() if p.is_dir())
    all_updates = updates == ["all"]
    explicit_updates = None if all_updates else {int(value) for value in updates}
    candidates: list[dict[str, Any]] = []
    for model in model_names:
        model_dir = run_dir / "policies" / model
        if not model_dir.is_dir():
            continue
        temperature = float(participants.get(model, {}).get("temperature", default_temperature))
        numeric_updates = sorted(
            int(match.group(1))
            for path in model_dir.glob("ckpt_*.pt")
            if (match := re.search(r"ckpt_(\d+)\.pt$", path.name))
        )
        for update in numeric_updates:
            if explicit_updates is not None and update not in explicit_updates:
                continue
            checkpoint = model_dir / f"ckpt_{update:04d}.pt"
            family_label = MODEL_LABELS.get(model, model)
            candidates.append(
                candidate_from_checkpoint(
                    checkpoint,
                    cid=f"{run_tag}-{model}-u{update:03d}",
                    label=f"{family_label} {run_tag} u{update:03d}",
                    family=model,
                    update=update,
                    temperature=temperature,
                )
            )
    return candidates


def discover_existing_candidates() -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    seen_checkpoints: set[tuple[str, float]] = set()

    # Current elite pool (manifest entries).
    manifest = load_json(MANIFEST_PATH) or {}
    for item in manifest.get("models", []) if isinstance(manifest, dict) else []:
        if not isinstance(item, dict):
            continue
        checkpoint = item.get("checkpoint")
        if not checkpoint:
            continue
        checkpoint_path = (REPO / checkpoint).resolve()
        if not checkpoint_path.exists():
            continue
        key = (str(checkpoint_path), float(item.get("temperature", 1.0)))
        if key in seen_checkpoints:
            continue
        seen_checkpoints.add(key)
        candidates.append(
            candidate_from_checkpoint(
                checkpoint_path,
                cid=str(item.get("id") or f"incumbent-{len(candidates) + 1}"),
                label=str(item.get("label") or item.get("id") or " incumbent"),
                family=str(item.get("family") or "incumbent"),
                update=item.get("update"),
                temperature=float(item.get("temperature", 1.0)),
                random_action_rate=float(item.get("random_action_rate", 0.0)),
                random_buy_rate=float(item.get("random_buy_rate", 0.0)),
            )
        )

    # Original six weight files, kept as legacy incumbent candidates.
    for slot in LEGACY_SLOTS:
        payload = load_json(WEIGHTS_DIR / f"{slot}.json")
        if not payload:
            continue
        source = payload.get("source") or {}
        checkpoint_text = LEGACY_CHECKPOINT_OVERRIDES.get(slot) or source.get("checkpoint")
        if not checkpoint_text:
            continue
        checkpoint_path = Path(checkpoint_text)
        if not checkpoint_path.is_absolute():
            checkpoint_path = (REPO / checkpoint_path).resolve()
        if not checkpoint_path.exists():
            continue
        inference = payload.get("inference") or {}
        temperature = float(inference.get("temperature", 1.0) or 1.0)
        random_action_rate = float(inference.get("random_action_rate", 0.0) or 0.0)
        random_buy_rate = float(inference.get("random_buy_rate", 0.0) or 0.0)
        key = (str(checkpoint_path), temperature, random_action_rate, random_buy_rate)
        if key in seen_checkpoints:
            continue
        seen_checkpoints.add(key)
        candidates.append(
            candidate_from_checkpoint(
                checkpoint_path,
                cid=f"legacy-{slot}",
                label=str(payload.get("label") or slot),
                family=slot,
                update=source.get("update"),
                temperature=temperature,
                random_action_rate=random_action_rate,
                random_buy_rate=random_buy_rate,
            )
        )
    return candidates


def eval_paths(
    candidate: dict[str, Any],
    tag: str,
    out_dir: Path,
    run_dir: Path | None,
) -> tuple[Path, Path]:
    cache = out_dir / "eval" / f"{candidate['id']}-vs-{tag}.json"
    if run_dir is not None and candidate["id"].startswith(short_run_tag(run_dir) + "-"):
        model = str(candidate["family"])
        update = int(candidate["update"])
        reused = run_dir / "eval" / f"{model}-{update:04d}-vs-{tag}.json"
        if reused.exists():
            return reused, cache
    return cache, cache


def run_eval(
    candidate: dict[str, Any],
    opponent: str,
    tag: str,
    out_dir: Path,
    run_dir: Path | None,
    games: int,
    seed: int,
) -> tuple[dict[str, Any], str]:
    primary, cache = eval_paths(candidate, tag, out_dir, run_dir)
    cached = load_json(primary)
    if cached and int(cached.get("games") or 0) == games:
        return cached, rel(primary)
    cache.parent.mkdir(parents=True, exist_ok=True)
    command = [
        PY,
        "sim/eval.py",
        "--model",
        candidate["checkpoint_path"],
        "--opponent",
        opponent,
        "--games",
        str(games),
        "--seed",
        str(seed),
        "--temperature",
        str(candidate["temperature"]),
        "--random-action-rate",
        str(candidate["random_action_rate"]),
        "--random-buy-rate",
        str(candidate["random_buy_rate"]),
        "--combos",
        "sim/combos.json",
        "--combo-explore",
        "0.2",
        "--out",
        str(cache),
    ]
    subprocess.run(command, cwd=REPO, check=True, stdout=subprocess.DEVNULL)
    result = load_json(cache)
    if result is None:
        raise RuntimeError(f"评估未生成结果：{cache}")
    return result, rel(cache)


def existing_gate_results(run_dir: Path | None) -> dict[str, dict[str, Any]]:
    mapping: dict[str, dict[str, Any]] = {}
    roots = [REPO / "sim" / "runs"]
    if run_dir is not None:
        roots = [run_dir, *roots]
    for root in roots:
        if not root.exists():
            continue
        for path in root.glob("**/gate.json"):
            data = load_json(path)
            if not data or not isinstance(data.get("candidate"), str):
                continue
            candidate_path = str(Path(data["candidate"]).resolve())
            data["_gate_path"] = rel(path)
            mapping.setdefault(candidate_path, data)
    return mapping


def run_gate(
    candidate: dict[str, Any],
    out_dir: Path,
    seed: int,
    known_gates: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    known = known_gates.get(candidate["checkpoint_path"])
    if known is not None:
        return known
    gate_dir = out_dir / "gate" / candidate["id"]
    gate_file = gate_dir / "gate.json"
    cached = load_json(gate_file)
    if cached is not None and cached.get("candidate") == candidate["checkpoint_path"]:
        cached["_gate_path"] = rel(gate_file)
        return cached
    gate_dir.mkdir(parents=True, exist_ok=True)
    command = [
        PY,
        "sim/stop_eval.py",
        "gate",
        "--candidate",
        candidate["checkpoint_path"],
        "--random-games",
        "2000",
        "--self-games",
        "1600",
        "--seed",
        str(seed),
        "--temperature",
        str(candidate["temperature"]),
        "--combos",
        "sim/combos.json",
        "--jobs",
        "2",
        "--out-dir",
        str(gate_dir),
    ]
    subprocess.run(command, cwd=REPO, check=True, stdout=subprocess.DEVNULL)
    result = load_json(gate_file)
    if result is None:
        raise RuntimeError(f"质量门未生成结果：{gate_file}")
    result["_gate_path"] = rel(gate_file)
    known_gates[candidate["checkpoint_path"]] = result
    return result


def export_candidate(candidate: dict[str, Any], output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / f"{candidate['id']}.json"
    command = [
        PY,
        "sim/export_weights.py",
        "--checkpoint",
        candidate["checkpoint_path"],
        "--out",
        str(out_path),
        "--id",
        candidate["id"],
        "--label",
        candidate["label"],
        "--description",
        candidate.get("description", ""),
        "--temperature",
        str(candidate["temperature"]),
        "--random-action-rate",
        str(candidate["random_action_rate"]),
        "--random-buy-rate",
        str(candidate["random_buy_rate"]),
    ]
    subprocess.run(command, cwd=REPO, check=True, stdout=subprocess.DEVNULL)
    return out_path


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="按综合得分选出模型池前 N 名并可选导出")
    ap.add_argument("--run", default="", help="本次训练运行目录")
    ap.add_argument("--run-tag", default="", help="覆盖候选 id 中的运行代号")
    ap.add_argument("--models", default="", help="只评估本次运行的指定参与者，逗号分隔；默认全部")
    ap.add_argument("--updates", default="all", help="all 或逗号分隔的 update 列表")
    ap.add_argument("--include-existing", action="store_true", help="同时纳入现有权重与当前池候选")
    ap.add_argument("--top", type=int, default=3)
    ap.add_argument("--games", type=int, default=1000)
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--rule-seed", type=int, default=DEFAULT_RULE_SEED)
    ap.add_argument("--random-seed", type=int, default=DEFAULT_RANDOM_SEED)
    ap.add_argument("--gate-seed", type=int, default=20262506)
    ap.add_argument("--gate-candidates", type=int, default=8)
    ap.add_argument("--gate-penalty", type=float, default=0.05)
    ap.add_argument("--temperature", type=float, default=1.0, help="候选未配置温度时的默认温度")
    ap.add_argument("--out-dir", default="sim/runs/pool-selection")
    ap.add_argument("--apply", action="store_true", help="导出选中模型到 sim/weights/pool 并更新 manifest")
    return ap.parse_args()


def main() -> None:
    args = parse_args()
    out_dir = (REPO / args.out_dir).resolve() if not Path(args.out_dir).is_absolute() else Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    run_dir = None
    if args.run:
        run_dir = (REPO / args.run).resolve() if not Path(args.run).is_absolute() else Path(args.run)
        if not run_dir.is_dir():
            raise SystemExit(f"训练目录不存在：{run_dir}")

    candidates: list[dict[str, Any]] = []
    if run_dir is not None:
        models = [m.strip() for m in args.models.split(",") if m.strip()] or None
        updates = [u.strip() for u in args.updates.split(",") if u.strip()] or ["all"]
        if args.updates == "all":
            updates = ["all"]
        run_candidates = discover_run_candidates(run_dir, models, updates, args.temperature)
        if args.run_tag:
            tag = args.run_tag
            for item in run_candidates:
                old_id = item["id"]
                item["id"] = tag + old_id[old_id.find("-"):]
                if "label" in item and item["label"]:
                    item["label"] = item["label"].replace(short_run_tag(run_dir), tag, 1)
        candidates.extend(run_candidates)
    if args.include_existing:
        candidates.extend(discover_existing_candidates())

    # Deduplicate by id (same candidate id can come from run + manifest).
    unique: dict[str, dict[str, Any]] = {}
    for item in candidates:
        unique.setdefault(item["id"], item)
    candidates = list(unique.values())
    if not candidates:
        raise SystemExit("没有候选模型。")
    print(f"候选 {len(candidates)} 个，评估 {args.games} 局/对手 ...", flush=True)

    tasks: list[tuple[dict[str, Any], str, str, int]] = []
    for item in candidates:
        tasks.append((item, "berserker-rule", "rule", args.rule_seed))
        tasks.append((item, "random", "random", args.random_seed))
    results: dict[tuple[str, str], dict[str, Any]] = {}
    evidence: dict[tuple[str, str], str] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        future_map = {
            pool.submit(run_eval, item, opponent, tag, out_dir, run_dir, args.games, seed): (item["id"], tag)
            for item, opponent, tag, seed in tasks
        }
        for future in concurrent.futures.as_completed(future_map):
            key = future_map[future]
            data, source = future.result()
            results[key] = data
            evidence[key] = source
            print(
                f"  {key[0]:28s} vs {key[1]:6s} score={score_of(data):.4f} ({source})",
                flush=True,
            )

    for item in candidates:
        rule = results[(item["id"], "rule")]
        rnd = results[(item["id"], "random")]
        item["rule_score"] = score_of(rule)
        item["random_score"] = score_of(rnd)
        item["rule_win_rate"] = float(rule.get("win_rate", 0.0))
        item["random_win_rate"] = float(rnd.get("win_rate", 0.0))
        item["combined_score"] = 0.5 * (item["rule_score"] + item["random_score"])
        item["eval_files"] = {
            "rule": evidence[(item["id"], "rule")],
            "random": evidence[(item["id"], "random")],
        }

    raw_ranked = sorted(
        candidates,
        key=lambda item: (-item["combined_score"], -item["rule_score"], item["id"]),
    )

    # Quality gate: reuse every known gate result first, then gate the highest
    # raw-scoring candidates whose gate has not been evaluated yet.
    known_gates = existing_gate_results(run_dir)

    def apply_gate(item: dict[str, Any], gate: dict[str, Any]) -> None:
        item["gate_passed"] = bool(gate.get("quality_gate_passed"))
        item["gate_outcome"] = gate.get("gate_outcome")
        item["gate_file"] = gate.get("_gate_path")
        self_play = gate.get("self_play") or {}
        item["gate_self_play"] = {
            "draw_rate": self_play.get("draw_rate"),
            "hero_spread": self_play.get("hero_score_spread"),
            "dominant_action": self_play.get("dominant_action"),
            "dominant_action_share": self_play.get("dominant_action_share"),
        }
        item["adjusted_score"] = item["combined_score"] - (
            0.0 if item["gate_passed"] else args.gate_penalty
        )

    for item in candidates:
        gate = known_gates.get(item["checkpoint_path"])
        if gate is not None:
            apply_gate(item, gate)

    shortlist = raw_ranked[: max(args.gate_candidates, args.top)]
    for item in shortlist:
        if "adjusted_score" not in item:
            apply_gate(item, run_gate(item, out_dir, args.gate_seed, known_gates))

    for item in candidates:
        if "adjusted_score" not in item:
            item["adjusted_score"] = item["combined_score"] - args.gate_penalty
            item["gate_passed"] = None
            item["gate_outcome"] = "not_evaluated"
            item["gate_file"] = None

    ranked = sorted(
        candidates,
        key=lambda item: (-item["adjusted_score"], -item["combined_score"], -item["rule_score"], item["id"]),
    )
    selected = ranked[: args.top]

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    report = {
        "created_at": timestamp,
        "run": rel(run_dir) if run_dir else None,
        "settings": {
            "games": args.games,
            "rule_seed": args.rule_seed,
            "random_seed": args.random_seed,
            "gate_seed": args.gate_seed,
            "gate_penalty": args.gate_penalty,
            "combined_weights": {"rule": 0.5, "random": 0.5},
            "top": args.top,
        },
        "selected": selected,
        "ranked": ranked,
    }
    report_path = out_dir / f"selection-{timestamp}.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "latest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n排名（综合分，括号内扣质量门罚分后）：", flush=True)
    for index, item in enumerate(ranked, start=1):
        mark = "*" if item in selected else " "
        print(
            f"{mark}{index:2d}. {item['id']:28s} rule={item['rule_score']:.4f} "
            f"random={item['random_score']:.4f} combined={item['combined_score']:.4f} "
            f"gate={item.get('gate_passed')} adjusted={item['adjusted_score']:.4f}",
            flush=True,
        )

    if args.apply:
        POOL_DIR.mkdir(parents=True, exist_ok=True)
        for item in selected:
            item["description"] = (
                f"精英池：{item['label']}；综合分 {item['combined_score']:.1%}"
                f"（对规则 {item['rule_score']:.1%} / 对随机 {item['random_score']:.1%}）"
            )
            export_candidate(item, POOL_DIR)
        previous_manifest = load_json(MANIFEST_PATH) or {}
        previous_specialists = (
            previous_manifest.get("specialists")
            if isinstance(previous_manifest, dict)
            else None
        )
        manifest = {
            "version": 1,
            "updated_at": timestamp,
            "selection": {
                "metric": "0.5 * vs_berserker_rule + 0.5 * vs_random - gate_penalty_if_failed",
                "gate_penalty": args.gate_penalty,
                "games": args.games,
                "rule_seed": args.rule_seed,
                "random_seed": args.random_seed,
                "report": rel(report_path),
            },
            "models": [
                {
                    "id": item["id"],
                    "label": item["label"],
                    "file": f"pool/{item['id']}.json",
                    "checkpoint": item["checkpoint"],
                    "update": item["update"],
                    "family": item["family"],
                    "temperature": item["temperature"],
                    "random_action_rate": item["random_action_rate"],
                    "random_buy_rate": item["random_buy_rate"],
                    "rule_score": item["rule_score"],
                    "random_score": item["random_score"],
                    "combined_score": item["combined_score"],
                    "adjusted_score": item["adjusted_score"],
                    "gate_passed": item["gate_passed"],
                }
                for item in selected
            ],
        }
        if isinstance(previous_specialists, list) and previous_specialists:
            manifest["specialists"] = previous_specialists
        MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n已导出 {len(selected)} 个模型并更新 {rel(MANIFEST_PATH)}", flush=True)


if __name__ == "__main__":
    main()
