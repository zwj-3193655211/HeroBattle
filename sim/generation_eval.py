"""按代际基线评估：候选模型分别对战 n-100、n-200、n-300 等固定检查点。"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_DIR = Path(__file__).resolve().parent.parent
if str(REPO_DIR) not in sys.path:
    sys.path.insert(0, str(REPO_DIR))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="按 n-100 / n-200 / n-300 基线评估候选模型")
    p.add_argument("--model", required=True, help="候选 checkpoint")
    p.add_argument(
        "--baseline-dir",
        default=str(REPO_DIR / "sim" / "baselines"),
        help="固定代际基线目录，文件名应为 ckpt_XXXX.pt",
    )
    p.add_argument("--lags", type=int, nargs="+", default=[100, 200, 300])
    p.add_argument("--games", type=int, default=1600)
    p.add_argument("--batch", type=int, default=64)
    p.add_argument("--temperature", type=float, default=0.35)
    p.add_argument("--opponent-temperature", type=float, default=0.35)
    p.add_argument("--combos", default=str(REPO_DIR / "sim" / "combos.json"))
    p.add_argument("--combo-explore", type=float, default=0.0)
    p.add_argument("--seed", type=int, default=20261217)
    p.add_argument("--device", choices=["auto", "cpu", "cuda"], default="cpu")
    p.add_argument("--out-dir", default="")
    return p.parse_args()


def checkpoint_update(path: Path) -> int:
    from sim.ppo_model import load_checkpoint

    _model, payload = load_checkpoint(str(path), map_location="cpu")
    update = payload.get("update")
    if update is None:
        return int(path.stem.rsplit("_", 1)[-1])
    return int(update)


def main() -> None:
    args = parse_args()
    model = Path(args.model).resolve()
    if not model.is_file():
        raise SystemExit(f"候选 checkpoint 不存在：{model}")

    candidate_update = checkpoint_update(model)
    baseline_dir = Path(args.baseline_dir).resolve()
    out_dir = (
        Path(args.out_dir).resolve()
        if args.out_dir
        else model.parent / "baseline-eval" / f"ckpt_{candidate_update:04d}"
    )
    out_dir.mkdir(parents=True, exist_ok=True)

    results: list[dict[str, Any]] = []
    missing: list[str] = []
    for lag in args.lags:
        if lag <= 0:
            raise SystemExit(f"lag 必须大于 0：{lag}")
        baseline_update = candidate_update - lag
        baseline = baseline_dir / f"ckpt_{baseline_update:04d}.pt"
        if not baseline.is_file():
            missing.append(str(baseline))
            continue

        report_path = out_dir / f"vs_{baseline_update:04d}.json"
        cmd = [
            sys.executable,
            "-X",
            "utf8",
            str(REPO_DIR / "sim" / "eval.py"),
            "--model",
            str(model),
            "--opponent",
            str(baseline),
            "--games",
            str(args.games),
            "--batch",
            str(args.batch),
            "--temperature",
            str(args.temperature),
            "--opponent-temperature",
            str(args.opponent_temperature),
            "--seed",
            str(args.seed),
            "--device",
            args.device,
            "--out",
            str(report_path),
        ]
        if args.combos:
            cmd.extend(
                [
                    "--combos",
                    str(Path(args.combos).resolve()),
                    "--combo-explore",
                    str(args.combo_explore),
                ]
            )
        subprocess.run(
            cmd,
            cwd=REPO_DIR,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        report = json.loads(report_path.read_text(encoding="utf-8"))
        results.append(
            {
                "lag": lag,
                "opponent_update": baseline_update,
                "opponent": str(baseline),
                "games": report["games"],
                "wins": report["wins"],
                "losses": report["losses"],
                "draws": report["draws"],
                "win_rate": report["win_rate"],
                "score": report["score"],
                "wilson_95": report["wilson_95"],
                "mean_rounds": report["mean_rounds"],
                "report": str(report_path),
            }
        )

    summary = {
        "model": str(model),
        "update": candidate_update,
        "lags": args.lags,
        "games_per_baseline": args.games,
        "seed": args.seed,
        "combos": str(Path(args.combos).resolve()) if args.combos else None,
        "combo_explore": args.combo_explore,
        "results": results,
        "missing": missing,
    }
    summary_path = out_dir / "summary.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    for row in results:
        ci = row["wilson_95"]
        print(
            f"{candidate_update} vs {row['opponent_update']} (-{row['lag']}): "
            f"score={row['score']:.1%} "
            f"(W{row['wins']}/L{row['losses']}/D{row['draws']}, "
            f"Wilson {ci[0]:.1%}-{ci[1]:.1%}, rounds={row['mean_rounds']:.2f})"
        )
    for path in missing:
        print(f"missing baseline: {path}")
    print(f"wrote {summary_path}")
    if not results:
        raise SystemExit("没有找到任何可用的代际基线")


if __name__ == "__main__":
    main()
