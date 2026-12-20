from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from sim.human_data import load_human_dataset, normalize_features
from sim.observation_schema import FEATURE_SIZE
from sim.scripted_counter import (
    ATTACK,
    BLOCK,
    BUY_NONE,
    BUY_PLATE_ARMOR,
    BUY_TITAN_HEART,
    PRAY,
    SKILL,
    choose_counter_action,
    choose_counter_buy,
    scripted_counter_actions,
)


def make_obs(round_num: float = 1.0, overrides: dict[int, float] | None = None) -> np.ndarray:
    obs = np.zeros(39, dtype=np.float32)
    obs[0] = 0.85
    obs[1] = 0.28
    obs[3] = 1000.0 / 1500.0
    obs[6] = 180.0 / 200.0
    obs[8] = 225.0 / 300.0
    obs[19] = 0.70
    obs[38] = round_num / 30.0
    for idx, value in (overrides or {}).items():
        obs[int(idx)] = value
    return obs


class ScriptedCounterTest(unittest.TestCase):
    def setUp(self) -> None:
        self.rng = np.random.default_rng(20261218)

    def test_does_not_buy_during_early_phase(self) -> None:
        obs = make_obs(round_num=3.0, overrides={3: 1100.0 / 1500.0})
        mask = np.ones(10, dtype=np.float32)
        self.assertEqual(choose_counter_buy(obs, mask, self.rng), BUY_NONE)

    def test_buys_late_survival_and_god_gear(self) -> None:
        mask = np.ones(10, dtype=np.float32)
        plate_obs = make_obs(round_num=12.0, overrides={3: 800.0 / 1500.0})
        self.assertEqual(
            choose_counter_buy(plate_obs, mask, self.rng),
            BUY_PLATE_ARMOR,
        )
        god_obs = make_obs(round_num=12.0, overrides={3: 1100.0 / 1500.0, 0: 0.55})
        self.assertEqual(
            choose_counter_buy(god_obs, mask, self.rng),
            BUY_TITAN_HEART,
        )

    def test_early_uses_block_and_skill_not_pray(self) -> None:
        captured: list[dict[int, float]] = []

        def fake_choice(_rng, choices):
            captured.append(dict(choices))
            return BLOCK

        mask = np.ones(5, dtype=np.float32)
        with patch("sim.scripted_counter._weighted_choice", side_effect=fake_choice):
            choose_counter_action(make_obs(round_num=3.0), mask, self.rng)
        weights = captured[-1]
        self.assertNotIn(PRAY, weights)
        self.assertGreater(weights[SKILL], weights[ATTACK])
        self.assertGreater(weights[BLOCK], weights[ATTACK])

    def test_late_build_prays_more_than_it_attacks(self) -> None:
        captured: list[dict[int, float]] = []

        def fake_choice(_rng, choices):
            captured.append(dict(choices))
            return PRAY

        mask = np.ones(5, dtype=np.float32)
        obs = make_obs(round_num=13.0, overrides={1: 0.25, 19: 0.45})
        with patch("sim.scripted_counter._weighted_choice", side_effect=fake_choice):
            choose_counter_action(obs, mask, self.rng)
        weights = captured[-1]
        self.assertGreater(weights[PRAY], weights.get(BLOCK, 0.0))
        self.assertGreater(weights[PRAY], weights.get(ATTACK, 0.0))

    def test_batch_respects_masks(self) -> None:
        n = 32
        obs = np.stack([make_obs(round_num=float(1 + i % 30)) for i in range(n)])
        action_mask = np.ones((n, 5), dtype=np.float32)
        action_mask[:, 1] = 0.0
        buy_mask = np.zeros((n, 10), dtype=np.float32)
        buy_mask[:, 0] = 1.0
        actions, buys = scripted_counter_actions(obs, action_mask, buy_mask, self.rng)
        self.assertTrue(np.all(action_mask[np.arange(n), actions] > 0.5))
        self.assertTrue(np.all(buys == 0))


