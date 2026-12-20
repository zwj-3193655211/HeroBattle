from __future__ import annotations

from sim.bridge import WorkerBridge
from sim.observation_schema import (
    BUY_SLOT_FEATURE_INDEX,
    FEATURE_SIZE,
    LEGACY_FEATURE_SIZE,
    OPP_SKILL_READY_INDEX,
    SELF_SKILL_READY_INDEX,
    V41_FEATURE_SIZE,
    upgrade_observation,
)


def test_python_and_node_feature_schemas_match():
    with WorkerBridge() as bridge:
        meta = bridge.meta()

    assert meta["feature_size"] == FEATURE_SIZE == 96
    assert meta["max_buys_per_round"] == 4
    assert len(meta["feature_names"]) == FEATURE_SIZE
    assert meta["feature_names"][4] == "self_skill_cd_norm"
    assert meta["feature_names"][23] == "opp_skill_cd_norm"
    names = meta["feature_names"]
    assert names[SELF_SKILL_READY_INDEX] == "self_skill_ready"
    assert names[OPP_SKILL_READY_INDEX] == "opp_skill_ready"
    assert names[V41_FEATURE_SIZE:] == [
        *[
            f"{side}_{name}"
            for side in ("self", "opp")
            for name in (
                *[f"last_action_{action}" for action in ("attack", "skill", "pray", "heal", "block")],
                *[f"action_rate_{action}" for action in ("attack", "skill", "pray", "heal", "block")],
                "skill_cast_rate",
                *[f"equip_{index}" for index in range(9)],
                "buy_count_norm",
                *[f"skill_{index}" for index in range(6)],
            )
        ],
        "self_buy_slot_norm",
    ]
    assert names[BUY_SLOT_FEATURE_INDEX] == "self_buy_slot_norm"
    assert BUY_SLOT_FEATURE_INDEX == 95
    assert OPP_SKILL_READY_INDEX == 40


def test_legacy_observation_upgrade_derives_ready_flags_from_cooldown():
    legacy = [0.0] * LEGACY_FEATURE_SIZE
    legacy[4] = 0.2
    legacy[23] = 0.0

    upgraded = upgrade_observation(legacy)

    assert upgraded.shape == (FEATURE_SIZE,)
    assert upgraded[SELF_SKILL_READY_INDEX] == 0.0
    assert upgraded[OPP_SKILL_READY_INDEX] == 1.0
    assert float(upgraded[V41_FEATURE_SIZE:].sum()) == 0.0


def test_v41_observation_upgrade_preserves_skill_ready_and_zero_fills_history():
    old = [0.25] * V41_FEATURE_SIZE
    old[SELF_SKILL_READY_INDEX] = 1.0
    old[OPP_SKILL_READY_INDEX] = 0.0

    upgraded = upgrade_observation(old)

    assert upgraded.shape == (FEATURE_SIZE,)
    assert upgraded[SELF_SKILL_READY_INDEX] == 1.0
    assert upgraded[OPP_SKILL_READY_INDEX] == 0.0
    assert float(upgraded[V41_FEATURE_SIZE:].sum()) == 0.0
