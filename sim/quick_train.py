"""HeroBattle 一键训练脚本。

流程：
  1. 从当前随机池（sim/weights/pool/manifest.json）选择主角模型与其已有检查点；
  2. 选择随机池内的其他模型作为冻结陪练（只训练主角模型）；
  3. 可选配置动作强化（动作奖励强化：动作“成功”时加训练奖励 / 动作预期训练：
     把某动作的平均出现概率拉向目标值），不选则直接回车进行普通训练；
  4. 训练指定局数（默认 2000 局，对手只在所选陪练中均匀抽取）；
  5. 产出新检查点、训练报告（对阵各陪练胜率 / 狂战士规则模型 berserker-rule 基线 / 镜像与新旧自我博弈胜率 /
     出招概率 / 平均每局购买各装备件数）；
  6. 询问是否将新检查点纳入当前人机对战随机池：专精只替换同英雄专精（每位英雄 1 个专精槽）；通用模型共 4 个槽位（3 个系列各 1 个保底 + 1 个浮动位）。满 4 槽后通用新模型需先打「满槽资格赛」：守擂模型是旧通用模型（不要求同系列，只要替换后该系列仍至少留 1 个），默认取强度分最弱的末位、也可自行选择或 `--qualifier-opponent` 指定；默认 1000 局（`--qualifier-games`），得分率 > 0.5 才占槽，落败则权重归档 `_retired/`、池子不变；`--retire` 显式指定替换或 `--qualifier-games 0` 可跳过资格赛；各系列都只有 1 个时池子允许超过上限；
  7. 交互模式下不退出脚本：可继续以新检查点再训一轮 / 重新选择 / 查看报告 / 退出。

用法：
  python sim/quick_train.py
  python sim/quick_train.py --protagonist tactician-v31-u1170 --sparring all --games 2000 --no-promote --yes
  python sim/quick_train.py --protagonist latest --sparring all --action-target "3,5%;4,3%" --no-promote --yes
"""

from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

REPO_DIR = Path(__file__).resolve().parent.parent
if str(REPO_DIR) not in sys.path:
    sys.path.insert(0, str(REPO_DIR))

from sim.action_shaping import (
    ACTION_LABELS,
    ACTION_NAMES,
    ACTION_SUCCESS_RULES,
    ACTION_TARGET_RULES,
    format_action_bonus as format_action_bonus_spec,
    format_action_bonus_text,
    format_action_target as format_action_target_spec,
    format_action_target_text,
    is_action_spec,
    parse_action_bonus,
    parse_action_target,
    parse_probability_value,
    resolve_action_targets,
)

POOL_DIR = REPO_DIR / "sim" / "weights" / "pool"
MANIFEST_PATH = POOL_DIR / "manifest.json"
COMBOS_PATH = REPO_DIR / "sim" / "combos.json"

HERO_SLUGS = {
    "圣骑士": "paladin",
    "游侠": "ranger",
    "法师": "mage",
    "狂战士": "berserker",
    "牧师": "priest",
    "刺客": "assassin",
    "战士": "warrior",
}
SLUG_TO_HERO = {slug: hero for hero, slug in HERO_SLUGS.items()}

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")


# ─────────────────────────── 路径 / 随机池读取 ───────────────────────────


def rel_path(path: str | Path, repo_dir: Path = REPO_DIR) -> str:
    try:
        return Path(path).resolve().relative_to(Path(repo_dir).resolve()).as_posix()
    except ValueError:
        return str(Path(path))


def resolve_path(value: str | Path, repo_dir: Path = REPO_DIR) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = Path(repo_dir) / path
    return path.resolve()


def strip_update_suffix(model_id: str) -> str:
    return re.sub(r"-u\d+$", "", model_id)


def load_manifest(manifest_path: Path = MANIFEST_PATH) -> dict[str, Any]:
    return json.loads(Path(manifest_path).read_text(encoding="utf-8"))


def pool_entries_from_manifest(
    manifest: dict[str, Any],
    repo_dir: Path = REPO_DIR,
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for group in ("models", "specialists"):
        for item in manifest.get(group) or []:
            entry = dict(item)
            entry["group"] = group
            raw_checkpoint = entry.get("checkpoint") or ""
            entry["checkpoint_path"] = (
                resolve_path(raw_checkpoint, repo_dir) if raw_checkpoint else None
            )
            entry["checkpoint_exists"] = bool(
                entry["checkpoint_path"] and entry["checkpoint_path"].exists()
            )
            entries.append(entry)
    return entries


def load_pool_entries(repo_dir: Path = REPO_DIR) -> list[dict[str, Any]]:
    return pool_entries_from_manifest(load_manifest(Path(repo_dir) / "sim/weights/pool/manifest.json"), repo_dir)


def recent_quick_runs(repo_dir: Path = REPO_DIR, limit: int = 5) -> list[tuple[Path, Path]]:
    """返回最近的一键训练产物列表 [(run_dir, latest.pt)]，按修改时间倒序。"""
    root = Path(repo_dir) / "sim" / "runs"
    if not root.exists():
        return []
    found: list[tuple[float, Path, Path]] = []
    for run_dir in root.glob("quick-*"):
        if not run_dir.is_dir():
            continue
        checkpoint = run_dir / "latest.pt"
        if not checkpoint.exists():
            checkpoints = sorted(run_dir.glob("ckpt_*.pt"))
            if not checkpoints:
                continue
            checkpoint = checkpoints[-1]
        found.append((checkpoint.stat().st_mtime, run_dir, checkpoint))
    found.sort(key=lambda item: item[0], reverse=True)
    return [(run_dir, checkpoint) for _, run_dir, checkpoint in found[:limit]]


def latest_quick_checkpoint(repo_dir: Path = REPO_DIR) -> Path | None:
    recent = recent_quick_runs(repo_dir, limit=1)
    return recent[0][1] if recent else None


_RECENT_SELECTION_RE = re.compile(r"^(?:latest|last|最近|最新)\s*#?\s*(\d*)$", re.IGNORECASE)


def is_recent_selection(token: str) -> bool:
    return _RECENT_SELECTION_RE.match(str(token or "").strip()) is not None


def resolve_recent_checkpoint(token: str, repo_dir: Path = REPO_DIR) -> Path | None:
    """解析 latest / latest2 / latest#2 / 最近#2 为最近第 N 个一键训练检查点。"""
    match = _RECENT_SELECTION_RE.match(str(token or "").strip())
    if match is None:
        return None
    index = int(match.group(1)) if match.group(1) else 1
    if index < 1:
        raise ValueError("最近产物的编号必须从 1 开始（latest 即 latest1 / 最近#1）")
    recent = recent_quick_runs(repo_dir, limit=index)
    if index > len(recent):
        raise ValueError(
            f"只找到 {len(recent)} 个最近的一键训练产物，无法选择 latest{index}"
        )
    return recent[index - 1][1]


def infer_family_from_id(base_id: str) -> str:
    if base_id.startswith("moe"):
        return "moe"
    if base_id.startswith("tactician"):
        return "tactician"
    if base_id.startswith("research"):
        return "research"
    if base_id.startswith("specialist"):
        return "specialist"
    return "quick"


# ─────────────────────────── 模型信息推断 ───────────────────────────


def infer_model_profile(
    entry: dict[str, Any] | None,
    checkpoint_path: str | Path,
    repo_dir: Path = REPO_DIR,
) -> dict[str, Any]:
    """读取 checkpoint 结构并补齐专精英雄 / MoE / 隐藏层等训练参数。"""
    from sim.ppo_model import load_checkpoint

    checkpoint_path = resolve_path(checkpoint_path, repo_dir)
    if not checkpoint_path.exists():
        raise FileNotFoundError(f"checkpoint 不存在：{checkpoint_path}")
    _, payload = load_checkpoint(checkpoint_path, map_location="cpu")
    config = payload.get("config") or {}
    hidden_sizes = [int(x) for x in (config.get("hidden_sizes") or [128, 128])]
    moe = config.get("arch") == "moe"
    expert_hidden = int(config.get("expert_hidden", 32))
    update = int(payload.get("update", 0))

    specialist_hero = ""
    if entry:
        specialist_hero = str(entry.get("specialist_hero") or "")
    run_config_path = checkpoint_path.parent / "run_config.json"
    run_args: dict[str, Any] = {}
    if run_config_path.exists():
        try:
            run_args = dict(
                (json.loads(run_config_path.read_text(encoding="utf-8")).get("args") or {})
            )
        except (OSError, json.JSONDecodeError):
            run_args = {}
    if not specialist_hero:
        specialist_hero = str(run_args.get("specialist_hero") or "")

    # 非池内路径（例如上一次一键训练产出的 ckpt）：沿 run_config.resume 追溯池内来源，
    # 以便续训后纳池仍沿用原模型的 base_id / label / family。
    lineage_entry: dict[str, Any] | None = None
    if entry is None:
        resume_value = str(run_args.get("resume") or "").strip()
        if resume_value:
            resume_path = resolve_path(resume_value, repo_dir)
            for candidate in load_pool_entries(repo_dir):
                cand_path = candidate.get("checkpoint_path")
                if cand_path and Path(cand_path).resolve() == resume_path:
                    lineage_entry = candidate
                    break
        if lineage_entry is None:
            report_path = checkpoint_path.parent / "report.json"
            if report_path.exists():
                try:
                    protagonist = (
                        json.loads(report_path.read_text(encoding="utf-8")).get(
                            "protagonist"
                        )
                        or {}
                    )
                    pid = str(protagonist.get("id") or "")
                    if pid:
                        lineage_entry = {
                            "id": pid,
                            "label": re.sub(r"-u\d+$", "", pid),
                            "family": infer_family_from_id(strip_update_suffix(pid)),
                            "specialist_hero": str(protagonist.get("specialist_hero") or ""),
                        }
                except (OSError, json.JSONDecodeError):
                    lineage_entry = None
    if lineage_entry is not None and entry is None:
        if not specialist_hero:
            specialist_hero = str(lineage_entry.get("specialist_hero") or "")

    if not specialist_hero:
        for name in (
            str(entry.get("id") or "") if entry else "",
            str(lineage_entry.get("id") or "") if lineage_entry else "",
            checkpoint_path.parent.name,
            checkpoint_path.stem,
        ):
            match = re.search(r"specialist-([a-z]+)", name or "")
            if match and match.group(1) in SLUG_TO_HERO:
                specialist_hero = SLUG_TO_HERO[match.group(1)]
                break

    if entry:
        model_id = str(entry.get("id") or checkpoint_path.stem)
        base_id = strip_update_suffix(model_id)
        label = str(entry.get("label") or model_id)
        family = str(entry.get("family") or "quick")
    elif lineage_entry is not None:
        lineage_id = str(lineage_entry.get("id") or checkpoint_path.stem)
        base_id = strip_update_suffix(lineage_id)
        label = str(lineage_entry.get("label") or base_id)
        family = str(
            lineage_entry.get("family") or infer_family_from_id(base_id)
        )
        model_id = f"{base_id}-u{update}"
    else:
        raw_base = checkpoint_path.parent.name or checkpoint_path.stem
        if raw_base in ("runs", "sim", "quick-train"):
            raw_base = checkpoint_path.stem
        base_id = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "-", raw_base).strip("-") or "model"
        model_id = f"{base_id}-u{update}" if update else base_id
        label = base_id
        family = infer_family_from_id(base_id)

    return {
        "entry": entry,
        "id": model_id,
        "base_id": base_id,
        "label": label,
        "family": family,
        "checkpoint_path": checkpoint_path,
        "update": update,
        "hidden_sizes": hidden_sizes,
        "moe": moe,
        "expert_hidden": expert_hidden,
        "specialist_hero": specialist_hero,
        "family_label": "MoE" if moe else ("专精" if specialist_hero else "通用"),
    }


# ─────────────────────────── 动作强化配置 ───────────────────────────
#
# config 结构：
#   action_bonus: {动作名: 奖励}，训练期动作“成功”时额外加奖励（不改游戏规则）
#   action_target: {动作名: 目标概率(0..1)}，训练期把该动作平均出现概率拉向目标值
#   action_target_coef: 动作预期辅助损失系数
# 兼容旧参数 --pray-bonus（等价 --action-bonus pray=X）与
# --pray-target / --pray-target-coef（等价 --action-target pray=X / --action-target-coef）。


def action_config_from_args(args: argparse.Namespace) -> dict[str, Any]:
    """从命令行参数读取动作强化（奖励强化 / 预期训练）配置。"""
    raw_spec = str(getattr(args, "action_bonus", "") or "")
    try:
        bonuses = parse_action_bonus(raw_spec)
    except ValueError as exc:
        raise SystemExit(str(exc))
    legacy_pray = float(getattr(args, "pray_bonus", 0.0) or 0.0)
    if legacy_pray != 0.0:
        merged = float(bonuses.get("pray", 0.0)) + legacy_pray
        if merged == 0.0:
            bonuses.pop("pray", None)
        else:
            bonuses["pray"] = merged
    try:
        targets = parse_action_target(str(getattr(args, "action_target", "") or ""))
    except ValueError as exc:
        raise SystemExit(str(exc))
    legacy_target = float(getattr(args, "pray_target", 0.0) or 0.0)
    if not 0.0 <= legacy_target <= 1.0:
        raise SystemExit("--pray-target 应在 0..1 之间")
    if legacy_target > 0.0:
        targets["pray"] = legacy_target
    coef_raw = getattr(args, "action_target_coef", None)
    if coef_raw is None:
        coef_raw = getattr(args, "pray_target_coef", None)
    coef = 1.0 if coef_raw is None else float(coef_raw)
    if targets and coef <= 0.0:
        raise SystemExit("启用 --action-target 时 --action-target-coef 必须大于 0")
    return {
        "action_bonus": bonuses,
        "action_target": targets,
        "action_target_coef": coef,
    }


