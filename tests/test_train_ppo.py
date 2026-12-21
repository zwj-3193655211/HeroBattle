import numpy as np
import pytest
import torch

from sim.ppo_model import ActorCritic
from sim.train_ppo import (
    anchor_policy_kl,
    apply_pray_bonus,
    frozen_copy,
    masked_action_probability,
    masked_pray_probability,
    parse_anchor_heroes,
    place_anchor_hero,
    sample_opponent_id,
    sample_policy,
)


def test_anchor_policy_kl_is_zero_for_same_model_and_updates_only_policy():
    policy = ActorCritic(obs_dim=39, action_dim=5, buy_dim=9, hidden_sizes=[16, 16])
    anchor = frozen_copy(policy)
    obs = torch.randn(12, 39)
    action_mask = torch.ones(12, 5)
    buy_mask = torch.ones(12, 9)

    same_model_kl = anchor_policy_kl(policy, anchor, obs, action_mask, buy_mask)
    assert abs(same_model_kl.item()) < 1e-7

    with torch.no_grad():
        policy.action_head.bias[0] += 1.0
    changed_model_kl = anchor_policy_kl(policy, anchor, obs, action_mask, buy_mask)
    assert changed_model_kl.item() > 0.0
    changed_model_kl.backward()

    assert policy.action_head.bias.grad is not None
    assert policy.action_head.bias.grad.abs().sum().item() > 0.0
    assert all(parameter.grad is None for parameter in anchor.parameters())


def test_sample_policy_applies_temperature_before_action_and_buy_masks():
    policy = ActorCritic(obs_dim=2, action_dim=2, buy_dim=2, hidden_sizes=[])
    with torch.no_grad():
        for parameter in policy.parameters():
            parameter.zero_()
        policy.action_head.bias.copy_(torch.tensor([0.0, 2.0]))

    obs = torch.zeros(1024, 2)
    action_mask = torch.ones(1024, 2)
    buy_mask = torch.ones(1024, 2)

    torch.manual_seed(321)
    sharp_actions, *_ = sample_policy(
        policy, obs, action_mask, buy_mask, temperature=0.35
    )
    torch.manual_seed(321)
    soft_actions, *_ = sample_policy(
        policy, obs, action_mask, buy_mask, temperature=1.0
    )

    assert (sharp_actions == 1).mean() > 0.99
    assert (soft_actions == 1).mean() < 0.92


def test_sample_opponent_id_can_select_fixed_hard_opponent():
    assert sample_opponent_id(
        [], np.random.default_rng(7), teacher_prob=0.0, hard_opponent_prob=1.0
    ) == -3


def test_apply_pray_bonus_rewards_only_successful_learner_pray():
    rewards = np.zeros(3, dtype=np.float32)
    results = [
        {"events": [{"type": "pray", "actor": 0, "success": True}]},
        {"events": [{"type": "pray", "actor": 0, "success": False}]},
        {"events": [{"type": "pray", "actor": 0, "success": True}]},
    ]
    seats = np.array([0, 0, 1], dtype=np.int64)
    actions = np.array([2, 2, 1], dtype=np.int64)
    triggers = apply_pray_bonus(rewards, results, seats, actions, 2, 0.25)
    assert triggers == 1
    assert rewards.tolist() == pytest.approx([0.25, 0.0, 0.0])

    # 没选祈福的回合不给奖励；bonus=0 时直接跳过
    untouched = np.zeros(1, dtype=np.float32)
    assert apply_pray_bonus(untouched, results[:1], seats[:1], np.array([0]), 2, 0.25) == 0
    assert apply_pray_bonus(untouched, results[:1], seats[:1], np.array([2]), 2, 0.0) == 0


def test_parse_anchor_heroes_and_place_anchor_hero():
    heroes = ["圣骑士", "游侠", "法师", "狂战士", "牧师", "刺客", "战士"]
    parsed = parse_anchor_heroes(["战士", "random", "圣骑士"], heroes)
    assert parsed == [6, None, 0]
    assert parse_anchor_heroes(["随机", "-", ""], heroes) == [None, None, None]
    with pytest.raises(ValueError):
        parse_anchor_heroes(["不存在的英雄"], heroes)

    # learner 在 0 号座位时，锚点英雄写到 1 号（对手）座位
    table = [[1, 2]]
    seats = np.array([0], dtype=np.int64)
    place_anchor_hero(table, 0, seats, 2, parsed)
    assert table[0] == [1, 0]
    # learner 在 1 号座位时，锚点英雄写到 0 号座位
    table = [[1, 2]]
    seats = np.array([1], dtype=np.int64)
    place_anchor_hero(table, 0, seats, 0, parsed)
    assert table[0] == [6, 2]
    # 没有固定英雄的锚点 / 随机对手不改写
    table = [[1, 2]]
    place_anchor_hero(table, 0, np.array([0]), 1, parsed)
    place_anchor_hero(table, 0, np.array([0]), -1, parsed)
    assert table[0] == [1, 2]


def test_masked_pray_probability_excludes_masked_turns():
    probs = torch.tensor(
        [[0.1, 0.2, 0.3, 0.2, 0.2], [0.1, 0.2, 0.3, 0.2, 0.2]]
    )
    action_mask = torch.tensor(
        [[1.0, 1.0, 1.0, 1.0, 1.0], [1.0, 1.0, 0.0, 1.0, 1.0]]
    )
    value = masked_pray_probability(probs, action_mask, 2)
    assert value.item() == pytest.approx(0.3)
    zero_mask = torch.zeros(2, 5)
    assert masked_pray_probability(probs, zero_mask, 2).item() == pytest.approx(0.0)


def test_masked_action_probability_generalizes_to_any_action():
    probs = torch.tensor(
        [[0.1, 0.2, 0.3, 0.2, 0.2], [0.4, 0.1, 0.2, 0.1, 0.2]]
    )
    action_mask = torch.tensor(
        [[1.0, 1.0, 1.0, 1.0, 1.0], [1.0, 0.0, 1.0, 1.0, 1.0]]
    )
    # heal(3) 两回合都可用 → 平均 (0.2+0.1)/2
    assert masked_action_probability(probs, action_mask, 3).item() == pytest.approx(0.15)
    # skill(1) 第二回合不可用 → 只统计第一回合
    assert masked_action_probability(probs, action_mask, 1).item() == pytest.approx(0.2)
    assert masked_action_probability(probs, torch.zeros(2, 5), 0).item() == pytest.approx(0.0)
