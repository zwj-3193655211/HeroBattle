"""合并脚本测试：主干/value 取自基线，各专家头取自对应英雄的专精 checkpoint。"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

import torch

REPO_DIR = Path(__file__).resolve().parent.parent
if str(REPO_DIR) not in sys.path:
    sys.path.insert(0, str(REPO_DIR))

from sim.moe_model import MoEActorCritic
from sim.ppo_model import load_checkpoint, save_checkpoint

TRAIT_IDS = ["ironwall", "guard", "graze", "arcane", "frenzy", "grace", "deadly"]
HERO_TRAITS = [
    ("圣骑士", "guard"),
    ("游侠", "graze"),
    ("法师", "arcane"),
    ("狂战士", "frenzy"),
    ("牧师", "grace"),
    ("刺客", "deadly"),
    ("战士", "ironwall"),
]
OBS_DIM = 41
TRAIT_COLUMNS = list(range(12, 19))
FEATURES = [f"f{i}" for i in range(OBS_DIM)]
ACTIONS = ["attack", "skill", "pray", "heal", "block"]
ITEMS = [f"item{i}" for i in range(9)]


def build_model(seed: int) -> MoEActorCritic:
    torch.manual_seed(seed)
    return MoEActorCritic(
        obs_dim=OBS_DIM,
        action_dim=5,
        buy_dim=10,
        hidden_sizes=[8],
        expert_hidden=4,
        experts=[{"hero": hero, "trait": trait} for hero, trait in HERO_TRAITS],
        trait_ids=TRAIT_IDS,
        trait_columns=TRAIT_COLUMNS,
    )


def write_ckpt(path: Path, model: MoEActorCritic, update: int) -> None:
    save_checkpoint(
        path,
        model,
        feature_names=FEATURES,
        actions=ACTIONS,
        items=ITEMS,
        update=update,
    )


def test_merge_takes_trunk_from_base_and_experts_from_each_run():
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        base = build_model(1)
        write_ckpt(tmp_dir / "base.pt", base, 100)

        expert_models = []
        expert_paths = []
        for index, (hero, _trait) in enumerate(HERO_TRAITS):
            model = build_model(100 + index)
            # 只让对应专家与主干带上可辨识的偏移
            with torch.no_grad():
                model.experts[index].action.bias.fill_(float(index + 1))
                model.trunk[0].bias.fill_(0.5)
            expert_models.append(model)
            path = tmp_dir / f"expert-{index}.pt"
            write_ckpt(path, model, 200)
            expert_paths.append(path)

        out = tmp_dir / "merged.pt"
        cmd = [
            sys.executable,
            str(REPO_DIR / "sim" / "merge_moe_experts.py"),
            "--base",
            str(tmp_dir / "base.pt"),
            "--out",
            str(out),
            "--update",
            "300",
        ]
        for (hero, _trait), path in zip(HERO_TRAITS, expert_paths):
            cmd += ["--expert", f"{hero}={path}"]
        proc = subprocess.run(
            cmd, cwd=REPO_DIR, capture_output=True, text=True, encoding="utf-8", errors="replace"
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr

        merged, payload = load_checkpoint(out, map_location="cpu")
        assert payload.get("update") == 300
        base_state = base.state_dict()
        merged_state = merged.state_dict()
        expert_state = expert_models[0].state_dict()

        # 主干与 value 头来自基线
        for key in base_state:
            if key.startswith("trunk.") or key.startswith("value_head."):
                assert torch.allclose(merged_state[key], base_state[key]), key
        # 第 0 个专家来自第 0 份专精 checkpoint
        for key in base_state:
            if key.startswith("experts.0."):
                assert torch.allclose(merged_state[key], expert_state[key]), key
        # 路由缓冲保持不变
        assert torch.allclose(merged_state["routing"], base_state["routing"])


def test_merge_requires_every_hero():
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        write_ckpt(tmp_dir / "base.pt", build_model(1), 100)
        cmd = [
            sys.executable,
            str(REPO_DIR / "sim" / "merge_moe_experts.py"),
            "--base",
            str(tmp_dir / "base.pt"),
            "--out",
            str(tmp_dir / "merged.pt"),
            "--expert",
            f"圣骑士={tmp_dir / 'base.pt'}",
        ]
        proc = subprocess.run(
            cmd, cwd=REPO_DIR, capture_output=True, text=True, encoding="utf-8", errors="replace"
        )
        assert proc.returncode != 0
        assert "缺少这些英雄的专家 checkpoint" in (proc.stdout + proc.stderr)
