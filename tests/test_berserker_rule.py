import numpy as np

from sim.scripted_berserker import (
    BerserkerRuleState,
    choose_berserker_action,
    choose_berserker_buys,
    scripted_berserker_actions,
    update_berserker_rule_state,
)
from sim.scripted_prayer import (
    ATTACK,
    BUY_CLOTH_ARMOR,
    BUY_GIANT_AXE,
    BUY_IRON_ARMOR,
    PRAY,
    SKILL,
)
from sim.train_coevolution import random_training_pairs


def _obs(round_number=1, gold=1000.0):
    row = np.zeros(41, dtype=np.float32)
    row[3] = gold / 1500.0
    row[38] = round_number / 30.0
    return row


class FixedRng:
    def __init__(self, value):
        self.value = value

    def random(self):
        return self.value


def test_berserker_rule_prioritizes_skill_then_uses_prayer_probability():
    state = BerserkerRuleState(prayer_chance_pct=20)
    action_mask = np.ones(5, dtype=np.float32)
    rng = np.random.default_rng(1)

    assert choose_berserker_action(action_mask, state, rng) == SKILL

    action_mask[SKILL] = 0
    state.prayer_chance_pct = 0
    assert choose_berserker_action(action_mask, state, rng) == ATTACK
    state.prayer_chance_pct = 20
    assert choose_berserker_action(action_mask, state, FixedRng(0.19)) == PRAY
    assert choose_berserker_action(action_mask, state, FixedRng(0.20)) == ATTACK

    action_mask[PRAY] = 0
    assert choose_berserker_action(action_mask, state, rng) == ATTACK


def test_berserker_rule_state_changes_and_clamps_from_authoritative_events():
    state = BerserkerRuleState()
    update_berserker_rule_state(
        state,
        [
            {"type": "attack", "actor": 0, "outcome": "fullBlock"},
            {"type": "attack", "actor": 1, "outcome": "hit"},
            {"type": "skill", "actor": 0},
        ],
        0,
    )
    assert state.prayer_chance_pct == 20

    update_berserker_rule_state(
        state, [{"type": "attack", "actor": 0, "outcome": "hit"}], 0
    )
    assert state.prayer_chance_pct == 5
    update_berserker_rule_state(
        state, [{"type": "attack", "actor": 0, "outcome": "tie"}], 0
    )
    assert state.prayer_chance_pct == 0
    update_berserker_rule_state(
        state, [{"type": "attack", "actor": 0, "outcome": "pierce"}], 0
    )
    assert state.prayer_chance_pct == 0

    for _ in range(8):
        update_berserker_rule_state(
            state,
            [{"type": "attack", "actor": 0, "outcome": "fullBlock"}],
            0,
        )
    assert state.prayer_chance_pct == 100


def test_berserker_rule_buys_opening_pair_and_one_cloth_after_success_only():
    state = BerserkerRuleState()
    buy_mask = np.ones(10, dtype=np.float32)
    assert choose_berserker_buys(_obs(round_number=1), buy_mask, state) == [
        BUY_GIANT_AXE - 1,
        BUY_IRON_ARMOR - 1,
    ]
    assert state.opening_purchase_done
    assert choose_berserker_buys(_obs(round_number=2), buy_mask, state) == []

    update_berserker_rule_state(
        state, [{"type": "pray", "actor": 0, "success": False}], 0
    )
    assert not state.pending_armor_purchase
    update_berserker_rule_state(
        state, [{"type": "pray", "actor": 0, "success": True}], 0
    )
    assert state.pending_armor_purchase
    assert choose_berserker_buys(
        _obs(round_number=4, gold=100), buy_mask, state
    ) == [BUY_CLOTH_ARMOR - 1]
    assert not state.pending_armor_purchase
    assert choose_berserker_buys(
        _obs(round_number=5, gold=100), buy_mask, state
    ) == []


def test_berserker_rule_batch_keeps_separate_cross_turn_state_per_seat():
    first = BerserkerRuleState(prayer_chance_pct=100)
    second = BerserkerRuleState()
    action_mask = np.ones((2, 5), dtype=np.float32)
    action_mask[:, SKILL] = 0
    actions, buys = scripted_berserker_actions(
        np.stack([_obs(round_number=2), _obs(round_number=2)]),
        action_mask,
        np.ones((2, 10), dtype=np.float32),
        [first, second],
        np.random.default_rng(3),
    )
    assert actions.tolist() == [PRAY, ATTACK]
    assert buys == [[], []]


def test_coevolution_pairing_can_mix_rule_opponent_with_active_models():
    pairs = random_training_pairs(
        np.random.default_rng(41),
        count=4000,
        participant_count=6,
        anchor_prob=0.2,
        rule_slot=12,
        rule_prob=0.25,
    )
    rule_rows = (pairs == 12).any(axis=1)
    assert abs(float(rule_rows.mean()) - 0.25) < 0.03
    for row in pairs[rule_rows]:
        assert sorted(row.tolist())[0] < 6
        assert (row == 12).sum() == 1