def apply_action_config(
    args: argparse.Namespace, config: dict[str, Any]
) -> dict[str, Any]:
    """把配置规范化并写回 args，返回规范化后的配置。"""
    raw_bonus = config.get("action_bonus") or {}
    bonuses: dict[str, float] = {}
    for action in ACTION_NAMES:
        value = float(raw_bonus.get(action, 0.0) or 0.0)
        if value != 0.0:
            bonuses[action] = value
    raw_target = config.get("action_target") or {}
    targets: dict[str, float] = {}
    for action in ACTION_NAMES:
        if action not in raw_target or raw_target[action] is None:
            continue
        value = float(raw_target[action])
        if not 0.0 <= value <= 1.0:
            raise SystemExit(f"动作预期概率应在 0..1 之间：{action}={value}")
        targets[action] = value
    coef = float(config.get("action_target_coef", 1.0) or 1.0)
    if targets and coef <= 0.0:
        raise SystemExit("动作预期辅助损失系数必须大于 0")
    normalized: dict[str, Any] = {
        "action_bonus": bonuses,
        "action_target": targets,
        "action_target_coef": coef,
    }
    args.action_bonus = format_action_bonus_spec(bonuses)
    args.pray_bonus = 0.0
    args.action_target = format_action_target_spec(targets)
    args.action_target_coef = coef
    args.pray_target = 0.0
    args.pray_target_coef = coef
    return normalized


def has_action_shaping(config: dict[str, Any]) -> bool:
    return bool(config.get("action_bonus") or config.get("action_target"))


def describe_action_shaping(config: dict[str, Any]) -> str:
    parts: list[str] = []
    bonuses = config.get("action_bonus") or {}
    if bonuses:
        parts.append(f"动作奖励强化：{format_action_bonus_text(bonuses)}（仅训练期）")
    targets = config.get("action_target") or {}
    if targets:
        parts.append(
            f"动作预期训练：{format_action_target_text(targets)}"
            f"（辅助损失系数 {config.get('action_target_coef', 1.0)}，仅训练期）"
        )
    return "；".join(parts) if parts else "无"


# ─────────────────────────── 训练命令 ───────────────────────────


def build_resume_command(checkpoint: str, args: argparse.Namespace) -> str:
    parts = [f"python sim/quick_train.py --protagonist {checkpoint}", "--sparring all"]
    bonus_spec = str(getattr(args, "action_bonus", "") or "")
    if bonus_spec:
        parts.append(f"--action-bonus {bonus_spec}")
    elif float(getattr(args, "pray_bonus", 0.0) or 0.0) != 0.0:
        parts.append(f"--pray-bonus {args.pray_bonus}")
    target_spec = str(getattr(args, "action_target", "") or "")
    if target_spec:
        parts.append(
            f"--action-target {target_spec}"
            f" --action-target-coef {getattr(args, 'action_target_coef', 1.0)}"
        )
    return " ".join(parts)


def build_train_command(
    profile: dict[str, Any],
    sparring: list[dict[str, Any]],
    out_dir: Path,
    args: argparse.Namespace,
    repo_dir: Path = REPO_DIR,
) -> list[str]:
    if not sparring:
        raise ValueError("至少需要选择一个陪练模型")
    if args.games <= 0:
        raise ValueError("--games 必须大于 0")
    if args.envs <= 0 or args.horizon <= 0:
        raise ValueError("--envs 与 --horizon 必须大于 0")
    minibatch = 512 if max(profile["hidden_sizes"]) >= 256 else 256
    combos_path = Path(repo_dir) / "sim" / "combos.json"
    cmd: list[str] = [
        sys.executable,
        str(Path(repo_dir) / "sim" / "train_ppo.py"),
        "--resume",
        str(profile["checkpoint_path"]),
        "--anchors",
        *[str(item["checkpoint_path"]) for item in sparring],
        "--anchor-prob",
        "1.0",
        "--random-prob",
        "0.0",
        "--teacher-prob",
        "0.0",
        "--berserker-rule-prob",
        "0.0",
        "--snapshot-every",
        "0",
        "--pool-size",
        "0",
        "--save-every",
        "0",
        "--updates",
        str(int(getattr(args, "max_updates", 1000))),
        "--target-games",
        str(int(args.games)),
        "--envs",
        str(int(args.envs)),
        "--horizon",
        str(int(args.horizon)),
        "--epochs",
        "4",
        "--minibatch",
        str(minibatch),
        "--hidden",
        *[str(h) for h in profile["hidden_sizes"]],
        "--lr",
        str(args.lr),
        "--seed",
        str(args.seed),
        "--device",
        args.device,
        "--out",
        str(out_dir),
    ]
    if profile["moe"]:
        cmd += ["--moe", "--moe-expert-hidden", str(profile["expert_hidden"])]
    if profile["specialist_hero"]:
        cmd += ["--specialist-hero", profile["specialist_hero"]]
    # 陪练若是专精模型，训练时也绑定到它的专精英雄（否则只是随机英雄的冻结网络）
    anchor_heroes = [
        str(item.get("specialist_hero") or "") or "random" for item in sparring
    ]
    if any(hero != "random" for hero in anchor_heroes):
        cmd += ["--anchor-heroes", *anchor_heroes]
    action_bonus_spec = str(getattr(args, "action_bonus", "") or "")
    if action_bonus_spec:
        cmd += ["--action-bonus", action_bonus_spec]
    elif float(getattr(args, "pray_bonus", 0.0) or 0.0) != 0.0:
        cmd += ["--pray-bonus", str(args.pray_bonus)]
    action_target_spec = str(getattr(args, "action_target", "") or "")
    if action_target_spec:
        cmd += [
            "--action-target",
            action_target_spec,
            "--action-target-coef",
            str(getattr(args, "action_target_coef", 1.0)),
        ]
    if combos_path.exists():
        cmd += ["--combos", rel_path(combos_path, repo_dir), "--combo-explore", "0.2"]
    return cmd


def run_streaming(cmd: list[str], cwd: Path) -> None:
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            print(line, end="", flush=True)
    finally:
        proc.stdout.close()
    rc = proc.wait()
    if rc != 0:
        raise SystemExit(f"训练进程退出码 {rc}，请检查上方日志")


# ─────────────────────────── 评估 ───────────────────────────


RULE_OPPONENT_ID = "berserker-rule"
RULE_OPPONENT_LABEL = "狂战士规则"


def opponent_is_rule(opponent: dict[str, Any]) -> bool:
    """是否为内置规则模型对手（无 checkpoint / 权重文件，只按规则脚本出招）。"""
    return bool(opponent.get("rule") or opponent.get("opponent_kind") == "rule")


def make_rule_opponent() -> dict[str, Any]:
    """评估用的狂战士规则基线对手（与线上人机随机池追加的 berserker-rule 同一份规则）。"""
    return {
        "id": RULE_OPPONENT_ID,
        "label": RULE_OPPONENT_LABEL,
        "rule": True,
        "opponent_kind": "rule",
        "rule_id": RULE_OPPONENT_ID,
    }


def resolve_rule_eval_games(args: argparse.Namespace) -> int:
    """规则基线评估局数：-1（默认）= 同 --eval-games；0 = 关闭；>0 = 指定局数。"""
    raw = getattr(args, "rule_eval_games", -1)
    requested = -1 if raw is None else int(raw)
    if requested == -1:
        return int(args.eval_games)
    return max(0, int(requested))


def evaluate_match(
    profile: dict[str, Any],
    opponent: dict[str, Any],
    model_checkpoint: str | Path,
    out_json: str | Path,
    *,
    games: int,
    seed: int,
    repo_dir: Path = REPO_DIR,
    device: str = "cpu",
    combos_path: Path | None = None,
) -> dict[str, Any]:
    if games <= 0:
        raise ValueError("评估局数必须大于 0")
    combos_path = combos_path or (Path(repo_dir) / "sim" / "combos.json")
    rule_opponent = opponent_is_rule(opponent)
    opponent_arg = (
        str(opponent.get("rule_id") or opponent.get("id") or RULE_OPPONENT_ID)
        if rule_opponent
        else str(opponent["checkpoint_path"])
    )
    cmd = [
        sys.executable,
        str(Path(repo_dir) / "sim" / "eval.py"),
        "--model",
        str(model_checkpoint),
        "--opponent",
        opponent_arg,
        "--games",
        str(int(games)),
        "--seed",
        str(int(seed)),
        "--device",
        device,
        "--temperature",
        "1.0",
        "--opponent-temperature",
        "1.0",
        "--out",
        str(out_json),
    ]
    if profile.get("specialist_hero"):
        cmd += ["--model-hero", str(profile["specialist_hero"])]
    if not rule_opponent and opponent.get("specialist_hero"):
        cmd += ["--opponent-hero", str(opponent["specialist_hero"])]
    if combos_path.exists():
        cmd += ["--combos", rel_path(combos_path, repo_dir), "--combo-explore", "0.2"]
    out_path = Path(out_json)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        cmd,
        cwd=str(repo_dir),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"评估失败（{opponent.get('id')}，退出码 {proc.returncode}）：\n{proc.stderr[-1200:]}"
        )
    return json.loads(out_path.read_text(encoding="utf-8"))


def summarize_match(report: dict[str, Any], opponent: dict[str, Any]) -> dict[str, Any]:
    checkpoint = opponent.get("checkpoint_path")
    return {
        "opponent_id": opponent.get("id")
        or (Path(str(checkpoint)).stem if checkpoint else ""),
        "opponent_checkpoint": rel_path(checkpoint) if checkpoint else None,
        "opponent_specialist_hero": opponent.get("specialist_hero") or None,
        "is_rule_opponent": opponent_is_rule(opponent),
        "games": int(report.get("games") or 0),
        "wins": int(report.get("wins") or 0),
        "losses": int(report.get("losses") or 0),
        "draws": int(report.get("draws") or 0),
        "win_rate": float(report.get("win_rate") or 0.0),
        "score": float(report.get("score") or 0.0),
        "wilson_95": report.get("wilson_95"),
        "mean_rounds": float(report.get("mean_rounds") or 0.0),
    }


def aggregate_decisions(reports: list[dict[str, Any]]) -> dict[str, Any]:
    """汇总所有评估报告里“主角模型”的出招分布与平均每局购买装备件数。"""
    if not reports:
        raise ValueError("没有可汇总的评估报告")
    first = reports[0]
    action_keys = list(first["action_distribution"]["model"]["counts"].keys())
    buy_keys = list(first["buy_distribution"]["model"]["counts"].keys())
    action_counts = {key: 0 for key in action_keys}
    buy_counts = {key: 0 for key in buy_keys}
    for report in reports:
        for key in action_keys:
            action_counts[key] += int(
                report["action_distribution"]["model"]["counts"].get(key, 0)
            )
        for key in buy_keys:
            buy_counts[key] += int(
                report["buy_distribution"]["model"]["counts"].get(key, 0)
            )
    total_turns = sum(action_counts.values())
    total_games = sum(int(report.get("games") or 0) for report in reports)
    action_rates = {
        key: (count / total_turns if total_turns else 0.0)
        for key, count in action_counts.items()
    }
    item_counts = {key: count for key, count in buy_counts.items() if key != "none"}
    bought_items = sum(item_counts.values())
    per_game = {
        key: (count / total_games if total_games else 0.0)
        for key, count in item_counts.items()
    }
    return {
        "total_decisions": total_turns,
        "total_games": total_games,
        "total_purchases": bought_items,
        "action": {
            "counts": action_counts,
            "rates": action_rates,
        },
        "buy": {
            "counts": item_counts,
            "per_game": per_game,
            "buys_per_game": (bought_items / total_games if total_games else 0.0),
        },
    }


def item_purchase_frequency(per_game: float) -> str:
    """把「每局平均购买件数」转成中文频次描述：0.5 → 约每 2.0 局 1 件；1.5 → 每局约 1.5 件。"""
    if per_game <= 0.0:
        return "—"
    if per_game >= 1.0:
        return f"每局约 {per_game:.1f} 件"
    return f"约每 {1.0 / per_game:.1f} 局 1 件"


def format_purchase_count(count: int, total_games: int) -> str:
    """展示「全部评估对局里一共买了几次」：如 3766 件/2400 局。"""
    return f"{int(count)} 件/{int(total_games)} 局"


def format_purchase_item(name: str, count: int, total_games: int, per_game: float) -> str:
    """控制台单件装备展示：总件数/总局数 + 括号内频次换算（两者含义不同，避免只显示 0.00 件/局 的矛盾）。"""
    return f"{name} {format_purchase_count(count, total_games)}（{item_purchase_frequency(per_game)}）"


# ─────────────────────────── 随机池 4 槽位 / 专精槽迭代 / 满槽资格赛 ───────────────────────────


def pool_strength(entry: dict[str, Any], repo_dir: Path = REPO_DIR) -> float | None:
    """取 manifest 中可用的强度分（专精 real_score，通用模型取 multibuy-eval 综合分）。"""
    if isinstance(entry.get("real_score"), (int, float)):
        return float(entry["real_score"])
    for key in ("combined", "pool_score", "strength_score", "score"):
        if isinstance(entry.get(key), (int, float)):
            return float(entry[key])
    summary_path = (
        Path(repo_dir) / "sim/runs/pool-selection/multibuy-eval/summary.json"
    )
    if summary_path.exists():
        try:
            candidates = json.loads(summary_path.read_text(encoding="utf-8")).get(
                "candidates"
            ) or {}
        except (OSError, json.JSONDecodeError):
            candidates = {}
        model_id = str(entry.get("id") or "")
        base = strip_update_suffix(model_id)
        for key, cand in candidates.items():
            if base == key or base.startswith(key + "-") or model_id.startswith(key + "-"):
                value = (cand or {}).get("combined")
                if isinstance(value, (int, float)):
                    return float(value)
    return None


