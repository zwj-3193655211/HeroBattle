"""MoE 策略网络测试：路由正确性、梯度隔离、checkpoint 往返与导出结构。"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import numpy as np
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


def build_model(expert_hidden: int = 4) -> MoEActorCritic:
    torch.manual_seed(20261219)
    return MoEActorCritic(
        obs_dim=OBS_DIM,
        action_dim=5,
        buy_dim=10,
        hidden_sizes=[8],
        expert_hidden=expert_hidden,
        experts=[{"hero": hero, "trait": trait} for hero, trait in HERO_TRAITS],
        trait_ids=TRAIT_IDS,
        trait_columns=TRAIT_COLUMNS,
    )


def make_obs(hero_index: int) -> torch.Tensor:
    obs = torch.zeros(1, OBS_DIM)
    _hero, trait = HERO_TRAITS[hero_index]
    obs[0, TRAIT_COLUMNS[TRAIT_IDS.index(trait)]] = 1.0
    obs[0, 0] = 0.8  # 任意非零特征，保证主干输出不是全零
    return obs


def test_moe_routes_to_matching_expert():
    model = build_model()
    model.eval()
    for hero_index, (_hero, trait) in enumerate(HERO_TRAITS):
        obs = make_obs(hero_index)
        with torch.no_grad():
            action, buy, value = model(obs)
            trunk = model.trunk(obs)
            expert_action, expert_buy = model.experts[hero_index](trunk)
        assert torch.allclose(action, expert_action, atol=1e-6), hero_index
        assert torch.allclose(buy, expert_buy, atol=1e-6), hero_index
        assert value.shape == (1,)


def test_moe_only_routed_expert_receives_gradient():
    model = build_model()
    obs = make_obs(2)  # 法师 → arcane 专家
    action, _buy, _value = model(obs)
    action.sum().backward()
    for index, expert in enumerate(model.experts):
        grad = expert.action.weight.grad
        if index == 2:
            assert grad is not None and torch.any(grad != 0)
        else:
            assert grad is None or torch.all(grad == 0), index
    assert model.trunk[0].weight.grad is not None


def test_moe_checkpoint_roundtrip_and_export_shape():
    model = build_model()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "ckpt_0001.pt"
        save_checkpoint(
            path,
            model,
            feature_names=[f"f{i}" for i in range(OBS_DIM)],
            actions=["attack", "skill", "pray", "heal", "block"],
            items=[f"item{i}" for i in range(9)],
            update=1,
        )
        loaded, payload = load_checkpoint(path)
        assert isinstance(loaded, MoEActorCritic)
        assert payload["config"]["arch"] == "moe"
        assert loaded.config() == model.config()
        obs = make_obs(4)
        model.eval()
        loaded.eval()
        with torch.no_grad():
            assert torch.allclose(model(obs)[0], loaded(obs)[0], atol=1e-6)

        # 导出结构：主干 + 每英雄专家（hidden/action/buy）+ 共享 value 头
        export = {
            "architecture": {
                "arch": "moe",
                "expert_hidden": model.expert_hidden,
                "trait_ids": list(model.trait_ids),
                "trait_columns": list(model.trait_columns),
            },
            "trunk": [{"weight": [], "bias": []}],
            "experts": [
                {"hero": meta["hero"], "trait": meta["trait"]} for meta in model.expert_meta
            ],
            "heads": {"value": {"weight": [], "bias": []}},
        }
        assert len(export["experts"]) == len(HERO_TRAITS)
        assert export["architecture"]["trait_columns"] == TRAIT_COLUMNS
        json.dumps(export, ensure_ascii=False)


def test_moe_rejects_mismatched_expert_count():
    try:
        MoEActorCritic(
            obs_dim=OBS_DIM,
            action_dim=5,
            buy_dim=10,
            hidden_sizes=[8],
            expert_hidden=4,
            experts=[{"hero": "圣骑士", "trait": "guard"}],
            trait_ids=TRAIT_IDS,
            trait_columns=TRAIT_COLUMNS,
        )
    except ValueError:
        return
    raise AssertionError("专家数量与特性列数量不一致时应当报错")


def test_moe_forward_is_deterministic_per_hero():
    model = build_model()
    model.eval()
    obs = make_obs(0)
    with torch.no_grad():
        first = model(obs)[0]
        second = model(obs)[0]
    assert torch.allclose(first, second)
    other = make_obs(1)
    with torch.no_grad():
        assert not torch.allclose(first, model(other)[0])
    assert np.isfinite(model(obs)[0].detach().numpy()).all()
