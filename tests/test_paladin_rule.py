import numpy as np

from sim.scripted_paladin import (
    BLOCK_PRAYER_THRESHOLD_PCT,
    PaladinRuleState,
    choose_paladin_action,
    choose_paladin_buys,
    scripted_paladin_actions,
    update_paladin_rule_state,
)
from sim.scripted_prayer import (
    ATTACK,
    BLOCK,
    BUY_GIANT_AXE,
    BUY_IRON_ARMOR,
    PRAY,
    SKILL,
)


def _obs(round_number=1, gold=1000.0):
    row = np.zeros(41, dtype=np.float32)
    row[3] = gold / 1500.0
    row[38] = round_number / 22.0
    return row


def test_paladin_rule_prioritizes_skill_then_switches_on_opponent_prayer_probability():
    state = PaladinRuleState()
    action_mask = np.ones(5, dtype=np.float32)

    assert choose_paladin_action(action_mask, state) == SKILL

    action_mask[SKILL] = 0
    assert BLOCK_PRAYER_THRESHOLD_PCT == 0
    assert choose_paladin_action(action_mask, state) == BLOCK
    state.opp_prayer_chance_pct = 20
    assert choose_paladin_action(action_mask, state) == ATTACK

    # 第 22 回合祈福被禁用：即使追踪概率大于 0 也用格挡。
    action_mask[PRAY] = 0
    assert choose_paladin_action(action_mask, state) == BLOCK


def test_paladin_rule_falls_back_when_preferred_action_mask_is_unavailable():
    state = PaladinRuleState(opp_prayer_chance_pct=20)
    action_mask = np.ones(5, dtype=np.float32)
    action_mask[SKILL] = 0
    action_mask[ATTACK] = 0
    assert choose_paladin_action(action_mask, state) == BLOCK

    state.opp_prayer_chance_pct = 0
    action_mask = np.ones(5, dtype=np.float32)
    action_mask[SKILL] = 0
    action_mask[BLOCK] = 0
    assert choose_paladin_action(action_mask, state) == ATTACK


def test_paladin_rule_tracks_opponent_events_only_and_clamps():
    state = PaladinRuleState()
    # 自己座位的事件不应影响对对手祈福概率的追踪。
    update_paladin_rule_state(
        state,
        [
            {"type": "attack", "actor": 0, "outcome": "fullBlock"},
            {"type": "attack", "actor": 1, "outcome": "fullBlock"},
            {"type": "attack", "actor": 1, "outcome": "hit"},
            {"type": "skill", "actor": 1},
        ],
        opp_seat=1,
    )
    assert state.opp_prayer_chance_pct == 5

    update_paladin_rule_state(
        state, [{"type": "attack", "actor": 1, "outcome": "pierce"}], 1
    )
    assert state.opp_prayer_chance_pct == 0

    for _ in range(8):
        update_paladin_rule_state(
            state, [{"type": "attack", "actor": 1, "outcome": "fullBlock"}], 1
        )
    assert state.opp_prayer_chance_pct == 100


def test_paladin_rule_buys_opening_pair_only():
    state = PaladinRuleState()
    buy_mask = np.ones(10, dtype=np.float32)
    assert choose_paladin_buys(_obs(round_number=1), buy_mask, state) == [
        BUY_GIANT_AXE - 1,
        BUY_IRON_ARMOR - 1,
    ]
    assert state.opening_purchase_done
    assert choose_paladin_buys(_obs(round_number=2, gold=200), buy_mask, state) == []

    fresh = PaladinRuleState()
    assert choose_paladin_buys(_obs(round_number=2), buy_mask, fresh) == []
    assert not fresh.opening_purchase_done


def test_paladin_rule_batch_keeps_separate_cross_turn_state_per_seat():
    low = PaladinRuleState(opp_prayer_chance_pct=0)
    high = PaladinRuleState(opp_prayer_chance_pct=20)
    action_mask = np.ones((2, 5), dtype=np.float32)
    action_mask[:, SKILL] = 0
    actions, buys = scripted_paladin_actions(
        np.stack([_obs(round_number=2), _obs(round_number=2)]),
        action_mask,
        np.ones((2, 10), dtype=np.float32),
        [low, high],
        None,
    )
    assert actions.tolist() == [BLOCK, ATTACK]
    assert buys == [[], []]