def select_last_place(
    entries: list[dict[str, Any]],
    repo_dir: Path = REPO_DIR,
) -> tuple[dict[str, Any], float | None]:
    if not entries:
        raise ValueError("随机池为空，无法末位淘汰")
    scored = [(entry, pool_strength(entry, repo_dir)) for entry in entries]
    scored = [(entry, score) for entry, score in scored if score is not None]
    if scored:
        return min(scored, key=lambda item: item[1])
    return entries[-1], None


GENERAL_SLOT_LIMIT = 4  # 通用模型槽位：3 个系列各 1 个保底 + 1 个浮动/末位淘汰位


def general_series_key(entry: dict[str, Any]) -> str:
    """通用模型的「系列」= family（如 moe / tactician / research）；缺省时取 id 的家族前缀。"""
    family = str(entry.get("family") or "").strip().lower()
    if family and family not in ("specialist", "quick"):
        return family
    base = strip_update_suffix(str(entry.get("id") or ""))
    match = re.match(r"^([A-Za-z]+)", base)
    return (match.group(1).lower() if match else base.lower())


def same_series_entries(
    new_entry: dict[str, Any], entries: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """专精同英雄 / 通用同 family 的条目（用于判断系列归属；通用满槽守擂候选见 ``qualifier_candidates``）。"""
    if new_entry.get("specialist_hero"):
        hero = str(new_entry["specialist_hero"])
        slug = str(new_entry.get("hero_slug") or HERO_SLUGS.get(hero, ""))
        return [
            item
            for item in entries
            if item.get("specialist_hero")
            and (
                str(item.get("specialist_hero")) == hero
                or (slug and str(item.get("hero_slug") or "") == slug)
            )
        ]
    series = general_series_key(new_entry)
    return [
        item
        for item in entries
        if not item.get("specialist_hero")
        and series
        and general_series_key(item) == series
    ]


def qualifier_candidates(
    new_entry: dict[str, Any],
    entries: list[dict[str, Any]],
    repo_dir: Path = REPO_DIR,
) -> list[tuple[dict[str, Any], float | None]]:
    """通用满 4 槽时所有可做守擂候选的旧通用模型，按强度分从弱到强（无评分排最后）。

    候选口径（不是「同系列」）：任何旧通用模型，只要把它换成新模型后它所属系列仍至少留 1 个。
    - 新模型同系列的旧模型（新模型本身会补上该系列名额）；
    - 其他有多余副本的系列（它们占的是第 4 个浮动位）；
    - 每个系列都至少保留 1 个：系列唯一的旧模型不可做守擂候选。
    专精或未满 4 槽时返回空列表。
    """
    if new_entry.get("specialist_hero"):
        return []
    general = [item for item in entries if not item.get("specialist_hero")]
    counts: dict[str, int] = {}
    for item in general:
        family = general_series_key(item)
        counts[family] = counts.get(family, 0) + 1
    new_family = general_series_key(new_entry)
    counts[new_family] = counts.get(new_family, 0) + 1
    if len(general) + 1 <= GENERAL_SLOT_LIMIT:
        return []
    candidates = [
        (item, pool_strength(item, repo_dir))
        for item in general
        if counts.get(general_series_key(item), 0) >= 2
    ]
    candidates.sort(
        key=lambda pair: (pair[1] is None, pair[1] if pair[1] is not None else 0.0)
    )
    return candidates


def pick_retire_entries(
    new_entry: dict[str, Any],
    entries: list[dict[str, Any]],
    repo_dir: Path = REPO_DIR,
) -> list[tuple[dict[str, Any], float | None]]:
    """本次纳池要移出随机池的旧模型。

    - 专精：只替换同英雄的旧专精（每位英雄 1 个专精槽，同英雄多余副本一并替换）；
    - 通用：共 ``GENERAL_SLOT_LIMIT``（4）个槽位 = 3 个系列各 1 个保底 + 1 个浮动位。
      入池后通用模型不超过 4 个时不淘汰；超过 4 个时在 ``qualifier_candidates``
      （「非系列唯一」的旧通用模型，可跨系列）里按 ``pool_strength`` 末位淘汰，每个系列至少留 1 个；
      若各系列都只剩 1 个（例如又来一个全新系列），则不淘汰，池子允许超过 4 个。
    - 没有任何可淘汰旧模型时不淘汰（返回空列表，随机池 +1）。
    """
    if new_entry.get("specialist_hero"):
        scope = same_series_entries(new_entry, entries)
        return [(item, pool_strength(item, repo_dir)) for item in scope]
    general = [item for item in entries if not item.get("specialist_hero")]
    excess = len(general) + 1 - GENERAL_SLOT_LIMIT
    if excess <= 0:
        return []
    return qualifier_candidates(new_entry, entries, repo_dir)[:excess]


def build_retire_hint(
    profile: dict[str, Any],
    entries: list[dict[str, Any]],
    repo_dir: Path = REPO_DIR,
    requested: str = "",
    qualifier_games: int = 0,
) -> str:
    """交互纳池询问里展示本次要替换的旧模型（专精同英雄旧专精 / 通用满槽资格赛守擂模型）。"""
    if requested:
        return f"替换 {requested}"
    hero = profile.get("specialist_hero")
    probe: dict[str, Any] = {
        "id": str(profile.get("id") or ""),
        "family": str(profile.get("family") or ""),
    }
    if hero:
        probe["specialist_hero"] = hero
        probe["hero_slug"] = HERO_SLUGS.get(str(hero), "")
    plans = pick_retire_entries(probe, entries, repo_dir)
    parts = [
        str(entry["id"]) + (f"（强度分 {score:.4f}）" if score is not None else "")
        for entry, score in plans
    ]
    if not plans:
        if hero:
            return "池内没有同英雄旧专精，本次不淘汰，随机池 +1"
        general_count = sum(1 for item in entries if not item.get("specialist_hero"))
        if general_count + 1 <= GENERAL_SLOT_LIMIT:
            return f"通用池还有空位（{general_count}/{GENERAL_SLOT_LIMIT}），本次不淘汰，随机池 +1"
        return "各系列均只有 1 个受保护模型，本次不淘汰（随机池允许超过上限）"
    if hero:
        return f"替换同英雄（{hero}）专精：{'、'.join(parts)}"
    if qualifier_games > 0:
        return (
            f"通用池满 {GENERAL_SLOT_LIMIT} 槽，新模型将与守擂模型 {'、'.join(parts)} "
            f"打 {qualifier_games} 局资格赛（胜者占槽；纳池时可自选守擂模型）"
        )
    return f"通用池满 {GENERAL_SLOT_LIMIT} 槽，末位淘汰：{'、'.join(parts)}"


def qualifier_candidate(
    new_entry: dict[str, Any],
    entries: list[dict[str, Any]],
    repo_dir: Path = REPO_DIR,
    requested_retire_id: str = "",
) -> dict[str, Any] | None:
    """满槽资格赛的默认守擂候选：通用池满 4 槽且未显式指定 --retire 时，取末位候选第一名。

    候选不是「同系列」概念：是可淘汰的旧通用模型（非系列唯一，可跨系列），见
    ``qualifier_candidates``。专精（同英雄槽位迭代）或未满槽 / 各系列均唯一时不打资格赛，返回 None。
    """
    if new_entry.get("specialist_hero") or requested_retire_id:
        return None
    plans = pick_retire_entries(new_entry, entries, repo_dir)
    if not plans:
        return None
    return plans[0][0]


def resolve_qualifier_choice(
    raw: str,
    candidates: list[tuple[dict[str, Any], float | None]],
) -> str:
    """解析守擂模型选择：空 = 默认（排序第一的末位候选）；编号或模型 id；无效抛 ValueError。"""
    if not candidates:
        return ""
    text = str(raw or "").strip()
    if not text:
        return str(candidates[0][0]["id"])
    for index, (entry, _score) in enumerate(candidates, start=1):
        if text == str(index) or text == str(entry.get("id") or ""):
            return str(entry["id"])
    raise ValueError("请选择候选列表中的编号或模型 id")


def qualifier_passed(score: float) -> bool:
    """资格赛判定：新模型对守擂模型的得分率（胜1平0.5）严格大于 0.5 才算胜出；平局守擂方留槽。"""
    return float(score) > 0.5


def run_qualifier(
    *,
    profile: dict[str, Any],
    final_checkpoint: str | Path,
    candidate: dict[str, Any],
    games: int,
    seed: int,
    out_json: str | Path,
    repo_dir: Path = REPO_DIR,
    device: str = "cpu",
) -> dict[str, Any]:
    """满槽资格赛：新模型与守擂模型对打，得分率 > 0.5 才占槽。"""
    report = evaluate_match(
        profile,
        candidate,
        final_checkpoint,
        out_json,
        games=games,
        seed=seed,
        repo_dir=repo_dir,
        device=device,
    )
    summary = summarize_match(report, candidate)
    score = float(summary.get("score") or 0.0)
    return {
        "opponent_id": str(candidate.get("id") or ""),
        "opponent_strength": pool_strength(candidate, repo_dir),
        "games": int(summary["games"]),
        "wins": int(summary["wins"]),
        "losses": int(summary["losses"]),
        "draws": int(summary["draws"]),
        "win_rate": float(summary["win_rate"]),
        "score": score,
        "wilson_95": summary.get("wilson_95"),
        "threshold": 0.5,
        "passed": qualifier_passed(score),
        "report": rel_path(out_json, repo_dir),
        "seed": int(seed),
    }


def export_policy_file(
    *,
    repo_dir: Path,
    final_checkpoint: Path,
    out_json: Path,
    new_id: str,
    label: str,
    description: str,
    specialist_hero: str = "",
    temperature: float = 1.0,
    random_action_rate: float = 0.0,
    random_buy_rate: float = 0.0,
) -> None:
    """调用 export_weights.py 把检查点导出为可上池的策略 JSON 并校验格式。"""
    out_json.parent.mkdir(parents=True, exist_ok=True)
    export_cmd = [
        sys.executable,
        str(Path(repo_dir) / "sim" / "export_weights.py"),
        "--checkpoint",
        str(final_checkpoint),
        "--out",
        str(out_json),
        "--id",
        new_id,
        "--label",
        label,
        "--description",
        description,
        "--temperature",
        str(temperature),
        "--random-action-rate",
        str(random_action_rate),
        "--random-buy-rate",
        str(random_buy_rate),
    ]
    if specialist_hero:
        export_cmd += ["--specialist-hero", str(specialist_hero)]
    export_proc = subprocess.run(
        export_cmd,
        cwd=str(repo_dir),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if export_proc.returncode != 0 or not out_json.exists():
        raise RuntimeError(f"权重导出失败：{export_proc.stderr[-1200:]}")
    try:
        validate_exported_policy(out_json, repo_dir)
    except Exception:
        out_json.unlink(missing_ok=True)
        raise


def archive_qualifier_loser(
    *,
    manifest: dict[str, Any],
    manifest_path: Path,
    backup_path: Path,
    pool_dir: Path,
    repo_dir: Path,
    out_json: Path,
    new_id: str,
    candidate_id: str,
    qualifier: dict[str, Any],
    ts: str,
) -> dict[str, Any]:
    """资格赛落败：把新权重移入 _retired/，只往 manifest.retired 追加记录，池内模型保持不变。"""
    retired_dir = pool_dir / "_retired"
    retired_dir.mkdir(parents=True, exist_ok=True)
    retired_copy = retired_dir / out_json.name
    if out_json.exists():
        if retired_copy.exists():
            retired_copy.unlink()
        shutil.move(str(out_json), str(retired_copy))
    updated_manifest = json.loads(json.dumps(manifest))
    updated_manifest.setdefault("retired", [])
    reason = (
        f"满槽资格赛落败：{qualifier['games']} 局对守擂模型 {candidate_id} "
        f"得分率 {qualifier['score']:.4f}（守擂方留槽）"
    )
    updated_manifest["retired"].append({"id": new_id, "reason": reason, "at": ts})
    updated_manifest["updated_at"] = ts
    manifest_path.write_text(
        json.dumps(updated_manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {
        "promoted": False,
        "new_id": new_id,
        "new_policy_file": rel_path(retired_copy, repo_dir),
        "retired_ids": [],
        "retired_scores": [],
        "retired_policy_moved_to": [],
        "retired_reason": [],
        "qualifier": qualifier,
        "qualified_out_by": candidate_id,
        "manifest_backup": rel_path(backup_path, repo_dir),
        "updated_at": ts,
        "restart_required": "随机池未变化，无需重启",
    }


def sanitize_model_base(raw: str) -> str:
    """规范化用户输入的新模型基础名（只保留字母数字、中文、下划线、连字符）。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    cleaned = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "-", text).strip("-")
    return cleaned


def resolve_renamed_model_id(raw_base: str, final_update: int) -> str:
    """把用户输入的新基础名变成模型 id：没有 ``-u<数字>`` 后缀时自动补 ``-u<update>``。"""
    base = sanitize_model_base(raw_base)
    if not base:
        return ""
    if re.search(r"-u\d+$", base):
        return base
    return f"{base}-u{int(final_update)}"


def suggest_next_base_name(base_id: str) -> str:
    """根据当前 id 猜测下一个版本名：tactician-v32 → tactician-v33、moe-v14 → moe-v15。"""
    base = str(base_id or "").strip()
    match = re.search(r"^(.*?)(\d+)$", base)
    if not match:
        return f"{base}-next" if base else ""
    prefix, digits = match.groups()
    return f"{prefix}{int(digits) + 1}"


def derive_new_id(
    profile: dict[str, Any],
    final_update: int,
    existing_ids: set[str],
    pool_dir: Path,
    requested: str = "",
    ts: str = "",
    requested_base: str = "",
) -> str:
    if requested:
        candidate = requested.strip()
        if candidate in existing_ids or (pool_dir / f"{candidate}.json").exists():
            raise ValueError(f"模型 id 已存在：{candidate}")
        return candidate
    if requested_base:
        base = sanitize_model_base(requested_base)
        if base:
            candidate = resolve_renamed_model_id(base, final_update)
            if candidate in existing_ids or (pool_dir / f"{candidate}.json").exists():
                candidate = f"{candidate}-{ts[-6:] if ts else 'q'}"
            return candidate
    base = profile.get("base_id") or profile.get("id") or "model"
    candidate = f"{base}-u{int(final_update)}"
    if candidate in existing_ids or (pool_dir / f"{candidate}.json").exists():
        candidate = f"{candidate}-{ts[-6:] if ts else 'q'}"
    return candidate


def apply_manifest_update(
    manifest: dict[str, Any],
    new_entry: dict[str, Any],
    retire_ids: list[str] | None,
    ts: str,
    retire_reason: str | list[str],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """纯函数：把新模型写入 manifest 对应分组，并移除待替换的旧模型（专精同英雄 / 通用满槽守擂）。"""
    updated = json.loads(json.dumps(manifest))
    retire_entries: list[dict[str, Any]] = []
    for retire_id in retire_ids or []:
        found: dict[str, Any] | None = None
        for group in ("models", "specialists"):
            items = updated.get(group) or []
            for index, item in enumerate(items):
                if item.get("id") == retire_id:
                    found = items.pop(index)
                    break
            if found is not None:
                break
        if found is None:
            raise ValueError(f"待替换模型不在随机池中：{retire_id}")
        retire_entries.append(found)
    existing = [
        item.get("id")
        for group in ("models", "specialists")
        for item in (updated.get(group) or [])
    ]
    if new_entry["id"] in existing:
        raise ValueError(f"模型 id 已存在于随机池：{new_entry['id']}")
    group = "specialists" if new_entry.get("specialist_hero") else "models"
    updated.setdefault(group, [])
    updated[group].append(new_entry)
    updated["updated_at"] = ts
    retired = list(updated.get("retired") or [])
    for index, retire_entry in enumerate(retire_entries):
        if isinstance(retire_reason, list):
            reason_text = retire_reason[index]
        else:
            reason_text = retire_reason
        retired.append(
            {
                "id": retire_entry["id"],
                "reason": reason_text,
                "at": ts,
            }
        )
    updated["retired"] = retired
    return updated, retire_entries


def validate_exported_policy(policy_path: Path, repo_dir: Path = REPO_DIR) -> None:
    script = (
        "import fs from 'node:fs';"
        "import { validateAiPolicy } from './ai.mjs';"
        "const policy = JSON.parse(fs.readFileSync(process.argv[1], 'utf8'));"
        "validateAiPolicy(policy);"
        "console.log('OK');"
    )
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script, str(policy_path)],
        cwd=str(repo_dir),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise RuntimeError(f"导出权重校验失败：{proc.stderr[-1200:]}")


def promote_to_pool(
    *,
    repo_dir: Path,
    pool_dir: Path,
    manifest_path: Path,
    profile: dict[str, Any],
    final_checkpoint: Path,
    final_update: int,
    run_dir: Path,
    report_rel: str,
    protagonist_id: str,
    sparring_ids: list[str],
    trained_episodes: int,
    trained_updates: int,
    requested_new_id: str = "",
    requested_new_base: str = "",
    requested_retire_id: str = "",
    requested_opponent_id: str = "",
    ts: str = "",
    qualifier_games: int = 0,
    qualifier_seed: int | None = None,
    device: str = "cpu",
) -> dict[str, Any]:
    """导出新权重并写入随机池（专精同英雄迭代；通用 4 槽位、满槽先打资格赛）。

    通用池未满 4 槽直接新增；满 4 槽且未显式指定 ``--retire`` 时，新模型先与守擂模型
    （默认取可淘汰旧通用模型里强度分最弱的末位候选，可用 ``requested_opponent_id`` 自选；
    候选不是「同系列」概念——旧通用模型只要替换后其系列仍至少留 1 个即可，可跨系列）
    对打 ``qualifier_games`` 局：得分率 > 0.5 才替换守擂模型入池，否则新权重归档到
    ``_retired/``、池内模型保持不变（返回 ``promoted=False``）。
    """
    ts = ts or time.strftime("%Y%m%d-%H%M%S")
    manifest = load_manifest(manifest_path)
    entries = pool_entries_from_manifest(manifest, repo_dir)
    existing_ids = {str(item["id"]) for item in entries}
    new_id = derive_new_id(
        profile,
        final_update,
        existing_ids,
        pool_dir,
        requested_new_id,
        ts,
        requested_base=requested_new_base,
    )

    raw_label = str(profile.get("label") or profile.get("base_id") or new_id)
    label_base = re.sub(r"\s+u\d+\s*$", "", raw_label).strip() or new_id
    if requested_new_base and sanitize_model_base(requested_new_base):
        label_base = re.sub(r"-u\d+$", "", sanitize_model_base(requested_new_base))
    label = f"{label_base} 快训 u{int(final_update)}"
    description = (
        f"一键训练产物：主角 {protagonist_id}（update {profile.get('update')}），"
        f"冻结陪练 {len(sparring_ids)} 个（{', '.join(sparring_ids)}），"
        f"训练 {trained_episodes} 局 / {trained_updates} 次更新"
        f"；报告 {report_rel}"
    )
    new_entry: dict[str, Any] = {
        "id": new_id,
        "label": label,
        "file": f"pool/{new_id}.json",
        "checkpoint": rel_path(final_checkpoint, repo_dir),
        "update": int(final_update),
        "family": profile.get("family") or "quick",
        "temperature": 1.0,
        "random_action_rate": 0.0,
        "random_buy_rate": 0.0,
        "source_protagonist": protagonist_id,
        "quick_train_report": report_rel,
        "description": description,
    }
    if profile.get("specialist_hero"):
        hero = str(profile["specialist_hero"])
        new_entry.update(
            {
                "family": "specialist",
                "specialist_hero": hero,
                "hero_slug": HERO_SLUGS.get(hero, ""),
                "run": rel_path(run_dir, repo_dir),
            }
        )

    # 专精：只替换同英雄旧专精；通用：4 槽位内可跨系列，每个系列至少保留 1 个（满槽时先打资格赛）。
    if requested_retire_id:
        retire_candidates = [item for item in entries if item["id"] == requested_retire_id]
        if not retire_candidates:
            raise ValueError(f"指定替换模型不在随机池中：{requested_retire_id}")
        if new_entry.get("specialist_hero"):
            scope_ids = {
                item["id"] for item in same_series_entries(new_entry, entries)
            }
            if requested_retire_id not in scope_ids:
                raise ValueError(
                    f"指定替换模型 {requested_retire_id} 不是同英雄（{new_entry.get('specialist_hero')}）专精："
                    "专精只能替换同英雄旧专精，不能替换其他专精或通用模型"
                )
        else:
            if retire_candidates[0].get("specialist_hero"):
                raise ValueError(
                    f"指定替换模型 {requested_retire_id} 不是通用模型："
                    "通用模型只能替换通用模型，不能替换专精"
                )
            target_family = general_series_key(retire_candidates[0])
            family_total = sum(
                1
                for item in entries
                if not item.get("specialist_hero")
                and general_series_key(item) == target_family
            )
            if general_series_key(new_entry) == target_family:
                family_total += 1
            if family_total < 2:
                raise ValueError(
                    f"指定替换模型 {requested_retire_id} 是 {target_family} 系列唯一模型，"
                    "每系列至少保留 1 个，不能淘汰"
                )
        retire_plans = [
            (retire_candidates[0], pool_strength(retire_candidates[0], repo_dir))
        ]
    else:
        candidates = qualifier_candidates(new_entry, entries, repo_dir)
        if requested_opponent_id:
            chosen = next(
                (
                    (entry, score)
                    for entry, score in candidates
                    if str(entry["id"]) == requested_opponent_id
                ),
                None,
            )
            if chosen is None:
                eligible = "、".join(str(entry["id"]) for entry, _ in candidates) or "无"
                raise ValueError(
                    f"指定守擂模型 {requested_opponent_id} 不在可守擂候选内："
                    f"需为旧通用模型且替换后其系列仍至少留 1 个（当前候选：{eligible}）"
                )
            retire_plans = [chosen]
            general_count = sum(
                1 for item in entries if not item.get("specialist_hero")
            )
            excess = general_count + 1 - GENERAL_SLOT_LIMIT
            if excess > 1:
                for candidate in candidates:
                    if len(retire_plans) >= excess:
                        break
                    if candidate[0]["id"] != chosen[0]["id"]:
                        retire_plans.append(candidate)
        else:
            retire_plans = pick_retire_entries(new_entry, entries, repo_dir)

    # 备份 manifest 到本次训练目录，避免覆盖仓库内临时文件
    run_dir.mkdir(parents=True, exist_ok=True)
    backup_path = run_dir / "manifest.before.json"
    backup_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    out_json = pool_dir / f"{new_id}.json"
    export_policy_file(
        repo_dir=repo_dir,
        final_checkpoint=final_checkpoint,
        out_json=out_json,
        new_id=new_id,
        label=label,
        description=description,
        specialist_hero=str(profile.get("specialist_hero") or ""),
    )

    # 满槽资格赛：通用池满 4 槽时，新模型必须在对打中战胜守擂模型才能占槽。
    qualifier: dict[str, Any] | None = None
    qualifier_plan = (
        retire_plans[0][0]
        if qualifier_games > 0
        and not requested_retire_id
        and not new_entry.get("specialist_hero")
        and retire_plans
        else None
    )
    if qualifier_plan is not None:
        opponent_ckpt = qualifier_plan.get("checkpoint_path")
        if opponent_ckpt and Path(opponent_ckpt).exists():
            print(
                f"\n满槽资格赛：{new_id} vs 守擂模型 {qualifier_plan['id']}"
                f"（{qualifier_games} 局，得分率 > 0.5 才占槽）…",
                flush=True,
            )
            qualifier = run_qualifier(
                profile=profile,
                final_checkpoint=final_checkpoint,
                candidate=qualifier_plan,
                games=qualifier_games,
                seed=(
                    qualifier_seed
                    if qualifier_seed is not None
                    else 20261221 + 909
                ),
                out_json=run_dir / "qualifier.json",
                repo_dir=repo_dir,
                device=device,
            )
            print(
                f"资格赛结果：{qualifier['games']} 局 胜 {qualifier['wins']} 负 {qualifier['losses']} "
                f"平 {qualifier['draws']}，得分率 {qualifier['score']:.4f} → "
                + (
                    "新模型胜出，占槽"
                    if qualifier["passed"]
                    else "守擂成功，新模型未入池"
                )
            )
            if not qualifier["passed"]:
                return archive_qualifier_loser(
                    manifest=manifest,
                    manifest_path=manifest_path,
                    backup_path=backup_path,
                    pool_dir=pool_dir,
                    repo_dir=repo_dir,
                    out_json=out_json,
                    new_id=new_id,
                    candidate_id=str(qualifier_plan["id"]),
                    qualifier=qualifier,
                    ts=ts,
                )
        else:
            print(
                f"\n守擂模型 {qualifier_plan['id']} 缺少检查点，跳过资格赛，按末位淘汰直接替换"
            )

    retire_ids = [str(entry["id"]) for entry, _ in retire_plans]
    if new_entry.get("specialist_hero"):
        retire_kind = "同英雄专精迭代"
    elif retire_plans and qualifier is not None:
        retire_kind = "通用模型满槽资格赛胜出"
    elif retire_plans:
        retire_kind = "通用模型末位淘汰"
    else:
        retire_kind = "随机池新增"
    retirement_reasons = [
        f"一键训练纳入新模型 {new_id}（主角 {protagonist_id}，{retire_kind}）"
        + (f"；原强度分 {score:.4f}" if score is not None else "")
        for _, score in retire_plans
    ]
    updated_manifest, retire_entries = apply_manifest_update(
        manifest, new_entry, retire_ids, ts, retirement_reasons
    )

    retired_dir = pool_dir / "_retired"
    retired_dir.mkdir(parents=True, exist_ok=True)
    retired_copies: list[str] = []
    for retire_entry in retire_entries:
        old_file = pool_dir / f"{retire_entry['id']}.json"
        if old_file.exists():
            retired_copy = retired_dir / old_file.name
            if retired_copy.exists():
                retired_copy.unlink()
            shutil.move(str(old_file), str(retired_copy))
            retired_copies.append(rel_path(retired_copy, repo_dir))
    manifest_path.write_text(
        json.dumps(updated_manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {
        "promoted": True,
        "new_id": new_id,
        "new_policy_file": rel_path(out_json, repo_dir),
        "retired_ids": retire_ids,
        "retired_scores": [score for _, score in retire_plans],
        "retired_policy_moved_to": retired_copies,
        "retired_reason": retirement_reasons,
        "qualifier": qualifier,
        "manifest_backup": rel_path(backup_path, repo_dir),
        "updated_at": ts,
        "restart_required": "重启游戏服务后新随机池生效",
    }


# ─────────────────────────── 交互输入 ───────────────────────────


def format_pool_listing(entries: list[dict[str, Any]]) -> str:
    lines = [f"当前随机池模型（共 {len(entries)} 个训练模型，另含规则模型 berserker-rule）："]
    for index, entry in enumerate(entries, start=1):
        if entry.get("specialist_hero"):
            kind = f"专精·{entry['specialist_hero']}"
        else:
            kind = "通用"
        exists = "" if entry["checkpoint_exists"] else "  [检查点缺失!]"
        lines.append(
            f"  {index:2d}. [{kind}] {entry['id']}  "
            f"(update {entry.get('update', '?')})  -> {rel_path(entry['checkpoint_path'])}{exists}"
        )
    return "\n".join(lines)


def parse_multi_selection(
    raw: str,
    entries: list[dict[str, Any]],
) -> list[int]:
    """解析 "1,3,5" / "1-4" / "all" 等选择，返回 0 基下标列表（去重保序）。"""
    text = raw.strip()
    if not text:
        return []
    lowered = text.lower()
    if lowered in ("all", "*", "全部", "所有"):
        return list(range(len(entries)))
    ids = {str(entry["id"]): index for index, entry in enumerate(entries)}
    selected: list[int] = []
    for token in re.split(r"[,\s，、;；]+", text):
        token = token.strip()
        if not token:
            continue
        match = re.fullmatch(r"(\d+)-(\d+)", token)
        if match:
            start, end = int(match.group(1)), int(match.group(2))
            if start > end:
                start, end = end, start
            indices = range(start - 1, end)
        elif token.isdigit():
            indices = [int(token) - 1]
        elif token in ids:
            indices = [ids[token]]
        else:
            raise ValueError(f"无法识别的选择：{token}")
        for index in indices:
            if not 0 <= index < len(entries):
                raise ValueError(f"编号超出范围：{token}")
            if index not in selected:
                selected.append(index)
    return selected


def choose_protagonist_interactive(
    entries: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, Path]:
    print(format_pool_listing(entries))
    recent = recent_quick_runs(REPO_DIR)
    if recent:
        print("\n最近的一键训练产物（输入 latest / latest2 / latest#2 选择最近第 N 次，或输入路径）：")
        for index, (run_dir, checkpoint) in enumerate(recent, start=1):
            tag = "latest" if index == 1 else f"latest{index} / 最近#{index}"
            print(f"  [{tag}] {rel_path(checkpoint)}  （{run_dir.name}）")
    while True:
        raw = input("选择主角模型（编号 / 模型 id / checkpoint 路径 / latest[N]，直接回车=1）: ").strip()
        if not raw:
            raw = "1"
        if is_recent_selection(raw):
            try:
                path = resolve_recent_checkpoint(raw, REPO_DIR)
            except ValueError as exc:
                print(f"  {exc}")
                continue
            if path is None:
                print("  还没有找到一键训练产物（sim/runs/quick-*/latest.pt）")
                continue
            return None, path
        if raw.isdigit():
            index = int(raw) - 1
            if 0 <= index < len(entries):
                entry = entries[index]
                if not entry["checkpoint_exists"]:
                    print(f"  {entry['id']} 的检查点不存在：{entry['checkpoint_path']}")
                    continue
                return entry, entry["checkpoint_path"]
            print("  编号超出范围，请重新输入")
            continue
        for entry in entries:
            if entry["id"] == raw:
                if not entry["checkpoint_exists"]:
                    print(f"  {entry['id']} 的检查点不存在：{entry['checkpoint_path']}")
                    break
                return entry, entry["checkpoint_path"]
        else:
            candidate = Path(raw).expanduser()
            if not candidate.is_absolute():
                candidate = (Path.cwd() / candidate).resolve()
            if candidate.exists() and candidate.is_file():
                return None, candidate
            print("  未找到匹配的编号 / 模型 id / 文件，请重新输入")


def choose_sparring_interactive(
    entries: list[dict[str, Any]],
    protagonist_entry: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    excluded_id = protagonist_entry["id"] if protagonist_entry else None
    default_indices = [
        i for i, entry in enumerate(entries) if entry["id"] != excluded_id and entry["checkpoint_exists"]
    ]
    if not default_indices:
        raise SystemExit("随机池里没有可用的其他陪练模型")
    print("\n可选陪练模型（冻结，不参与训练）：")
    for index, entry in enumerate(entries, start=1):
        if not entry["checkpoint_exists"]:
            continue
        mark = "  (主角，已排除)" if entry["id"] == excluded_id else ""
        print(f"  {index:2d}. {entry['id']}{mark}")
    while True:
        raw = input(
            "选择陪练模型（编号列表如 1,3,5 / 模型 id / all；直接回车=除主角外全部）: "
        ).strip()
        if not raw:
            selected = default_indices
        else:
            try:
                indices = parse_multi_selection(raw, entries)
            except ValueError as exc:
                print(f"  {exc}")
                continue
            if not indices:
                print("  至少选择一个陪练模型")
                continue
            selected = [
                i
                for i in indices
                if entries[i]["id"] != excluded_id and entries[i]["checkpoint_exists"]
            ]
            if len(selected) != len(indices):
                print("  已自动排除主角模型或检查点缺失的模型")
            if not selected:
                print("  至少选择一个有效的陪练模型")
                continue
        return [entries[i] for i in selected]


def resolve_protagonist_spec(
    raw_value: str,
    entries: list[dict[str, Any]],
    repo_dir: Path = REPO_DIR,
) -> tuple[dict[str, Any] | None, Path]:
    """解析命令行给定的主角（编号 / 模型 id / checkpoint 路径 / latest[N]）。"""
    raw = str(raw_value or "").strip()
    entry: dict[str, Any] | None = None
    path: Path | None = None
    if is_recent_selection(raw):
        path = resolve_recent_checkpoint(raw, repo_dir)
        if path is None:
            raise ValueError("没有找到最近的一键训练产物（sim/runs/quick-*/latest.pt）")
    elif raw.isdigit() and 1 <= int(raw) <= len(entries):
        entry = entries[int(raw) - 1]
        path = entry["checkpoint_path"]
    else:
        for item in entries:
            if item["id"] == raw:
                entry = item
                path = item["checkpoint_path"]
                break
        if path is None:
            candidate = Path(raw).expanduser()
            if not candidate.is_absolute():
                candidate = (Path.cwd() / candidate).resolve()
            path = candidate
    if not path or not Path(path).exists():
        raise ValueError(f"主角模型/检查点不存在：{raw}")
    return entry, Path(path)


def resolve_sparring_spec(
    values: list[str],
    entries: list[dict[str, Any]],
    excluded_id: str | None,
) -> list[dict[str, Any]]:
    """解析命令行给定的陪练列表（编号 / 范围 / id / all）。"""
    if not values:
        raise ValueError("--sparring 需要至少一个模型编号或 id（all 表示全部其他模型）")
    indices = parse_multi_selection(" ".join(values), entries)
    sparring: list[dict[str, Any]] = []
    for index in indices:
        entry = entries[index]
        if entry["id"] == excluded_id:
            continue
        if not entry["checkpoint_exists"]:
            raise ValueError(
                f"陪练模型检查点不存在：{entry['id']} ({entry['checkpoint_path']})"
            )
        sparring.append(entry)
    if not sparring:
        raise ValueError("至少选择一个不同于主角的有效陪练模型")
    return sparring


def _ask_float(prompt_text: str, default: float) -> float:
    raw = input(prompt_text).strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        print(f"  无法解析数值 {raw!r}，使用默认值 {default}")
        return default


def _parse_single_action(raw: str) -> list[str]:
    """交互「只写一个动作」分支：一次只接受一个动作标识（编号/英文名/中文名）。

    想让一个值套到多个动作，直接写「动作,数值」规格（如 ``all,0.02``、``3,0.03;4,0.04``）。
    """
    text = str(raw or "").strip()
    if not text:
        raise ValueError("动作不能为空")
    tokens = [token for token in re.split(r"[,\s，、;；]+", text) if token]
    if len(tokens) != 1:
        raise ValueError(
            "一次只能填一个动作（如 3、pray、恢复）；"
            "多个动作请用分号隔开写「动作,数值」，如 3,0.03;4,0.04"
        )
    resolved = resolve_action_targets(tokens[0])
    if len(resolved) != 1:
        raise ValueError(
            f"{tokens[0]} 表示全部动作，请直接写「{tokens[0]},数值」，如 all,0.02"
        )
    return list(resolved)


def _ask_target_probability(prompt_text: str, default: float) -> float:
    raw = input(prompt_text).strip()
    if not raw:
        return default
    try:
        return parse_probability_value(raw)
    except ValueError as exc:
        print(f"  {exc}，使用默认值 {default}")
        return default


def _print_action_menu(describe: dict[str, str]) -> None:
    for action_number, action in enumerate(ACTION_NAMES, start=1):
        print(
            f"  {action_number}. {action}（{ACTION_LABELS[action]}）：{describe[action]}"
        )


def choose_action_shaping_interactive(current: dict[str, Any]) -> dict[str, Any]:
    """交互选择动作奖励强化 / 动作预期训练；主菜单回车=跳过，子菜单回车=返回主菜单。"""
    result: dict[str, Any] = {
        "action_bonus": dict(current.get("action_bonus") or {}),
        "action_target": dict(current.get("action_target") or {}),
        "action_target_coef": float(current.get("action_target_coef", 1.0) or 1.0),
    }
    while True:
        print("\n动作强化（可选，仅在训练期生效，不改游戏规则）：")
        print("  1. 动作奖励强化：所选动作「成功」时，训练奖励额外加分")
        print("  2. 动作预期训练：训练期把所选动作的平均出招概率拉向目标值")
        raw = input("请选择（可多选，如 1,2；直接回车=跳过，直接普通训练）: ").strip()
        if not raw:
            break
        go_back = False
        for token in re.split(r"[,\s，、]+", raw):
            token = token.strip()
            if not token:
                continue
            if token == "1":
                print("\n[动作奖励强化] 所选动作「成功」时训练奖励额外加分（仅训练期）：")
                _print_action_menu(ACTION_SUCCESS_RULES)
                print("  示例：3,0.04    3,0.03;4,0.04    恢复,0.03    all,0.02")
                print("  多个动作之间用分号隔开；")
                print()
                while True:
                    spec_raw = input("  要强化哪个动作（直接回车=返回）: ").strip()
                    if not spec_raw:
                        go_back = True
                        break
                    if is_action_spec(spec_raw):
                        try:
                            parsed = parse_action_bonus(spec_raw)
                        except ValueError as exc:
                            print(f"  {exc}，请重新输入")
                            continue
                        if not parsed:
                            print("  未设置任何奖励，已忽略")
                            break
                        result["action_bonus"] = dict(parsed)
                        break
                    try:
                        names = _parse_single_action(spec_raw)
                    except ValueError as exc:
                        print(f"  {exc}，请重新输入")
                        continue
                    value = _ask_float(
                        "  该动作成功时的奖励值（小数，如 0.02 / 0.05；直接回车=0.05）: ", 0.05
                    )
                    if not math.isfinite(value):
                        print("  奖励必须是有限数值，请重新输入")
                        continue
                    for name in names:
                        result["action_bonus"][name] = value
                    break
                if go_back:
                    break
                print("  已设置：" + format_action_bonus_text(result["action_bonus"]))
            elif token == "2":
                print("\n[动作预期训练] 训练期把所选动作的平均出招概率拉向目标值（仅训练期）：")
                _print_action_menu(ACTION_TARGET_RULES)
                print("  示例：3,5%    3,0.05;4,3%    all,0.05")
                print("  多个动作之间用分号隔开；")
                print()
                while True:
                    spec_raw = input("  要给哪个动作设预期（直接回车=返回）: ").strip()
                    if not spec_raw:
                        go_back = True
                        break
                    if is_action_spec(spec_raw):
                        try:
                            parsed = parse_action_target(spec_raw)
                        except ValueError as exc:
                            print(f"  {exc}，请重新输入")
                            continue
                        for name, value in parsed.items():
                            result["action_target"][name] = value
                        break
                    try:
                        names = _parse_single_action(spec_raw)
                    except ValueError as exc:
                        print(f"  {exc}，请重新输入")
                        continue
                    value = _ask_target_probability(
                        "  该动作的目标概率（小数 0.05 或百分数 5% 等价；直接回车=0.05）: ", 0.05
                    )
                    for name in names:
                        result["action_target"][name] = value
                    break
                if go_back:
                    break
                print("  已设置：" + format_action_target_text(result["action_target"]))
            else:
                print(f"  忽略无法识别的选项：{token}")
        if go_back:
            continue
        break
    if result["action_target"]:
        raw_coef = input(
            f"  动作预期损失系数（默认 {result['action_target_coef']:g}，越大越用力拉向目标；直接回车=沿用）: "
        ).strip()
        if raw_coef:
            try:
                coef = float(raw_coef)
            except ValueError:
                print(f"  无法解析系数 {raw_coef!r}，沿用 {result['action_target_coef']:g}")
            else:
                if math.isfinite(coef) and coef > 0.0:
                    result["action_target_coef"] = coef
                else:
                    print("  系数应为大于 0 的有限数值，沿用原值")
    return result


def prompt_next_step() -> str:
    """训练/纳池完成后询问下一步，返回 continue | new | report | exit。"""
    print("\n" + "=" * 72)
    print("接下来要做什么？")
    print("  1. 以上次新检查点为主角，沿用同样陪练与动作强化设置，再训一轮（继续训练）")
    print("  2. 重新选择主角 / 陪练 / 动作强化设置，开新一轮")
    print("  3. 查看上次训练报告")
    print("  4. 退出脚本")
    while True:
        raw = input("请选择 [1-4，直接回车=1]: ").strip().lower()
        if raw == "":
            return "continue"
        if raw in ("1", "c", "continue", "继续"):
            return "continue"
        if raw in ("2", "n", "new", "重新选择"):
            return "new"
        if raw in ("3", "r", "report", "报告"):
            return "report"
        if raw in ("4", "q", "quit", "exit", "退出"):
            return "exit"
        print("  请输入 1-4")


# ─────────────────────────── 报告 ───────────────────────────


def pct(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.2f}%"


def build_markdown_report(report: dict[str, Any]) -> str:
    protagonist = report["protagonist"]
    training = report["training"]
    lines = [
        "# 英雄对决 · 一键训练报告",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 主角模型：`{protagonist['id']}`（{protagonist['family_label']}，"
        f"训练前 update {protagonist['update']}，检查点 `{protagonist['source_checkpoint']}`）",
        f"- 训练陪练：{len(report['sparring_results'])} 个冻结池内模型（{', '.join(item['opponent_id'] for item in report['sparring_results'])}）",
        f"- 训练目标：{training['games_target']} 局；实际完成 **{training['episodes']} 局** / "
        f"**{training['updates_run']} 次 PPO 更新**（u{training['start_update']} → u{training['final_update']}，"
        f"耗时 {training['duration_sec']:.1f} 秒）",
        f"- 新检查点：`{training['final_checkpoint']}`（同目录 `latest.pt` 为最新副本）",
        f"- 继续训练：`{training.get('resume_command', '')}`",
    ]
    shaping_info = report.get("action_shaping") or {}
    if shaping_info.get("enabled"):
        lines.append(f"- 动作强化：{shaping_info.get('summary', '')}")
    lines += [
        "",
        "## 对阵各陪练胜率",
        "",
        "| 陪练模型 | 对局 | 胜 | 负 | 平 | 胜率 | 得分率(胜1平0.5) | 胜率 95% CI |",
        "|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for item in report["sparring_results"]:
        ci = item.get("wilson_95") or [0.0, 0.0]
        lines.append(
            f"| `{item['opponent_id']}` | {item['games']} | {item['wins']} | {item['losses']} | "
            f"{item['draws']} | {pct(item['win_rate'])} | {pct(item['score'])} | "
            f"[{pct(ci[0])}, {pct(ci[1])}] |"
        )
    rule_baseline = report.get("rule_baseline")
    if rule_baseline:
        ci = rule_baseline.get("wilson_95") or [0.0, 0.0]
        lines += [
            "",
            "## 规则模型基线（狂战士规则，非池内训练模型）",
            "",
            "| 对手 | 对局 | 胜 | 负 | 平 | 胜率 | 得分率(胜1平0.5) | 胜率 95% CI |",
            "|---|---:|---:|---:|---:|---:|---:|---|",
            f"| `{rule_baseline['opponent_id']}`（{rule_baseline.get('label') or RULE_OPPONENT_LABEL}） | "
            f"{rule_baseline['games']} | {rule_baseline['wins']} | {rule_baseline['losses']} | "
            f"{rule_baseline['draws']} | {pct(rule_baseline['win_rate'])} | "
            f"{pct(rule_baseline['score'])} | [{pct(ci[0])}, {pct(ci[1])}] |",
        ]
    lines += [
        "",
        "## 自我博弈（镜像对决）",
        "",
        "| 对局类型 | 对局 | 胜 | 负 | 平 | 胜率 | 得分率(胜1平0.5) | 胜率 95% CI |",
        "|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    self_play = report["self_play"]
    rows = [
        ("镜像对决（新模型 vs 新模型）", self_play["mirror_new_vs_new"]),
        ("新旧自我对决（新模型 vs 训练前自己）", self_play["vs_initial_self"]),
    ]
    for label, item in rows:
        ci = item.get("wilson_95") or [0.0, 0.0]
        lines.append(
            f"| {label} | {item['games']} | {item['wins']} | {item['losses']} | {item['draws']} | "
            f"{pct(item['win_rate'])} | {pct(item['score'])} | [{pct(ci[0])}, {pct(ci[1])}] |"
        )
    decisions = report["decision_probabilities"]
    lines += [
        "",
        "## 决策概率",
        "",
        f"汇总全部 {report['total_eval_games']} 局评估对局（共 {decisions['total_decisions']} 次出招决策）：",
        "",
        "### 各出招概率",
        "",
        "| 行动 | 概率 | 次数 |",
        "|---|---:|---:|",
    ]
    action_labels = ACTION_LABELS
    for key, rate in decisions["action"]["rates"].items():
        label = action_labels.get(key, key)
        lines.append(
            f"| {label} (`{key}`) | {pct(rate)} | {decisions['action']['counts'][key]} |"
        )
    buy = decisions["buy"]
    items_by_count = sorted(
        (
            (key, count, buy["per_game"].get(key, 0.0))
            for key, count in buy["counts"].items()
            if count > 0
        ),
        key=lambda entry: (-entry[1], entry[0]),
    )
    never_bought = [key for key, count in buy["counts"].items() if count <= 0]
    lines += [
        "",
        "### 购买装备倾向（总件数 / 总局数）",
        "",
        f"汇总全部 {decisions['total_games']} 局评估对局：共购买 **{decisions['total_purchases']}** 件装备，"
        f"平均每局 **{buy['buys_per_game']:.3f}** 件。",
        "",
        "「件/总局数」= 该装备在全部评估对局中的实际购买次数（如 `500 件/1000 局`）；"
        "「购买频次」= 把该次数折算成每局约几件或约每几局 1 件，按购买次数从高到低排列：",
        "",
    ]
    if items_by_count:
        lines += [
            "| 装备 | 购买件数 | 购买频次 |",
            "|---|---:|---:|",
        ]
        for key, count, rate in items_by_count:
            lines.append(
                f"| {key} | {format_purchase_count(count, decisions['total_games'])} | "
                f"{item_purchase_frequency(rate)} |"
            )
    else:
        lines.append("评估对局中没有购买任何装备。")
    if never_bought:
        lines += ["", "未购买：" + "、".join(never_bought)]
    promotion = report.get("promotion")
    if promotion:
        lines += ["", "## 随机池纳新", ""]
        qualifier = promotion.get("qualifier")
        if qualifier:
            verdict = (
                "新模型胜出，占槽"
                if qualifier.get("passed")
                else "守擂成功，新模型未入池"
            )
            lines.append(
                f"- 满槽资格赛：{qualifier['games']} 局 vs 守擂模型 `{qualifier['opponent_id']}`，"
                f"胜 {qualifier['wins']} / 负 {qualifier['losses']} / 平 {qualifier['draws']}，"
                f"得分率 {qualifier['score']:.4f}（> 0.5 才占槽）→ {verdict}"
            )
        if not promotion.get("promoted", True):
            lines += [
                f"- 结果：资格赛落败，未纳入随机池（权重归档 `{promotion['new_policy_file']}`，"
                f"守擂模型 `{promotion.get('qualified_out_by')}` 留槽）",
                f"- manifest 备份：`{promotion['manifest_backup']}`",
            ]
        else:
            retired_ids = promotion.get("retired_ids") or []
            retired_scores = promotion.get("retired_scores") or []
            retired_parts = [
                f"`{rid}`"
                + (
                    f"（强度分 {retired_scores[index]:.4f}）"
                    if index < len(retired_scores) and retired_scores[index] is not None
                    else ""
                )
                for index, rid in enumerate(retired_ids)
            ]
            if retired_parts:
                retired_text = "、".join(retired_parts)
                if qualifier:
                    replace_line = f"- 资格赛胜出占槽，被替换的守擂旧模型：{retired_text}"
                elif report["protagonist"].get("specialist_hero"):
                    replace_line = f"- 同英雄专精迭代：{retired_text}"
                else:
                    replace_line = f"- 末位淘汰旧通用模型：{retired_text}"
            else:
                replace_line = "- 本次未淘汰旧模型（随机池 +1）"
            lines += [
                f"- 新模型：`{promotion['new_id']}` → `{promotion['new_policy_file']}`",
                replace_line,
                f"- manifest 备份：`{promotion['manifest_backup']}`",
                f"- 重启游戏服务后新随机池生效",
            ]
    lines += [
        "",
        "## 说明",
        "",
        "- 训练阶段每局对手从所选陪练中均匀抽取，陪练权重全程冻结，仅主角模型更新。",
        "- 评估阶段主角与陪练均使用部署温度 1.0；专精模型固定绑定英雄、技能随机。",
        "- 规则模型基线：每轮评估固定与 `berserker-rule`（狂战士规则，非池内训练模型、不参与训练/纳池/淘汰）对打，"
        "对应线上随机池里的固定规则对手；`--rule-eval-games` 可调（默认同 `--eval-games`，0 关闭），其评估对局计入汇总决策概率。",
        "- 镜像对决是新检查点与自身对打（检验无系统性先手偏差）；新旧自我对决是新检查点对训练前的自己。",
    ]
    shaping_settings = report.get("action_shaping") or {}
    if shaping_settings.get("enabled"):
        notes = []
        bonuses = shaping_settings.get("action_bonus") or {}
        if shaping_settings.get("action_bonus"):
            notes.append(
                "动作奖励强化只在训练期作用、不改游戏规则："
                + "；".join(
                    f"{action}（{ACTION_SUCCESS_RULES.get(action, '成功')}）+{float(bonuses[action]):g}"
                    for action in ACTION_NAMES
                    if float(bonuses.get(action, 0.0) or 0.0) != 0.0
                )
            )
        targets = shaping_settings.get("action_target") or {}
        if targets:
            notes.append(
                "动作预期训练只在训练期作用，把可用回合里的平均出现概率拉向目标："
                + "；".join(
                    f"{action} 目标 {float(targets[action]) * 100:.1f}%"
                    for action in ACTION_NAMES
                    if action in targets
                )
                + f"（辅助损失系数 {shaping_settings.get('action_target_coef', 1.0)}）"
            )
        if notes:
            lines.append("- 动作强化：" + "；".join(notes) + "。")
    if report.get("sparring_heroes_fixed"):
        lines.append(
            "- 训练陪练英雄："
            + "、".join(report["sparring_heroes_fixed"])
            + "（专精陪练在训练环境里也按自己的专精英雄出场，与评估一致）。"
        )
    lines.append("")
    return "\n".join(lines)


def write_reports(run_dir: Path, report: dict[str, Any]) -> tuple[Path, Path]:
    json_path = run_dir / "report.json"
    md_path = run_dir / "report.md"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    md_path.write_text(build_markdown_report(report), encoding="utf-8")
    return json_path, md_path


def print_console_summary(report: dict[str, Any]) -> None:
    print("\n" + "=" * 72)
    print(f"训练完成：{report['training']['episodes']} 局 / {report['training']['updates_run']} 次更新")
    print(f"新检查点：{report['training']['final_checkpoint']}")
    if report["training"].get("final_checkpoint_abs"):
        print(f"新检查点绝对路径：{report['training']['final_checkpoint_abs']}")
    print("-" * 72)
    print("对阵各陪练胜率：")
    for item in report["sparring_results"]:
        ci = item.get("wilson_95") or [0.0, 0.0]
        print(
            f"  vs {item['opponent_id']:<34s} {item['games']:>4d} 局  "
            f"胜 {item['wins']:>3d} 负 {item['losses']:>3d} 平 {item['draws']:>2d}  "
            f"胜率 {pct(item['win_rate'])}  得分率 {pct(item['score'])}  "
            f"CI [{pct(ci[0])}, {pct(ci[1])}]"
        )
    rule_baseline = report.get("rule_baseline")
    if rule_baseline:
        ci = rule_baseline.get("wilson_95") or [0.0, 0.0]
        print("规则模型基线（不参与训练/纳池）：")
        print(
            f"  vs {rule_baseline['opponent_id']:<34s} {rule_baseline['games']:>4d} 局  "
            f"胜 {rule_baseline['wins']:>3d} 负 {rule_baseline['losses']:>3d} 平 {rule_baseline['draws']:>2d}  "
            f"胜率 {pct(rule_baseline['win_rate'])}  得分率 {pct(rule_baseline['score'])}  "
            f"CI [{pct(ci[0])}, {pct(ci[1])}]"
        )
    print("自我博弈：")
    for label, key in (
        ("镜像对决（新 vs 新）", "mirror_new_vs_new"),
        ("新旧自我对决（新 vs 训练前自己）", "vs_initial_self"),
    ):
        item = report["self_play"][key]
        print(
            f"  {label:<34s} {item['games']:>4d} 局  "
            f"胜率 {pct(item['win_rate'])}  得分率 {pct(item['score'])}"
        )
    decisions = report["decision_probabilities"]
    print("各出招概率：" + "  ".join(
        f"{k}={pct(v)}" for k, v in decisions["action"]["rates"].items()
    ))
    buy = decisions["buy"]
    print(f"购买装备（共 {decisions['total_games']} 局，平均每局 {buy['buys_per_game']:.3f} 件）：")
    purchased = sorted(
        (
            (key, count, buy["per_game"].get(key, 0.0))
            for key, count in buy["counts"].items()
            if count > 0
        ),
        key=lambda entry: (-entry[1], entry[0]),
    )
    if purchased:
        print("  " + "  ".join(
            format_purchase_item(key, count, decisions["total_games"], rate)
            for key, count, rate in purchased
        ))
    else:
        print("  评估对局中没有购买任何装备")
    never_bought = [key for key, count in buy["counts"].items() if count <= 0]
    if never_bought:
        print("  未购买：" + "、".join(never_bought))
    shaping_info = report.get("action_shaping") or {}
    if shaping_info.get("enabled"):
        print(f"动作强化：{shaping_info.get('summary', '')}")
    print("=" * 72)


# ─────────────────────────── 主流程 ───────────────────────────


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="HeroBattle 一键训练：选定主角模型与冻结陪练，训练指定局数并产出报告"
    )
    p.add_argument("--protagonist", default="", help="随机池编号 / 模型 id / checkpoint 路径 / latest[N]；省略则交互选择")
    p.add_argument(
        "--sparring",
        nargs="*",
        default=None,
        help="陪练模型编号或 id 列表（编号列表 / 范围 / 模型 id / all = 除主角外全部）；省略则交互选择",
    )
    p.add_argument("--games", type=int, default=2000, help="训练对局数（默认 2000）")
    p.add_argument("--eval-games", type=int, default=200, help="每项评估对局数（默认 200）")
    p.add_argument(
        "--rule-eval-games",
        type=int,
        default=-1,
        help=(
            "评估阶段固定与狂战士规则模型 berserker-rule 的对局数"
            "（-1 默认 = 同 --eval-games；0 关闭；不影响训练与纳池）"
        ),
    )
    p.add_argument("--envs", type=int, default=64)
    p.add_argument("--horizon", type=int, default=4096)
    p.add_argument("--lr", type=float, default=5e-5)
    p.add_argument("--seed", type=int, default=20261221)
    p.add_argument("--device", choices=["auto", "cpu", "cuda"], default="cpu")
    p.add_argument("--out", default="", help="训练输出目录（默认 sim/runs/quick-<模型>-<时间>）")
    p.add_argument("--new-id", default="", help="纳入随机池时的新模型 id（默认 <base>-u<新update>）")
    p.add_argument(
        "--retire",
        default="",
        help=(
            "显式指定要替换的旧模型 id：专精必须同英雄专精；通用必须是通用模型且替换后其系列仍至少留 1 个"
            "（不能淘汰系列唯一模型）；指定后跳过满槽资格赛直接替换"
        ),
    )
    p.add_argument(
        "--qualifier-games",
        type=int,
        default=1000,
        help=(
            "通用模型满 4 槽纳池时的满槽资格赛局数（新模型 vs 守擂模型，得分率 > 0.5 才占槽）；"
            "默认 1000，0 表示关闭资格赛直接按末位淘汰替换；指定 --retire 时跳过资格赛"
        ),
    )
    p.add_argument(
        "--qualifier-opponent",
        default="",
        help=(
            "满槽资格赛自选守擂模型 id（必须为可守擂候选：旧通用模型且替换后其系列仍至少留 1 个）；"
            "默认自动取强度分最弱的末位候选（无评分排最后）；交互纳池时也会列出候选让你选择"
        ),
    )
    p.add_argument("--promote", action="store_true", help="训练完成后自动纳入随机池")
    p.add_argument("--no-promote", action="store_true", help="训练完成后不纳入随机池")
    p.add_argument("--yes", action="store_true", help="跳过开始前确认，并且只跑一轮后退出（非交互）")
    p.add_argument("--dry-run", action="store_true", help="只打印训练计划，不执行")
    p.add_argument(
        "--action-bonus",
        type=str,
        default="",
        help=(
            "动作奖励强化（不改规则）：如 3,0.03 或 3,0.03;4,0.04 或 all,0.02（多个动作用分号隔开），"
            "训练期动作“成功”时额外加奖励"
        ),
    )
    p.add_argument(
        "--pray-bonus",
        type=float,
        default=0.0,
        help="旧参数：--action-bonus pray=X 的简写（0 关闭）",
    )
    p.add_argument(
        "--action-target",
        type=str,
        default="",
        help=(
            "动作预期训练（仅训练期）：如 3,0.05 或 3,5%%;4,3%%（小数 / 百分数均可，多个动作用分号隔开），"
            "也可 all,0.05；把指定动作的平均出现概率拉向目标值"
        ),
    )
    p.add_argument(
        "--action-target-coef",
        type=float,
        default=None,
        help="--action-target 的辅助损失系数（默认 1.0）",
    )
    p.add_argument(
        "--pray-target",
        type=float,
        default=0.0,
        help="旧参数：等价于 --action-target pray=X（0..1，0 关闭）",
    )
    p.add_argument(
        "--pray-target-coef",
        type=float,
        default=None,
        help="旧参数：等价于 --action-target-coef",
    )
    p.add_argument(
        "--rename",
        default="",
        help="纳入随机池时的新模型基础名（如 tactician-v33 → 生成 tactician-v33-u<update>）；交互纳池时也会询问",
    )
    return p.parse_args()


def print_training_plan(
    profile: dict[str, Any],
    sparring: list[dict[str, Any]],
    run_dir: Path,
    args: argparse.Namespace,
    train_cmd: list[str],
    *,
    shaping: dict[str, Any],
) -> None:
    print("\n" + "=" * 72)
    print("一键训练计划")
    print("=" * 72)
    print(f"主角模型：{profile['id']}（{profile['family_label']}，update {profile['update']}）")
    print(f"主角检查点：{rel_path(profile['checkpoint_path'])}")
    print(f"冻结陪练（{len(sparring)} 个）：{', '.join(entry['id'] for entry in sparring)}")
    fixed_heroes = [
        f"{entry['id']}→{entry['specialist_hero']}"
        for entry in sparring
        if entry.get("specialist_hero")
    ]
    if fixed_heroes:
        print("陪练英雄固定：" + "、".join(fixed_heroes))
    print(f"训练局数：{args.games} 局（target-games，达到后停止）")
    rule_eval_games = resolve_rule_eval_games(args)
    rule_eval_text = (
        f" + 狂战士规则基线（berserker-rule）{rule_eval_games} 局"
        if rule_eval_games > 0
        else ""
    )
    print(
        f"评估：每个陪练 {args.eval_games} 局{rule_eval_text} + 镜像对决 + 新旧自我对决"
    )
    if has_action_shaping(shaping):
        print(f"动作强化：{describe_action_shaping(shaping)}")
    else:
        print("动作强化：未启用（普通训练）")
    print(f"输出目录：{rel_path(run_dir)}")
    if args.dry_run:
        print("训练命令：\n  " + " ".join(train_cmd))


def run_training_session(
    args: argparse.Namespace,
    profile: dict[str, Any],
    sparring: list[dict[str, Any]],
    *,
    run_dir: Path,
    ts: str = "",
    repo_dir: Path = REPO_DIR,
    pool_dir: Path = POOL_DIR,
    manifest_path: Path = MANIFEST_PATH,
    auto_promote: bool | None = None,
) -> dict[str, Any]:
    """执行一轮完整流程：训练 → 评估 → 报告 → 询问纳池，返回本轮摘要。"""
    ts = ts or time.strftime("%Y%m%d-%H%M%S")
    train_dir = run_dir
    eval_dir = run_dir / "eval"
    train_cmd = build_train_command(profile, sparring, train_dir, args, repo_dir)
    shaping = action_config_from_args(args)

    run_dir.mkdir(parents=True, exist_ok=True)
    eval_dir.mkdir(parents=True, exist_ok=True)
    print(f"\n[1/3] 开始训练（输出 {rel_path(run_dir, repo_dir)}）…")
    train_started = time.time()
    run_streaming(train_cmd, repo_dir)
    train_elapsed = round(time.time() - train_started, 2)
    train_metrics_path = run_dir / "metrics.jsonl"
    metrics = [
        json.loads(line)
        for line in train_metrics_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not metrics:
        raise SystemExit("训练未产出 metrics.jsonl")
    last_metrics = metrics[-1]
    final_update = int(last_metrics["update"])
    trained_episodes = int(
        last_metrics.get(
            "total_episodes", sum(int(m.get("episodes_batch") or 0) for m in metrics)
        )
    )
    final_checkpoint = run_dir / f"ckpt_{final_update:04d}.pt"
    if not final_checkpoint.exists():
        final_checkpoint = run_dir / "latest.pt"
    if not final_checkpoint.exists():
        raise SystemExit("找不到训练完成后的新检查点")

    # 4. 评估
    print(f"\n[2/3] 评估新检查点 {rel_path(final_checkpoint, repo_dir)} …")
    sparring_results: list[dict[str, Any]] = []
    eval_reports: list[dict[str, Any]] = []
    for index, opponent in enumerate(sparring):
        safe_opponent = re.sub(r"[^0-9A-Za-z_\-]+", "_", opponent["id"])
        out_json = eval_dir / f"vs_{safe_opponent}.json"
        print(f"  对阵 {opponent['id']}（{args.eval_games} 局）…", flush=True)
        rep = evaluate_match(
            profile,
            opponent,
            final_checkpoint,
            out_json,
            games=args.eval_games,
            seed=args.seed + 101 + index * 17,
            repo_dir=repo_dir,
            device=args.device,
        )
        eval_reports.append(rep)
        sparring_results.append(summarize_match(rep, opponent))

    # 规则模型基线：固定多打一项 vs berserker-rule（线上随机池的内置规则对手，不参与训练/纳池）
    rule_eval_games = resolve_rule_eval_games(args)
    rule_opponent = make_rule_opponent()
    rule_report: dict[str, Any] | None = None
    if rule_eval_games > 0:
        print(
            f"  对阵 {RULE_OPPONENT_ID}（{RULE_OPPONENT_LABEL}规则基线，{rule_eval_games} 局）…",
            flush=True,
        )
        rule_report = evaluate_match(
            profile,
            rule_opponent,
            final_checkpoint,
            eval_dir / "vs_berserker_rule.json",
            games=rule_eval_games,
            seed=args.seed + 1001,
            repo_dir=repo_dir,
            device=args.device,
        )
        eval_reports.append(rule_report)

    mirror_opponent = {
        "id": "self-mirror",
        "checkpoint_path": final_checkpoint,
        "specialist_hero": profile["specialist_hero"],
    }
    print(f"  镜像对决（新模型 vs 新模型，{args.eval_games} 局）…", flush=True)
    mirror_report = evaluate_match(
        profile,
        mirror_opponent,
        final_checkpoint,
        eval_dir / "self_mirror.json",
        games=args.eval_games,
        seed=args.seed + 101 + len(sparring) * 17,
        repo_dir=repo_dir,
        device=args.device,
    )
    initial_opponent = {
        "id": "initial-self",
        "checkpoint_path": profile["checkpoint_path"],
        "specialist_hero": profile["specialist_hero"],
    }
    print(f"  新旧自我对决（新模型 vs 训练前自己，{args.eval_games} 局）…", flush=True)
    initial_report = evaluate_match(
        profile,
        initial_opponent,
        final_checkpoint,
        eval_dir / "self_initial.json",
        games=args.eval_games,
        seed=args.seed + 101 + (len(sparring) + 1) * 17,
        repo_dir=repo_dir,
        device=args.device,
    )
    eval_reports.extend([mirror_report, initial_report])
    total_eval_games = sum(int(rep.get("games") or 0) for rep in eval_reports)
    decision_probabilities = aggregate_decisions(eval_reports)

    # 5. 生成报告
    print("\n[3/3] 生成训练报告…")
    last_metrics_compact = {
        key: last_metrics.get(key)
        for key in (
            "update",
            "episodes_batch",
            "total_episodes",
            "win_rate_batch",
            "win_rate_total",
            "entropy",
            "approx_kl",
            "buy_rate",
            "buys_per_round",
            "pray_rate",
            "pray_prob",
            "action_target_probs",
        )
    }
    report: dict[str, Any] = {
        "title": "英雄对决 · 一键训练报告",
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "protagonist": {
            "id": profile["id"],
            "source_checkpoint": rel_path(profile["checkpoint_path"], repo_dir),
            "family_label": profile["family_label"],
            "moe": profile["moe"],
            "specialist_hero": profile["specialist_hero"] or None,
            "hidden_sizes": profile["hidden_sizes"],
            "update": profile["update"],
        },
        "training": {
            "games_target": args.games,
            "episodes": trained_episodes,
            "updates_run": len(metrics),
            "start_update": profile["update"],
            "final_update": final_update,
            "duration_sec": train_elapsed,
            "final_checkpoint": rel_path(final_checkpoint, repo_dir),
            "final_checkpoint_abs": str(final_checkpoint),
            "latest_checkpoint": rel_path(run_dir / "latest.pt", repo_dir),
            "resume_command": build_resume_command(
                rel_path(final_checkpoint, repo_dir), args
            ),
            "sparring_ids": [entry["id"] for entry in sparring],
            "hyperparams": {
                "envs": args.envs,
                "horizon": args.horizon,
                "lr": args.lr,
                "seed": args.seed,
                "device": args.device,
                "minibatch": 512 if max(profile["hidden_sizes"]) >= 256 else 256,
                "anchor_prob": 1.0,
                "random_prob": 0.0,
                "snapshot_every": 0,
                "action_bonus": shaping["action_bonus"],
                "pray_bonus": float(shaping["action_bonus"].get("pray", 0.0) or 0.0),
                "action_target": shaping["action_target"],
                "action_target_coef": shaping["action_target_coef"],
                "rule_eval_games": rule_eval_games,
            },
            "sparring_heroes": {
                str(entry["id"]): entry.get("specialist_hero") or None
                for entry in sparring
                if entry.get("specialist_hero")
            },
            "last_update_metrics": last_metrics_compact,
            "curve": [
                {
                    key: m.get(key)
                    for key in (
                        "update",
                        "episodes_batch",
                        "total_episodes",
                        "win_rate_batch",
                        "win_rate_total",
                        "entropy",
                        "buy_rate",
                        "buys_per_round",
                        "pray_rate",
                        "pray_prob",
                        "action_target_probs",
                        "elapsed_sec",
                    )
                }
                for m in metrics
            ],
        },
        "action_shaping": {
            "enabled": has_action_shaping(shaping),
            "summary": describe_action_shaping(shaping),
            "action_bonus": shaping["action_bonus"],
            "action_target": shaping["action_target"],
            "action_target_coef": shaping["action_target_coef"],
        },
        "sparring_heroes_fixed": [
            f"{entry['id']}→{entry['specialist_hero']}"
            for entry in sparring
            if entry.get("specialist_hero")
        ],
        "sparring_results": sparring_results,
        "rule_baseline": (
            {
                **summarize_match(rule_report, rule_opponent),
                "rule_id": RULE_OPPONENT_ID,
                "label": RULE_OPPONENT_LABEL,
                "games_configured": rule_eval_games,
            }
            if rule_report is not None
            else None
        ),
        "self_play": {
            "mirror_new_vs_new": summarize_match(mirror_report, mirror_opponent),
            "vs_initial_self": summarize_match(initial_report, initial_opponent),
        },
        "decision_probabilities": decision_probabilities,
        "total_eval_games": total_eval_games,
        "eval_reports": [
            rel_path(path, repo_dir) for path in sorted(eval_dir.glob("*.json"))
        ],
        "run_dir": rel_path(run_dir, repo_dir),
        "report_markdown": rel_path(run_dir / "report.md", repo_dir),
        "report_json": rel_path(run_dir / "report.json", repo_dir),
    }
    json_path, md_path = write_reports(run_dir, report)
    print_console_summary(report)
    print(f"报告已写入：{rel_path(json_path, repo_dir)} / {rel_path(md_path, repo_dir)}")

    # 6. 询问是否纳入随机池
    do_promote = False
    if auto_promote is True:
        do_promote = True
    elif auto_promote is False:
        do_promote = False
    else:
        entries = load_pool_entries(repo_dir)
        try:
            retire_hint = build_retire_hint(
                profile,
                entries,
                repo_dir,
                args.retire,
                qualifier_games=int(getattr(args, "qualifier_games", 0) or 0),
            )
            answer = input(
                f"\n是否将新检查点纳入当前人机对战随机池（{retire_hint}）？[y/N]: "
            ).strip().lower()
            do_promote = answer in ("y", "yes", "是", "好", "纳入")
        except EOFError:
            do_promote = False
            print("\n未检测到交互输入，默认不纳入随机池（新检查点与报告已保留）")

    promotion: dict[str, Any] | None = None
    renamed_base = str(getattr(args, "rename", "") or "").strip()
    if do_promote and auto_promote is None and not str(getattr(args, "new_id", "") or ""):
        default_base = str(profile.get("base_id") or profile.get("id") or "model")
        suggested = suggest_next_base_name(default_base)
        default_id = resolve_renamed_model_id(renamed_base or default_base, final_update)
        try:
            answer = input(
                f"\n新模型名（直接回车沿用，新 id = {default_id}；"
                f"可改基础名如输入 {suggested or '新名字'} → "
                f"{resolve_renamed_model_id(suggested or default_base, final_update)}）: "
            ).strip()
        except EOFError:
            answer = ""
        if answer:
            renamed_base = answer
    qualifier_games = int(getattr(args, "qualifier_games", 0) or 0)
    qualifier_opponent_id = str(getattr(args, "qualifier_opponent", "") or "")
    if (
        do_promote
        and auto_promote is None
        and qualifier_games > 0
        and not str(getattr(args, "retire", "") or "")
        and not profile.get("specialist_hero")
    ):
        probe = {
            "id": str(profile.get("id") or ""),
            "family": str(profile.get("family") or ""),
        }
        candidates = qualifier_candidates(probe, load_pool_entries(repo_dir), repo_dir)
        if candidates:
            if not qualifier_opponent_id:
                print(
                    f"\n通用池满 {GENERAL_SLOT_LIMIT} 槽：可选守擂模型（旧通用模型；"
                    "替换后其系列仍至少留 1 个，不要求与新模型同系列）："
                )
                for index, (entry, score) in enumerate(candidates, start=1):
                    score_text = (
                        f"强度分 {score:.4f}" if score is not None else "无强度评分"
                    )
                    print(f"  {index}. {entry['id']}（{score_text}）")
                while True:
                    try:
                        raw_opponent = input(
                            f"选择守擂模型（编号 / 模型 id；直接回车 = 末位候选 {candidates[0][0]['id']}）: "
                        ).strip()
                    except EOFError:
                        raw_opponent = ""
                        break
                    try:
                        qualifier_opponent_id = resolve_qualifier_choice(
                            raw_opponent, candidates
                        )
                    except ValueError as exc:
                        print(f"  {exc}")
                        continue
                    break
            chosen_id = qualifier_opponent_id or str(candidates[0][0]["id"])
            try:
                raw_games = input(
                    f"\n新模型需先与守擂模型 {chosen_id} 打资格赛"
                    "（胜者占槽，守擂成功则新模型不入池）\n"
                    f"资格赛局数（直接回车 = {qualifier_games}；"
                    "输入 0 = 跳过资格赛，直接替换该守擂模型）: "
                ).strip()
            except EOFError:
                raw_games = ""
            if raw_games:
                try:
                    qualifier_games = max(0, int(raw_games))
                except ValueError:
                    print(f"  无法识别，沿用默认 {qualifier_games} 局")
    if do_promote:
        print("\n正在纳入随机池…")
        promotion = promote_to_pool(
            repo_dir=repo_dir,
            pool_dir=pool_dir,
            manifest_path=manifest_path,
            profile=profile,
            final_checkpoint=final_checkpoint,
            final_update=final_update,
            run_dir=run_dir,
            report_rel=rel_path(json_path, repo_dir),
            protagonist_id=profile["id"],
            sparring_ids=[entry["id"] for entry in sparring],
            trained_episodes=trained_episodes,
            trained_updates=len(metrics),
            requested_new_id=args.new_id,
            requested_new_base=renamed_base,
            requested_retire_id=args.retire,
            requested_opponent_id=qualifier_opponent_id,
            ts=ts,
            qualifier_games=qualifier_games,
            qualifier_seed=args.seed + 909,
            device=args.device,
        )
        report["promotion"] = promotion
        write_reports(run_dir, report)
        retired_ids = promotion.get("retired_ids") or []
        retired_scores = promotion.get("retired_scores") or []
        retired_text = "、".join(
            str(rid)
            + (
                f"（强度分 {retired_scores[index]:.4f}）"
                if index < len(retired_scores) and retired_scores[index] is not None
                else ""
            )
            for index, rid in enumerate(retired_ids)
        )
        if promotion.get("promoted", True):
            print(f"已纳入随机池：{promotion['new_id']}（{promotion['new_policy_file']}）")
            if retired_text:
                if promotion.get("qualifier"):
                    replace_label = (
                        "资格赛胜出，已替换守擂旧模型（守擂模型被淘汰）"
                    )
                elif report["protagonist"].get("specialist_hero"):
                    replace_label = "已替换同英雄旧专精"
                else:
                    replace_label = "已替换末位旧通用模型"
                print(f"{replace_label}：{retired_text}")
            else:
                print("本次未淘汰旧模型（随机池 +1）")
            print("提示：重启游戏服务后新随机池生效。")
        else:
            print(
                f"资格赛未通过，未纳入随机池：{promotion['new_id']}"
                f"（权重已归档 {promotion['new_policy_file']}；"
                f"守擂模型 {promotion.get('qualified_out_by')} 留槽）"
            )
            print(f"新检查点与训练报告仍保留在：{rel_path(run_dir, repo_dir)}")
            print("继续训练可把新检查点作为主角：")
            print(f"  {build_resume_command(rel_path(final_checkpoint, repo_dir), args)}")
    else:
        print("\n未纳入随机池；新检查点与训练报告已保留在本次运行目录（sim/runs/ 不进入 git）。")
        print("继续训练无需回到原模型，直接以上次新检查点为主角：")
        print(f"  {build_resume_command(rel_path(final_checkpoint, repo_dir), args)}")
        print("（或交互运行时在下一步菜单选 1 / 在主角选择处输入 latest）")
        print(f"报告与检查点目录：{rel_path(run_dir, repo_dir)}")

    return {
        "profile": profile,
        "sparring": list(sparring),
        "run_dir": run_dir,
        "ts": ts,
        "final_checkpoint": final_checkpoint,
        "final_update": final_update,
        "report": report,
        "json_path": json_path,
        "md_path": md_path,
        "promotion": promotion,
    }


def main() -> None:
    args = parse_args()
    if args.promote and args.no_promote:
        raise SystemExit("--promote 与 --no-promote 不能同时使用")
    if args.games <= 0:
        raise SystemExit("--games 必须大于 0")
    if args.eval_games <= 0:
        raise SystemExit("--eval-games 必须大于 0")
    if args.qualifier_games < 0:
        raise SystemExit("--qualifier-games 不能小于 0")
    if args.rule_eval_games < -1:
        raise SystemExit("--rule-eval-games 不能小于 -1")

    repo_dir = REPO_DIR
    pool_dir = POOL_DIR
    manifest_path = MANIFEST_PATH
    # 带 --yes / --promote / --no-promote / --dry-run 时按脚本一次性执行并退出；
    # 纯交互运行时训练+纳池询问后进入菜单，可继续训练无需重启脚本。
    interactive = not (args.yes or args.promote or args.no_promote or args.dry_run)
    shaping_config = action_config_from_args(args)
    apply_action_config(args, shaping_config)
    shaping_from_cli = has_action_shaping(shaping_config)
    auto_promote: bool | None = (
        True if args.promote else False if args.no_promote else None
    )
    last_session: dict[str, Any] | None = None
    next_action = "new"
    round_index = 0

    while True:
        if next_action == "continue" and last_session is not None:
            protagonist_entry = None
            protagonist_path = last_session["final_checkpoint"]
            profile = infer_model_profile(None, protagonist_path, repo_dir)
            sparring = list(last_session["sparring"])
            print(
                f"\n以上次新检查点继续训练：{rel_path(protagonist_path, repo_dir)}"
                f"（{profile['id']}，update {profile['update']}）"
            )
        else:
            entries = load_pool_entries(repo_dir)
            if not entries:
                raise SystemExit("随机池 manifest 为空，无法选择主角模型")
            if args.protagonist:
                try:
                    protagonist_entry, protagonist_path = resolve_protagonist_spec(
                        args.protagonist, entries, repo_dir
                    )
                except (ValueError, FileNotFoundError) as exc:
                    raise SystemExit(str(exc))
            else:
                protagonist_entry, protagonist_path = choose_protagonist_interactive(entries)
            profile = infer_model_profile(protagonist_entry, protagonist_path, repo_dir)
            excluded_id = protagonist_entry["id"] if protagonist_entry else None
            if args.sparring is not None:
                try:
                    sparring = resolve_sparring_spec(args.sparring, entries, excluded_id)
                except ValueError as exc:
                    raise SystemExit(str(exc))
            else:
                sparring = choose_sparring_interactive(entries, protagonist_entry)
            if interactive and not shaping_from_cli:
                try:
                    shaping_config = choose_action_shaping_interactive(shaping_config)
                except (EOFError, KeyboardInterrupt):
                    print("\n已退出")
                    return
                shaping_config = apply_action_config(args, shaping_config)

        ts = time.strftime("%Y%m%d-%H%M%S")
        if args.out:
            out_base = Path(args.out).expanduser().resolve()
            # 交互循环里 --out 也固定时，后续轮次自动加子目录，避免覆盖上一轮
            run_dir = out_base if round_index == 0 else out_base / f"round-{round_index + 1}"
        else:
            run_dir = repo_dir / "sim" / "runs" / f"quick-{profile['base_id']}-{ts}"
        round_index += 1
        try:
            train_cmd = build_train_command(profile, sparring, run_dir, args, repo_dir)
        except ValueError as exc:
            raise SystemExit(str(exc))
        print_training_plan(
            profile, sparring, run_dir, args, train_cmd, shaping=shaping_config
        )
        if args.dry_run:
            print("（--dry-run：仅打印计划，不执行）")
            return

        cancelled = False
        if not args.yes:
            try:
                answer = input("开始训练？[Y/n]: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                print("\n已退出")
                return
            if answer in ("n", "no", "否"):
                print("已取消本次训练")
                cancelled = True

        if not cancelled:
            last_session = run_training_session(
                args,
                profile,
                sparring,
                run_dir=run_dir,
                ts=ts,
                repo_dir=repo_dir,
                pool_dir=pool_dir,
                manifest_path=manifest_path,
                auto_promote=auto_promote,
            )

        if not interactive:
            return

        choice = ""
        while True:
            try:
                choice = prompt_next_step()
            except (EOFError, KeyboardInterrupt):
                print("\n已退出")
                return
            if choice == "report":
                if last_session is None:
                    print("还没有可查看的训练报告")
                    continue
                print(
                    f"\n报告：{rel_path(last_session['md_path'], repo_dir)}\n"
                    f"检查点：{rel_path(last_session['final_checkpoint'], repo_dir)}"
                )
                print_console_summary(last_session["report"])
                continue
            break
        if choice == "exit":
            print("已退出。")
            return
        if choice == "continue" and last_session is not None:
            next_action = "continue"
        else:
            next_action = "new"


if __name__ == "__main__":
    main()
