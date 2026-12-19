from __future__ import annotations

import unittest
from pathlib import Path

import numpy as np

from sim.combos import load_combo_sampler


ROOT = Path(__file__).resolve().parents[1]
HEROES = ["圣骑士", "游侠", "法师", "狂战士", "牧师", "刺客", "战士"]
SKILLS = ["火球术", "雷霆击", "毁灭斩", "冰爆", "旋风斩", "沐浴神光"]


class ComboSamplerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.sampler = load_combo_sampler(ROOT / "sim" / "combos.json", HEROES, SKILLS)
        assert self.sampler is not None

    def test_manifest_covers_all_42_builds_without_per_hero_cap(self) -> None:
        builds = self.sampler.builds
        self.assertEqual(len(builds), 42)
        self.assertEqual(len(set(builds)), 42)
        for hero in range(len(HEROES)):
            hero_skills = {skill for h, skill in builds if h == hero}
            self.assertEqual(hero_skills, set(range(len(SKILLS))))

    def test_sampling_reaches_every_build(self) -> None:
        rng = np.random.default_rng(20261217)
        seen = {self.sampler.sample_build(rng, explore_rate=0.0) for _ in range(5000)}
        self.assertEqual(len(seen), 42)

    def test_adaptive_weights_keep_floor_and_change_sampling(self) -> None:
        rng = np.random.default_rng(20261218)
        scores: dict[tuple[int, int], float] = {}
        for hero, skill in self.sampler.builds:
            if hero == 0 and skill == 0:
                scores[(hero, skill)] = 0.10
            elif hero == 0 and skill == 1:
                scores[(hero, skill)] = 0.90
            else:
                scores[(hero, skill)] = 0.50
        updated = self.sampler.update_weights(scores, floor=0.35)
        self.assertEqual(updated, 42)
        weights = {
            (row["hero"], row["skill"]): row["weight"]
            for row in self.sampler.weights_snapshot()
        }
        self.assertAlmostEqual(weights[(HEROES[0], SKILLS[0])], 0.35, places=6)
        self.assertAlmostEqual(weights[(HEROES[0], SKILLS[1])], 0.90, places=6)

        strong = weak = 0
        for _ in range(10000):
            hero, skill = self.sampler.sample_build(rng, explore_rate=0.0)
            if hero != 0:
                continue
            strong += int(skill == 1)
            weak += int(skill == 0)
        self.assertGreater(strong, weak * 2)

    def test_adaptive_heroes_gives_more_games_to_lower_scoring_heroes(self) -> None:
        scores = {hero: 0.5 for hero in range(len(HEROES))}
        scores[0] = 0.1
        updated = self.sampler.update_hero_weights(scores, floor=0.5)
        self.assertEqual(updated, len(HEROES))
        weights = self.sampler.hero_weights_snapshot()
        self.assertGreater(weights[0]["probability"], weights[1]["probability"])
        self.assertGreater(weights[0]["weight"], 1.0)
        self.assertLess(weights[1]["weight"], 1.0)

        rng = np.random.default_rng(20261219)
        counts = np.zeros(len(HEROES), dtype=np.int64)
        for _ in range(20000):
            hero, _skill = self.sampler.sample_build(rng, explore_rate=0.0)
            counts[hero] += 1
        self.assertGreater(counts[0], counts[1] * 1.5)


if __name__ == "__main__":
    unittest.main()
