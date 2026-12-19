"""HeroBattle 停训评估工具。

支持两个子命令：

1. matrix：对一组检查点运行完整两两对战矩阵，区分
   - 显著克制三循环：A > B、B > C、C > A（三者均需显著）
   - 峰谷回退：相对当前峰值的新高 / 显著回退
   - maximin 最差对局得分
   - 相邻检查点的行动分布差异（总变差距离）

2. gate：按候选检查点 vs n-100/n-200/n-300、参考峰值、随机基线和自身 42 组合
   自对弈计算质量门，给出单个评估门的结论。停训规则要求连续两门确认回退或连续
   多个门无新高，不能只看单组 n+100 对 n 的 50%。
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

REPO_DIR = Path(__file__).resolve().parent.parent
if str(REPO_DIR) not in sys.path:
    sys.path.insert(0, str(REPO_DIR))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")


def checkpoint_update(path: Path) -> int:
    try:
        from sim.ppo_model import load_checkpoint

        _model, payload = load_checkpoint(str(path), map_location="cpu")
        update = payload.get("update")
        if update is not None:
            return int(update)
    except Exception:
        pass
    return int(path.stem.rsplit("_", 1)[-1])


def score_stats(wins: int, losses: int, draws: int, z: float = 1.96) -> dict[str, Any]:
    """把平局记 0.5 分，返回得分率、95% CI 与胜负精确符号检验 p 值。"""
    n = wins + losses + draws
    if n <= 0:
        return {
            "games": 0,
            "wins": 0,
            "losses": 0,
            "draws": 0,
            "score": 0.0,
            "score_ci_95": [0.0, 1.0],
            "sign_test_p": 1.0,
        }
    score = (wins + 0.5 * draws) / n
    if n > 1:
        variance = (
            wins * (1.0 - score) ** 2
            + draws * (0.5 - score) ** 2
            + losses * score**2
        ) / (n - 1)
        half = z * math.sqrt(max(variance, 0.0) / n)
    else:
        half = 0.5
    ci_low = max(0.0, score - half)
    ci_high = min(1.0, score + half)

    decisive = wins + losses
    if decisive <= 0:
        sign_p = 1.0
    else:
        tail_k = min(wins, losses)
        log_denom = decisive * math.log(2.0)
        logs = [
            math.lgamma(decisive + 1.0)
            - math.lgamma(k + 1.0)
            - math.lgamma(decisive - k + 1.0)
            - log_denom
            for k in range(tail_k + 1)
        ]
        max_log = max(logs)
        tail = math.exp(max_log) * sum(math.exp(v - max_log) for v in logs)
        sign_p = min(1.0, 2.0 * tail)

    return {
        "games": n,
        "wins": wins,
        "losses": losses,
        "draws": draws,
        "win_rate": wins / n,
        "draw_rate": draws / n,
        "score": score,
        "score_ci_95": [ci_low, ci_high],
        "sign_test_p": sign_p,
    }


def relation_from_stats(stats: dict[str, Any], alpha: float = 0.05) -> str:
    ci_low, ci_high = stats["score_ci_95"]
    if ci_low > 0.5 and stats["sign_test_p"] < alpha:
        return "a_beats_b"
    if ci_high < 0.5 and stats["sign_test_p"] < alpha:
        return "b_beats_a"
    return "no_significant_difference"


def report_matches(
    report: dict[str, Any],
    *,
    model: Path,
    opponent: Path | str,
    games: int,
    seed: int,
    combos: Path,
    temperature: float,
) -> bool:
    if int(report.get("games", -1)) != games:
        return False
    if "action_distribution" not in report:
        return False
    cfg = report.get("config") or {}
    if int(cfg.get("seed", -1)) != seed:
        return False
    if abs(float(cfg.get("temperature", -1.0)) - temperature) > 1e-9:
        return False
    if str(cfg.get("combos") or "") == "":
        return False
    if Path(str(cfg.get("combos"))).resolve() != combos.resolve():
        return False
    if int(cfg.get("combo_explore", -1)) != 0:
        return False
    try:
        if Path(str(report.get("model"))).resolve() != model.resolve():
            return False
    except OSError:
        return False
    if opponent == "random":
        return report.get("opponent") == "random"
    try:
        return Path(str(report.get("opponent"))).resolve() == Path(opponent).resolve()
    except OSError:
        return False


def run_eval(
    *,
    model: Path,
    opponent: Path | str,
    games: int,
    seed: int,
    combos: Path,
    out: Path,
    temperature: float = 0.35,
    batch: int = 64,
    force: bool = False,
    device: str = "cpu",
) -> dict[str, Any]:
    if out.is_file() and not force:
        try:
            cached = json.loads(out.read_text(encoding="utf-8"))
            if report_matches(
                cached,
                model=model,
                opponent=opponent,
                games=games,
                seed=seed,
                combos=combos,
                temperature=temperature,
            ):
                return cached
        except (OSError, json.JSONDecodeError):
            pass

    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        "-X",
        "utf8",
        str(REPO_DIR / "sim" / "eval.py"),
        "--model",
        str(model),
        "--opponent",
        str(opponent),
        "--games",
        str(games),
        "--batch",
        str(batch),
        "--seed",
        str(seed),
        "--temperature",
        str(temperature),
        "--opponent-temperature",
        str(temperature),
        "--device",
        device,
        "--combos",
        str(combos),
        "--combo-explore",
        "0",
        "--out",
        str(out),
    ]
    env = os.environ.copy()
    env.setdefault("OMP_NUM_THREADS", "1")
    env.setdefault("MKL_NUM_THREADS", "1")
    env.setdefault("OPENBLAS_NUM_THREADS", "1")
    proc = subprocess.run(
        cmd,
        cwd=REPO_DIR,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"eval 失败（{model.name} vs {Path(opponent).name if opponent != 'random' else 'random'}）：\n"
            f"{proc.stderr[-2000:]}"
        )
    return json.loads(out.read_text(encoding="utf-8"))


def classify_relation(
    a: int,
    b: int,
    pair_rows: dict[tuple[int, int], dict[str, Any]],
) -> str:
    """返回 a_beats_b / b_beats_a / no_significant_difference。"""
    if a == b:
        return "no_significant_difference"
    lo, hi = (a, b) if a < b else (b, a)
    row = pair_rows[(lo, hi)]
    rel = row["relation"]
    if lo == a:
        return rel
    if rel == "a_beats_b":
        return "b_beats_a"
    if rel == "b_beats_a":
        return "a_beats_b"
    return rel


def tarjan_scc(nodes: list[int], edges: set[tuple[int, int]]) -> list[list[int]]:
    graph: dict[int, list[int]] = {n: [] for n in nodes}
    for a, b in edges:
        if a in graph and b in graph:
            graph[a].append(b)
    index = 0
    indices: dict[int, int] = {}
    low: dict[int, int] = {}
    stack: list[int] = []
    on_stack: set[int] = set()
    out: list[list[int]] = []

    def strongconnect(v: int) -> None:
        nonlocal index
        indices[v] = low[v] = index
        index += 1
        stack.append(v)
        on_stack.add(v)
        for w in graph[v]:
            if w not in indices:
                strongconnect(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], indices[w])
        if low[v] == indices[v]:
            comp: list[int] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            out.append(sorted(comp))

    for v in sorted(nodes):
        if v not in indices:
            strongconnect(v)
    return out


def action_profile(
    reports_by_update: dict[int, list[tuple[Path, dict[str, Any]]]],
    update: int,
    action_names: list[str],
) -> dict[str, Any] | None:
    counts = [0] * len(action_names)
    seen = False
    for model_path, report in reports_by_update.get(update, []):
        dist = report.get("action_distribution")
        if not dist:
            continue
        if Path(str(report.get("model"))).resolve() == model_path.resolve():
            bucket = dist.get("model")
        else:
            bucket = dist.get("opponent")
        if not bucket:
            continue
        seen = True
        for i, name in enumerate(action_names):
            counts[i] += int(bucket.get("counts", {}).get(name, 0))
    if not seen or sum(counts) == 0:
        return None
    total = sum(counts)
    rates = {name: counts[i] / total for i, name in enumerate(action_names)}
    entropy = -sum(p * math.log(p) for p in rates.values() if p > 0)
    return {
        "total": total,
        "counts": {name: counts[i] for i, name in enumerate(action_names)},
        "rates": rates,
        "entropy": entropy,
        "dominant_share": max(rates.values()),
    }


def total_variation(p: dict[str, float], q: dict[str, float]) -> float:
    keys = set(p) | set(q)
    return 0.5 * sum(abs(p.get(k, 0.0) - q.get(k, 0.0)) for k in keys)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="HeroBattle 停训/循环评估")
    sub = p.add_subparsers(dest="command", required=True)

    pm = sub.add_parser("matrix", help="完整两两对战矩阵、显著循环与峰谷回退分析")
    pm.add_argument("--checkpoints", nargs="+", required=True)
    pm.add_argument("--games", type=int, default=1600)
    pm.add_argument("--seed", type=int, default=20261245)
    pm.add_argument("--temperature", type=float, default=0.35)
    pm.add_argument("--jobs", type=int, default=3)
    pm.add_argument("--combos", default=str(REPO_DIR / "sim" / "combos.json"))
    pm.add_argument("--out-dir", default="")
    pm.add_argument("--force", action="store_true")

    pg = sub.add_parser("gate", help="候选模型质量门与相对基线的单门评估")
    pg.add_argument("--candidate", required=True)
    pg.add_argument("--baselines", nargs="*", default=[])
    pg.add_argument("--reference", default="")
    pg.add_argument("--games", type=int, default=1600)
    pg.add_argument("--random-games", type=int, default=2000)
    pg.add_argument("--self-games", type=int, default=1600)
    pg.add_argument("--seed", type=int, default=20261246)
    pg.add_argument("--temperature", type=float, default=0.35)
    pg.add_argument("--jobs", type=int, default=3)
    pg.add_argument("--combos", default=str(REPO_DIR / "sim" / "combos.json"))
    pg.add_argument("--out-dir", default="")
    pg.add_argument("--min-random-score", type=float, default=0.92)
    pg.add_argument("--max-draw-rate", type=float, default=0.15)
    pg.add_argument("--max-hero-spread", type=float, default=0.20)
    pg.add_argument("--max-dominant-action", type=float, default=0.80)
    pg.add_argument("--force", action="store_true")
    return p.parse_args()


def cmd_matrix(args: argparse.Namespace) -> None:
    combos = Path(args.combos).resolve()
    checkpoints = [Path(p).resolve() for p in args.checkpoints]
    for path in checkpoints:
        if not path.is_file():
            raise SystemExit(f"checkpoint 不存在：{path}")
    by_update: dict[int, Path] = {}
    for path in checkpoints:
        u = checkpoint_update(path)
        if u in by_update:
            raise SystemExit(f"重复的 update={u}：{by_update[u]} 与 {path}")
        by_update[u] = path
    updates = sorted(by_update)
    if len(updates) < 2:
        raise SystemExit("至少需要两个检查点")
    out_dir = (
        Path(args.out_dir).resolve()
        if args.out_dir
        else REPO_DIR / "sim" / "runs" / "stop-eval" / f"matrix-{updates[0]}-{updates[-1]}"
    )
    pair_dir = out_dir / "pairs"
    pair_dir.mkdir(parents=True, exist_ok=True)

    pairs = list(itertools.combinations(updates, 2))
    print(f"矩阵：{len(updates)} 个检查点，{len(pairs)} 组对局，每组 {args.games} 局")

    def work(pair: tuple[int, int]) -> tuple[tuple[int, int], dict[str, Any], Path]:
        a, b = pair
        out = pair_dir / f"{a}_vs_{b}.json"
        report = run_eval(
            model=by_update[a],
            opponent=by_update[b],
            games=args.games,
            seed=args.seed,
            combos=combos,
            out=out,
            temperature=args.temperature,
            force=args.force,
        )
        return pair, report, out

    reports: dict[tuple[int, int], dict[str, Any]] = {}
    report_paths: dict[tuple[int, int], Path] = {}
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        futures = [pool.submit(work, pair) for pair in pairs]
        done = 0
        for fut in as_completed(futures):
            pair, report, out = fut.result()
            reports[pair] = report
            report_paths[pair] = out
            done += 1
            stats = score_stats(report["wins"], report["losses"], report["draws"])
            rel = relation_from_stats(stats)
            print(
                f"[{done:02d}/{len(pairs)}] {pair[0]} vs {pair[1]}: "
                f"score={stats['score']:.1%} "
                f"CI={stats['score_ci_95'][0]:.1%}-{stats['score_ci_95'][1]:.1%} "
                f"p={stats['sign_test_p']:.2g} -> {rel}"
            )

    pair_rows: dict[tuple[int, int], dict[str, Any]] = {}
    significant_edges: set[tuple[int, int]] = set()
    for pair in pairs:
        a, b = pair
        report = reports[pair]
        stats = score_stats(report["wins"], report["losses"], report["draws"])
        rel = relation_from_stats(stats)
        pair_rows[pair] = {
            "a": a,
            "b": b,
            "score_a": stats["score"],
            "score_ci_95": stats["score_ci_95"],
            "sign_test_p": stats["sign_test_p"],
            "wins_a": report["wins"],
            "losses_a": report["losses"],
            "draws": report["draws"],
            "relation": rel,
            "report": str(report_paths[pair]),
        }
        if rel == "a_beats_b":
            significant_edges.add((a, b))
        elif rel == "b_beats_a":
            significant_edges.add((b, a))

    cycles: list[dict[str, Any]] = []
    for i, j, k in itertools.combinations(updates, 3):
        directions = [
            [(i, j), (j, k), (k, i)],
            [(i, k), (k, j), (j, i)],
        ]
        for edges in directions:
            if all(e in significant_edges for e in edges):
                cycles.append(
                    {
                        "updates": [i, j, k],
                        "direction": [f"{a}>{b}" for a, b in edges],
                        "scores": {
                            f"{a}>{b}": next(
                                (r["score_a"] if (a < b) else 1.0 - r["score_a"])
                                for key, r in pair_rows.items()
                                if key == (min(a, b), max(a, b))
                            )
                            for a, b in edges
                        },
                    }
                )

    sccs = [c for c in tarjan_scc(updates, significant_edges) if len(c) > 1]

    adjacent: list[dict[str, Any]] = []
    for a, b in zip(updates, updates[1:]):
        row = pair_rows[(a, b)]
        adjacent.append(
            {
                "from": a,
                "to": b,
                "score_from": row["score_a"],
                "score_ci_95": row["score_ci_95"],
                "sign_test_p": row["sign_test_p"],
                "relation": row["relation"],
            }
        )

    incumbent = updates[0]
    peak_events: list[dict[str, Any]] = []
    for u in updates[1:]:
        rel = classify_relation(incumbent, u, pair_rows)
        if rel == "b_beats_a":
            peak_events.append({"type": "new_peak", "incumbent": u, "beats": incumbent})
            incumbent = u
        elif rel == "a_beats_b":
            row = pair_rows[(min(incumbent, u), max(incumbent, u))]
            score_u = row["score_a"] if u == row["a"] else 1.0 - row["score_a"]
            peak_events.append(
                {
                    "type": "rollback",
                    "incumbent": incumbent,
                    "candidate": u,
                    "candidate_score_vs_incumbent": score_u,
                    "score_ci_95": (
                        [1.0 - row["score_ci_95"][1], 1.0 - row["score_ci_95"][0]]
                        if u == row["b"]
                        else row["score_ci_95"]
                    ),
                }
            )
        else:
            peak_events.append(
                {
                    "type": "no_significant_change",
                    "incumbent": incumbent,
                    "candidate": u,
                }
            )

    scores_matrix: dict[int, dict[int, float]] = {
        u: {u: 0.5} for u in updates
    }
    for pair, row in pair_rows.items():
        a, b = pair
        scores_matrix[a][b] = row["score_a"]
        scores_matrix[b][a] = 1.0 - row["score_a"]

    maximin_rows: list[dict[str, Any]] = []
    for u in updates:
        worst_opp = min((v for v in updates if v != u), key=lambda v: scores_matrix[u][v])
        worst_score = scores_matrix[u][worst_opp]
        pair_row = pair_rows[(min(u, worst_opp), max(u, worst_opp))]
        ci = pair_row["score_ci_95"]
        ci_for_u = ci if u < worst_opp else [1.0 - ci[1], 1.0 - ci[0]]
        maximin_rows.append(
            {
                "update": u,
                "worst_opponent": worst_opp,
                "worst_score": worst_score,
                "worst_score_ci_95": ci_for_u,
                "mean_score": sum(scores_matrix[u][v] for v in updates if v != u)
                / max(1, len(updates) - 1),
            }
        )
    maximin_rows.sort(key=lambda r: (r["worst_score"], r["mean_score"]), reverse=True)

    action_names = ["attack", "skill", "pray", "heal", "block"]
    if pairs:
        sample_dist = (reports[pairs[0]].get("action_distribution") or {}).get("model") or {}
        sample_counts = sample_dist.get("counts") or {}
        if sample_counts:
            action_names = list(sample_counts.keys())
    reports_by_update: dict[int, list[tuple[Path, dict[str, Any]]]] = {
        u: [] for u in updates
    }
    for pair, report in reports.items():
        a, b = pair
        reports_by_update[a].append((by_update[a], report))
        reports_by_update[b].append((by_update[b], report))
    profiles: dict[int, dict[str, Any] | None] = {
        u: action_profile(reports_by_update, u, action_names) for u in updates
    }
    adjacent_tv: list[dict[str, Any]] = []
    for a, b in zip(updates, updates[1:]):
        pa = profiles.get(a)
        pb = profiles.get(b)
        if pa and pb:
            adjacent_tv.append(
                {
                    "from": a,
                    "to": b,
                    "total_variation": total_variation(pa["rates"], pb["rates"]),
                }
            )

    summary = {
        "config": {
            "updates": updates,
            "games_per_pair": args.games,
            "seed": args.seed,
            "combos": str(combos),
            "combo_explore": 0.0,
        },
        "definition": {
            "score": "(wins + 0.5 * draws) / games",
            "significant_win": "score 95% CI lower > 0.5 and exact two-sided sign-test p < 0.05",
            "cycle": "three distinct checkpoints with significant A>B, B>C, C>A",
        },
        "pair_rows": [pair_rows[p] for p in pairs],
        "significant_edges": [f"{a}>{b}" for a, b in sorted(significant_edges)],
        "has_significant_3cycle": bool(cycles),
        "cycles": cycles,
        "strongly_connected_components": sccs,
        "adjacent": adjacent,
        "peak_events": peak_events,
        "incumbent_peak": incumbent,
        "maximin": maximin_rows,
        "action_profiles": profiles,
        "adjacent_action_tv": adjacent_tv,
    }
    summary_path = out_dir / "summary.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    lines = [
        f"# 检查点矩阵 {updates[0]}–{updates[-1]}",
        "",
        f"- 显著三循环：{'有' if cycles else '无'}",
        f"- 强连通分量（大小>1）：{sccs if sccs else '无'}",
        f"- 顺序扫描峰值：{incumbent}",
        "",
        "| 对局 | 得分率 | 95% CI | 符号检验 p | 判定 |",
        "|---|---:|---:|---:|---|",
    ]
    for pair in pairs:
        r = pair_rows[pair]
        lines.append(
            f"| {r['a']} vs {r['b']} | {r['score_a']:.1%} | "
            f"{r['score_ci_95'][0]:.1%}–{r['score_ci_95'][1]:.1%} | "
            f"{r['sign_test_p']:.2g} | {r['relation']} |"
        )
    if cycles:
        lines.extend(["", "## 显著三循环", ""])
        for c in cycles:
            lines.append(f"- {' , '.join(c['direction'])}")
    lines.extend(["", "## 相邻检查点", ""])
    for r in adjacent:
        lines.append(
            f"- {r['from']} vs {r['to']}: {r['score_from']:.1%} "
            f"({r['score_ci_95'][0]:.1%}–{r['score_ci_95'][1]:.1%}), {r['relation']}"
        )
    lines.extend(["", "## 峰值事件", ""])
    for e in peak_events:
        lines.append(f"- {e}")
    lines.extend(["", "## Maximin 排名", ""])
    for r in maximin_rows:
        lines.append(
            f"- {r['update']}: 最差对局 {r['worst_opponent']} {r['worst_score']:.1%}, "
            f"均值 {r['mean_score']:.1%}"
        )
    if adjacent_tv:
        lines.extend(["", "## 相邻行动分布 TV 距离", ""])
        for r in adjacent_tv:
            lines.append(f"- {r['from']}→{r['to']}: {r['total_variation']:.3f}")
    md_path = out_dir / "summary.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\nwrote {summary_path}")
    print(f"wrote {md_path}")


def cmd_gate(args: argparse.Namespace) -> None:
    combos = Path(args.combos).resolve()
    candidate = Path(args.candidate).resolve()
    update = checkpoint_update(candidate)
    baseline_paths = [Path(p).resolve() for p in args.baselines]
    reference = Path(args.reference).resolve() if args.reference else None
    out_dir = (
        Path(args.out_dir).resolve()
        if args.out_dir
        else REPO_DIR / "sim" / "runs" / "stop-eval" / f"gate-{update}"
    )
    out_dir.mkdir(parents=True, exist_ok=True)

    tasks: list[tuple[str, Path | str, int, Path]] = []
    for bp in baseline_paths:
        bu = checkpoint_update(bp)
        tasks.append(
            (
                f"baseline_{bu}",
                bp,
                args.games,
                out_dir / f"vs_baseline_{bu}.json",
            )
        )
    if reference is not None:
        ref_u = checkpoint_update(reference)
        tasks.append(
            (
                f"reference_{ref_u}",
                reference,
                args.games,
                out_dir / f"vs_reference_{ref_u}.json",
            )
        )
    tasks.append(("random", "random", args.random_games, out_dir / "vs_random.json"))
    tasks.append(
        ("self", candidate, args.self_games, out_dir / "vs_self.json")
    )

    def work(task: tuple[str, Path | str, int, Path]) -> tuple[str, dict[str, Any]]:
        label, opponent, games, out = task
        report = run_eval(
            model=candidate,
            opponent=opponent,
            games=games,
            seed=args.seed,
            combos=combos,
            out=out,
            temperature=args.temperature,
            force=args.force,
        )
        return label, report

    reports: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        futures = [pool.submit(work, t) for t in tasks]
        for fut in as_completed(futures):
            label, report = fut.result()
            reports[label] = report

    baseline_gates: dict[str, Any] = {}
    for bp in baseline_paths:
        bu = checkpoint_update(bp)
        stats = score_stats(
            reports[f"baseline_{bu}"]["wins"],
            reports[f"baseline_{bu}"]["losses"],
            reports[f"baseline_{bu}"]["draws"],
        )
        stats["relation"] = relation_from_stats(stats)
        baseline_gates[str(bu)] = stats

    reference_stats: dict[str, Any] | None = None
    if reference is not None:
        ref_u = checkpoint_update(reference)
        r = reports[f"reference_{ref_u}"]
        reference_stats = score_stats(r["wins"], r["losses"], r["draws"])
        reference_stats["update"] = ref_u
        reference_stats["relation"] = relation_from_stats(reference_stats)

    random_report = reports["random"]
    random_stats = score_stats(
        random_report["wins"], random_report["losses"], random_report["draws"]
    )
    self_report = reports["self"]
    self_stats = score_stats(
        self_report["wins"], self_report["losses"], self_report["draws"]
    )
    hero_scores = {
        name: float(v.get("score", v.get("win_rate", 0.0)))
        for name, v in (self_report.get("hero_coverage") or {}).items()
        if int(v.get("games", 0)) > 0
    }
    hero_min = min(hero_scores.values()) if hero_scores else 0.0
    hero_max = max(hero_scores.values()) if hero_scores else 0.0
    hero_spread = hero_max - hero_min
    model_dist = (self_report.get("action_distribution") or {}).get("model") or {}
    action_rates = model_dist.get("rates") or {}
    dominant_action = max(action_rates, key=action_rates.get) if action_rates else ""
    dominant_share = float(action_rates.get(dominant_action, 0.0))

    checks = {
        "random_floor_ok": random_stats["score"] >= args.min_random_score,
        "draw_rate_ok": self_stats["draw_rate"] <= args.max_draw_rate,
        "hero_spread_ok": hero_spread <= args.max_hero_spread,
        "action_not_collapsed": dominant_share <= args.max_dominant_action,
    }
    quality_ok = all(checks.values())
    ref_relation = reference_stats["relation"] if reference_stats else None
    if not quality_ok:
        outcome = "fail_quality_gate"
    elif ref_relation == "b_beats_a":
        outcome = "regressed_vs_reference"
    elif ref_relation == "a_beats_b":
        outcome = "improved_over_reference"
    else:
        outcome = "no_significant_change_vs_reference"

    result = {
        "candidate": str(candidate),
        "update": update,
        "config": {
            "games": args.games,
            "random_games": args.random_games,
            "self_games": args.self_games,
            "seed": args.seed,
            "combos": str(combos),
            "thresholds": {
                "min_random_score": args.min_random_score,
                "max_draw_rate": args.max_draw_rate,
                "max_hero_spread": args.max_hero_spread,
                "max_dominant_action": args.max_dominant_action,
            },
        },
        "baselines": baseline_gates,
        "reference": reference_stats,
        "random": random_stats,
        "self_play": {
            **self_stats,
            "hero_scores": hero_scores,
            "hero_min_score": hero_min,
            "hero_max_score": hero_max,
            "hero_score_spread": hero_spread,
            "dominant_action": dominant_action,
            "dominant_action_share": dominant_share,
        },
        "checks": checks,
        "quality_gate_passed": quality_ok,
        "gate_outcome": outcome,
    }
    out_path = out_dir / "gate.json"
    out_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    print(f"候选 {update}：quality={'PASS' if quality_ok else 'FAIL'} outcome={outcome}")
    if reference_stats:
        ci = reference_stats["score_ci_95"]
        print(
            f"  vs 参考 {reference_stats['update']}: {reference_stats['score']:.1%} "
            f"(CI {ci[0]:.1%}-{ci[1]:.1%}, p={reference_stats['sign_test_p']:.2g})"
        )
    for bu, s in baseline_gates.items():
        ci = s["score_ci_95"]
        print(
            f"  vs 基线 {bu}: {s['score']:.1%} "
            f"(CI {ci[0]:.1%}-{ci[1]:.1%}, p={s['sign_test_p']:.2g}) {s['relation']}"
        )
    ci = random_stats["score_ci_95"]
    print(f"  vs random: {random_stats['score']:.1%} (CI {ci[0]:.1%}-{ci[1]:.1%})")
    print(
        f"  self: draw={self_stats['draw_rate']:.1%}, hero_spread={hero_spread:.1%}, "
        f"dominant_action={dominant_action or '-'} {dominant_share:.1%}"
    )
    print(f"  checks: {checks}")
    print(f"wrote {out_path}")


def main() -> None:
    args = parse_args()
    if args.command == "matrix":
        cmd_matrix(args)
    elif args.command == "gate":
        cmd_gate(args)
    else:
        raise SystemExit(f"未知命令：{args.command}")


if __name__ == "__main__":
    main()
