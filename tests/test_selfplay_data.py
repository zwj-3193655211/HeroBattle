from __future__ import annotations

import json
import gzip
import tempfile
import unittest
from pathlib import Path

from sim.observation_schema import FEATURE_SIZE
from sim.selfplay_data import SELFPLAY_SCHEMA, load_selfplay_dataset


def make_decision(seat: int, action_index: int, buy_choice: int) -> dict:
    action_mask = [1, 1, 1, 1, 1]
    buy_mask = [1] * 10
    features = [float(seat)] * 39
    features[4] = 0.0
    features[23] = 0.1
    return {
        "kind": "ai-policy",
        "seat": seat,
        "policyId": "hard" if seat == 0 else "research",
        "features": features,
        "actionMask": action_mask,
        "buyMask": buy_mask,
        "chosen": {
            "actionIndex": action_index,
            "buyChoice": buy_choice,
        },
        "actionBehaviorProbability": 0.5,
        "buyBehaviorProbability": 0.25,
    }


class SelfplayDataTest(unittest.TestCase):
    def test_loads_observations_labels_probabilities_and_outcomes(self) -> None:
        record = {
            "schema": SELFPLAY_SCHEMA,
            "result": {"type": "win", "winnerSeat": 0, "rounds": 1},
            "rounds": [
                {
                    "round": 4,
                    "decisions": [
                        make_decision(0, 2, 4),
                        make_decision(1, 1, 0),
                    ],
                }
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "selfplay.jsonl"
            path.write_text(json.dumps(record) + "\n", encoding="utf-8")
            dataset = load_selfplay_dataset(path)

        self.assertEqual(dataset.n_samples, 2)
        self.assertEqual(dataset.obs.shape, (2, FEATURE_SIZE))
        self.assertEqual(dataset.obs[0, 39], 1.0)
        self.assertEqual(dataset.obs[0, 40], 0.0)
        self.assertEqual(dataset.action_label.tolist(), [2, 1])
        self.assertEqual(dataset.buy_label.tolist(), [4, 0])
        self.assertEqual(dataset.outcome.tolist(), [1, -1])
        self.assertEqual(dataset.seats.tolist(), [0, 1])
        self.assertEqual(dataset.rounds.tolist(), [4, 4])
        self.assertEqual(dataset.policy_ids, ["hard", "research"])
        self.assertAlmostEqual(float(dataset.action_behavior_probability[0]), 0.5)
        self.assertAlmostEqual(float(dataset.buy_behavior_probability[1]), 0.25)
        self.assertEqual(dataset.stats["games"], 1)
        self.assertEqual(dataset.stats["results"]["win"], 1)

    def test_skips_invalid_decisions_without_dropping_valid_samples(self) -> None:
        bad = make_decision(0, 4, 9)
        bad["actionMask"][4] = 0
        good = make_decision(1, 3, 1)
        record = {
            "schema": SELFPLAY_SCHEMA,
            "result": {"type": "draw", "winnerSeat": None},
            "rounds": [{"round": 1, "decisions": [bad, good]}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "selfplay.jsonl"
            path.write_text(json.dumps(record) + "\n", encoding="utf-8")
            dataset = load_selfplay_dataset(path)

        self.assertEqual(dataset.n_samples, 1)
        self.assertEqual(dataset.stats["skipped"], 1)
        self.assertEqual(dataset.outcome.tolist(), [0])

    def test_reads_concatenated_per_game_gzip_members(self) -> None:
        records = []
        for winner in (0, 1):
            records.append({
                "schema": SELFPLAY_SCHEMA,
                "result": {"type": "win", "winnerSeat": winner},
                "rounds": [{
                    "round": 1,
                    "decisions": [
                        make_decision(0, 0, 0),
                        make_decision(1, 1, 1),
                    ],
                }],
            })
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "selfplay.jsonl.gz"
            payload = b"".join(
                gzip.compress((json.dumps(record) + "\n").encode("utf-8"))
                for record in records
            )
            path.write_bytes(payload)
            dataset = load_selfplay_dataset(path)

        self.assertEqual(dataset.stats["games"], 2)
        self.assertEqual(dataset.n_samples, 4)
        self.assertEqual(dataset.obs.shape[1], FEATURE_SIZE)
        self.assertEqual(dataset.outcome.tolist(), [1, -1, -1, 1])


if __name__ == "__main__":
    unittest.main()