class HumanDataTest(unittest.TestCase):
    def test_normalizes_legacy_heal_and_frenzy_features(self) -> None:
        features = [0.0] * 39
        features[7] = 240.0 / 250.0
        features[11] = 0.15
        features[9] = 0.23
        features[10] = 1.5375 / 2.0
        state = {
            "self": {
                "skill": "沐浴神光",
                "trait": "frenzy",
                "initialHealth": 1000.0,
                "healthLost": 300.0,
            }
        }
        normalized = normalize_features(features, state)
        self.assertEqual(normalized.shape, (FEATURE_SIZE,))
        self.assertAlmostEqual(float(normalized[7]), 220.0 / 250.0, places=6)
        self.assertAlmostEqual(float(normalized[11]), 3 / 20, places=6)
        self.assertAlmostEqual(float(normalized[9]), 0.36, places=6)
        self.assertAlmostEqual(float(normalized[10]), (1.5 + 0.12) / 2.0, places=6)

    def test_upgrades_legacy_observation_with_skill_ready_flags(self) -> None:
        features = [0.0] * 39
        features[4] = 0.2
        features[23] = 0.0
        normalized = normalize_features(features, None)
        self.assertEqual(normalized.shape, (FEATURE_SIZE,))
        self.assertEqual(float(normalized[39]), 0.0)
        self.assertEqual(float(normalized[40]), 1.0)

    def test_normalizes_legacy_graze_attack_feature(self) -> None:
        features = [0.0] * 39
        features[1] = 100.0 / 300.0
        state = {
            "self": {
                "trait": "graze",
                "traitStacks": 4,
                "attackPower": 100.0,
            }
        }
        legacy = normalize_features(
            features,
            state,
            recorded_graze_attack_step=0,
        )
        previous = normalize_features(
            features,
            state,
            recorded_graze_attack_step=1,
        )
        step_two = normalize_features(
            features,
            state,
            recorded_graze_attack_step=2,
        )
        current = normalize_features(
            features,
            state,
            recorded_graze_attack_step=3,
        )
        self.assertAlmostEqual(float(legacy[1]), 112.0 / 300.0, places=6)
        self.assertAlmostEqual(float(previous[1]), 108.0 / 300.0, places=6)
        self.assertAlmostEqual(float(step_two[1]), 104.0 / 300.0, places=6)
        self.assertAlmostEqual(float(current[1]), 100.0 / 300.0, places=6)

    def test_marks_graze_attack_rule_version_and_weights_samples(self) -> None:
        state = {
            "self": {
                "trait": "graze",
                "traitStacks": 2,
                "attackPower": 100.0,
            }
        }

        def make_record(rule_step: int | None, any_block: bool = False) -> dict:
            graze = {
                "basePenetrationPct": 20,
                "maxStacks": 6,
            }
            if rule_step is not None:
                graze["penetrationStepPct"] = rule_step
                graze["attackStep"] = rule_step
            if any_block:
                graze["triggersOnAnyBlock"] = True
            return {
                "schema": "herobattle-human-v1",
                "policy": {"id": "test"},
                "rules": {
                    "skills": [{"name": "沐浴神光", "heal": 220}],
                    "traits": {
                        "graze": graze,
                        "frenzy": {"chanceStep": 0.02, "multStep": 0.04},
                    },
                },
                "decisions": [
                    {
                        "kind": "human-action",
                        "features": [0.0, 100.0 / 300.0] + [0.0] * 37,
                        "state": state,
                        "actionMask": [1, 1, 1, 1, 1],
                        "chosen": {"actionIndex": 0},
                    }
                ],
            }

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "human.jsonl"
            lines = [
                json.dumps(make_record(3, any_block=True), ensure_ascii=False),
                json.dumps(make_record(3), ensure_ascii=False),
                json.dumps(make_record(2), ensure_ascii=False),
                json.dumps(make_record(1), ensure_ascii=False),
                json.dumps(make_record(None), ensure_ascii=False),
            ]
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            dataset = load_human_dataset(path, legacy_weight=0.35)

        self.assertEqual(dataset.stats["rule_versions"]["current"], 1)
        self.assertEqual(dataset.stats["rule_versions"]["legacy-pre-graze-attack-stack"], 4)
        np.testing.assert_allclose(
            dataset.action_weight,
            [1.0, 0.35, 0.35, 0.35, 0.35],
            rtol=0.0,
            atol=1e-6,
        )
        np.testing.assert_allclose(
            dataset.action_obs[:, 1],
            [100.0 / 300.0, 100.0 / 300.0, 102.0 / 300.0, 104.0 / 300.0, 106.0 / 300.0],
            rtol=0.0,
            atol=1e-6,
        )

    def test_loads_legacy_human_actions_and_buys_with_weight(self) -> None:
        state = {
            "self": {
                "skill": "火球术",
                "trait": "",
                "initialHealth": 1000.0,
                "healthLost": 0.0,
            },
            "opp": {},
        }
        record = {
            "schema": "herobattle-human-v1",
            "policy": {"id": "research"},
            "rules": {"actions": [], "featureNames": [], "items": []},
            "decisions": [
                {
                    "kind": "human-action",
                    "features": [0.0] * 39,
                    "state": state,
                    "actionMask": [1, 1, 1, 1, 1],
                    "chosen": {"actionIndex": 4},
                },
                {
                    "kind": "human-buy",
                    "features": [0.0] * 39,
                    "state": state,
                    "buyMask": [1, 1, 1, 0, 0, 0, 0, 0, 0, 0],
                    "chosen": {"buyChoice": 2, "buyIndex": 1},
                },
                {
                    "kind": "human-action",
                    "features": [0.0] * 39,
                    "state": state,
                    "actionMask": [1, 0, 1, 1, 1],
                    "chosen": {"actionIndex": 1},
                },
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "human.jsonl"
            path.write_text(json.dumps(record) + "\n", encoding="utf-8")
            dataset = load_human_dataset(path, legacy_weight=0.35)
        self.assertEqual(dataset.n_action, 1)
        self.assertEqual(dataset.n_buy, 1)
        self.assertEqual(dataset.action_obs.shape, (1, FEATURE_SIZE))
        self.assertEqual(dataset.buy_obs.shape, (1, FEATURE_SIZE))
        self.assertAlmostEqual(float(dataset.action_weight[0]), 0.35)
        self.assertEqual(int(dataset.action_label[0]), 4)
        self.assertEqual(int(dataset.buy_label[0]), 2)
        self.assertEqual(dataset.stats["skipped_action"], 1)
        self.assertEqual(dataset.stats["games"], 1)


if __name__ == "__main__":
    unittest.main()
