from __future__ import annotations

from sim.bridge import WorkerBridge
from sim.observation_schema import (
    FEATURE_SIZE,
    LEGACY_FEATURE_SIZE,
    OPP_SKILL_READY_INDEX,
    SELF_SKILL_READY_INDEX,
    upgrade_observation,
)


def test_python_and_node_feature_schemas_match():
    with WorkerBridge() as bridge:
        meta = bridge.meta()

    assert meta["feature_size"] == FEATURE_SIZE == 41
    assert len(meta["feature_names"]) == FEATURE_SIZE
    assert meta["feature_names"][4] == "self_skill_cd_norm"
    assert meta["feature_names"][23] == "opp_skill_cd_norm"
    assert meta["feature_names"][SELF_SKILL_READY_INDEX:] == [
        "self_skill_ready",
        "opp_skill_ready",
    ]
    assert OPP_SKILL_READY_INDEX == 40


def test_legacy_observation_upgrade_derives_ready_flags_from_cooldown():
    legacy = [0.0] * LEGACY_FEATURE_SIZE
    legacy[4] = 0.2
    legacy[23] = 0.0

    upgraded = upgrade_observation(legacy)

    assert upgraded.shape == (FEATURE_SIZE,)
    assert upgraded[SELF_SKILL_READY_INDEX] == 0.0
    assert upgraded[OPP_SKILL_READY_INDEX] == 1.0
