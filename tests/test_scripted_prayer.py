from __future__ import annotations

import unittest
from unittest.mock import patch

import numpy as np

from sim.scripted_prayer import (
    ATTACK,
    BUY_DAGGER,
    BUY_DESTINY_SWORD,
    BUY_IRON_ARMOR,
    BUY_LONG_SWORD,
    BUY_NONE,
    BUY_PLATE_ARMOR,
    BUY_THORN_SHIELD,
    BUY_TITAN_HEART,
    PRAY,
    choose_scripted_action,
    choose_scripted_buy,
    scripted_prayer_actions,
)


def make_obs(**overrides: float) -> np.ndarray:
    obs = np.zeros(39, dtype=np.float32)
    obs[0] = 1.0  # self hp ratio
    obs[3] = 1000.0 / 1500.0  # gold
    obs[19] = 0.8  # opp hp ratio
    obs[38] = 1.0 / 30.0  # round 1
    for idx, value in overrides.items():
        obs[int(idx)] = value
    return obs


class ScriptedPrayerBuyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.rng = np.random.default_rng(20261217)
        self.buy_mask = np.ones(10, dtype=np.float32)

    def test_saves_gold_below_1100(self) -> None:
        obs = make_obs()
        self.assertEqual(choose_scripted_buy(obs, self.buy_mask, self.rng), BUY_NONE)

    def test_stops_saving_below_900_and_buys_regular_gear(self) -> None:
        obs = make_obs()
        obs[3] = 700.0 / 1500.0
        mask_700 = self.buy_mask.copy()
        mask_700[[BUY_DESTINY_SWORD, 6, BUY_TITAN_HEART, BUY_THORN_SHIELD, BUY_PLATE_ARMOR]] = 0.0

        obs[18] = 1.0  # 巨斧已在掩码中禁用，刺客优先长剑
        self.assertEqual(choose_scripted_buy(obs, mask_700, self.rng), BUY_LONG_SWORD)

        obs[18] = 0.0
        obs[12] = 1.0  # 战士优先铁甲
        self.assertEqual(choose_scripted_buy(obs, mask_700, self.rng), BUY_IRON_ARMOR)

        # 899 金仍买得起常规装备且不足以两次祈福凑齐 1100，不憋神装
        obs[3] = 899.0 / 1500.0
        no_plate = self.buy_mask.copy()
        no_plate[BUY_PLATE_ARMOR] = 0.0
        self.assertEqual(choose_scripted_buy(obs, no_plate, self.rng), BUY_IRON_ARMOR)

        # 900 金起，两次成功祈福即可到 1100，开始憋神装
        obs[3] = 900.0 / 1500.0
        self.assertEqual(choose_scripted_buy(obs, self.buy_mask, self.rng), BUY_NONE)

    def test_saves_tiny_gold_instead_of_spamming_cloth_armor(self) -> None:
        obs = make_obs()
        obs[3] = 130.0 / 1500.0
        obs[18] = 1.0
        self.assertEqual(choose_scripted_buy(obs, self.buy_mask, self.rng), BUY_NONE)

    def test_prefers_plate_armor_over_iron_armor_when_affordable(self) -> None:
        obs = make_obs()
        obs[12] = 1.0  # ironwall
        self.assertEqual(choose_scripted_buy(obs, self.buy_mask, self.rng), BUY_PLATE_ARMOR)

        obs[38] = 2.0 / 30.0
        obs[3] = 850.0 / 1500.0
        self.assertEqual(choose_scripted_buy(obs, self.buy_mask, self.rng), BUY_IRON_ARMOR)

    def test_buys_healthy_assassin_sword_before_god_threshold(self) -> None:
        obs = make_obs()
        obs[18] = 1.0
        obs[3] = 700.0 / 1500.0
        self.assertEqual(choose_scripted_buy(obs, self.buy_mask, self.rng), BUY_DESTINY_SWORD)

    def test_buys_only_god_items_at_1100(self) -> None:
        obs = make_obs()
        obs[3] = 1100.0 / 1500.0
        obs[18] = 1.0  # 健康致命刺客 → 攻防混合的荆棘护盾
        self.assertEqual(choose_scripted_buy(obs, self.buy_mask, self.rng), BUY_THORN_SHIELD)

        obs[18] = 0.0
        obs[12] = 1.0  # ironwall → 泰坦之心
        self.assertEqual(choose_scripted_buy(obs, self.buy_mask, self.rng), BUY_TITAN_HEART)

    def test_respects_masks(self) -> None:
        obs = make_obs()
        obs[3] = 1100.0 / 1500.0
        only_thorn = np.zeros(10, dtype=np.float32)
        only_thorn[0] = 1.0
        only_thorn[BUY_THORN_SHIELD] = 1.0
        self.assertEqual(choose_scripted_buy(obs, only_thorn, self.rng), BUY_THORN_SHIELD)

        only_heart = np.zeros(10, dtype=np.float32)
        only_heart[0] = 1.0
        only_heart[BUY_TITAN_HEART] = 1.0
        self.assertEqual(choose_scripted_buy(obs, only_heart, self.rng), BUY_TITAN_HEART)


class ScriptedPrayerActionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.rng = np.random.default_rng(20261218)
        self.action_mask = np.ones(5, dtype=np.float32)

    def test_opponent_heal_feature_raises_pray_weight(self) -> None:
        captured: list[list[tuple[int, float]]] = []

        def fake_choice(_rng, choices):
            captured.append(list(choices))
            return ATTACK

        with patch("sim.scripted_prayer._weighted_choice", side_effect=fake_choice):
            normal = make_obs()
            normal[27] = 1.0  # opp_block_norm 不应被当成治疗技能
            choose_scripted_action(normal, self.action_mask, self.rng)

            healing_opp = make_obs()
            healing_opp[26] = 1.0  # opp_skill_heal_norm
            choose_scripted_action(healing_opp, self.action_mask, self.rng)

        normal_pray = dict(captured[0])[PRAY]
        healing_pray = dict(captured[1])[PRAY]
        self.assertGreater(healing_pray, normal_pray)

    def test_batch_outputs_stay_inside_masks(self) -> None:
        n = 128
        obs = np.stack([make_obs() for _ in range(n)])
        obs[n // 2 :, 3] = 1100.0 / 1500.0
        action_mask = np.ones((n, 5), dtype=np.float32)
        action_mask[:, 1] = 0.0  # 技能冷却中
        buy_mask = np.ones((n, 10), dtype=np.float32)
        actions, buys = scripted_prayer_actions(obs, action_mask, buy_mask, self.rng)
        self.assertEqual(actions.shape, (n,))
        self.assertEqual(buys.shape, (n,))
        self.assertTrue(np.all(action_mask[np.arange(n), actions] > 0.5))
        self.assertTrue(np.all(buy_mask[np.arange(n), buys] > 0.5))
        self.assertTrue(np.all(buys[: n // 2] == BUY_NONE))
        self.assertTrue(np.all(np.isin(buys[n // 2 :], [BUY_THORN_SHIELD, BUY_TITAN_HEART])))


if __name__ == "__main__":
    unittest.main()
