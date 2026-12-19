import numpy as np
import torch

from sim.ppo_model import ActorCritic
from sim.train_ppo import (
    anchor_policy_kl,
    frozen_copy,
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
