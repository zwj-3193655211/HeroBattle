import copy
from pathlib import Path

import numpy as np
import torch

from sim.human_data import HumanDataset
from sim.ppo_model import ActorCritic
from sim.train_coevolution import (
    PPOSettings,
    Participant,
    build_participants,
    compute_gae,
    expand_policy,
    human_metrics,
    optimize_participant,
    random_participant_pairs,
    random_training_pairs,
)


def _model(hidden_sizes, seed=0):
    torch.manual_seed(seed)
    model = ActorCritic(
        obs_dim=12,
        action_dim=3,
        buy_dim=4,
        hidden_sizes=hidden_sizes,
    )
    model.eval()
    return model


def test_expand_policy_preserves_exact_function_before_symmetry_noise():
    source = _model([8, 8])
    target = expand_policy(source, [16, 16], noise_std=0.0)
    observations = torch.randn(32, 12)

    with torch.no_grad():
        source_outputs = source(observations)
        target_outputs = target(observations)

    for source_output, target_output in zip(source_outputs, target_outputs):
        torch.testing.assert_close(target_output, source_output, atol=1e-6, rtol=1e-5)
    assert sum(p.numel() for p in target.parameters()) > sum(
        p.numel() for p in source.parameters()
    )


def test_expand_policy_noise_breaks_repeated_neuron_symmetry():
    source = _model([8, 8])
    target = expand_policy(source, [16, 16], noise_std=0.01, seed=7)
    first_layer = target.trunk[0].weight.detach()
    second_layer = target.trunk[2].weight.detach()
    head = target.action_head.weight.detach()

    assert not torch.equal(first_layer[0], first_layer[1])
    assert not torch.equal(second_layer[0], second_layer[1])
    assert not torch.equal(head[:, 0], head[:, 1])


def test_random_pairs_never_self_pair_and_cover_all_participants():
    rng = np.random.default_rng(17)
    pairs = random_participant_pairs(rng, 2000, 4)

    assert pairs.shape == (2000, 2)
    assert np.all(pairs[:, 0] != pairs[:, 1])
    assert set(np.unique(pairs)) == {0, 1, 2, 3}


def test_random_training_pairs_mix_active_league_with_frozen_self_anchors():
    rng = np.random.default_rng(23)
    pairs = random_training_pairs(rng, 4000, 4, anchor_prob=0.25)
    active_rows = (pairs < 4).all(axis=1)
    anchor_rows = ~active_rows

    assert active_rows.any() and anchor_rows.any()
    assert abs(anchor_rows.mean() - 0.25) < 0.03
    assert np.all(pairs[active_rows, 0] != pairs[active_rows, 1])
    for row in pairs[anchor_rows]:
        active = int(row[row < 4][0])
        anchor = int(row[row >= 4][0])
        assert anchor == 4 + active


def test_compute_gae_uses_terminal_reward_and_stops_at_episode_boundary():
    rewards = np.array([[[0.0, 0.0]], [[1.0, -1.0]]], dtype=np.float32)
    dones = np.array([[False], [True]])
    values = np.array([[[0.2, -0.1]], [[0.3, 0.4]]], dtype=np.float32)
    last_values = np.array([[0.5, -0.5]], dtype=np.float32)

    advantages, returns = compute_gae(
        rewards,
        dones,
        values,
        last_values,
        gamma=0.9,
        gae_lambda=0.8,
    )

    np.testing.assert_allclose(advantages[1, 0], [0.7, -1.4], atol=1e-6)
    np.testing.assert_allclose(
        advantages[0, 0],
        [0.9 * 0.3 - 0.2 + 0.9 * 0.8 * 0.7, 0.9 * 0.4 + 0.1 + 0.9 * 0.8 * (-1.4)],
        atol=1e-6,
    )
    np.testing.assert_allclose(returns, advantages + values, atol=1e-6)


def _synthetic_batch(sample_count=128):
    obs = torch.randn(sample_count, 12)
    action_mask = torch.ones(sample_count, 3)
    buy_mask = torch.ones(sample_count, 4)
    action = torch.randint(0, 3, (sample_count,))
    buy = torch.randint(0, 4, (sample_count,))
    logits_a, logits_b, values = torch.zeros(1), torch.zeros(1), torch.zeros(1)
    return {
        "obs": obs.numpy(),
        "action_mask": action_mask.numpy(),
        "buy_mask": buy_mask.numpy(),
        "action": action.numpy(),
        "buy": buy.numpy(),
        "logp": np.full(sample_count, -2.0, dtype=np.float32),
        "advantage": np.linspace(-1.0, 1.0, sample_count, dtype=np.float32),
        "return": np.linspace(-1.0, 1.0, sample_count, dtype=np.float32),
    }


def test_every_participant_optimizer_updates_its_own_model():
    participants = []
    for index, name in enumerate(("new", "existing")):
        model = _model([8, 8], seed=10 + index)
        optimizer = torch.optim.Adam(model.parameters(), lr=1e-2)
        participants.append(
            Participant(
                name=name,
                model=model,
                optimizer=optimizer,
                lr=1e-2,
                initial_parameters=torch.cat(
                    [p.detach().reshape(-1).cpu() for p in model.parameters()]
                ).clone(),
            )
        )

    before = [
        copy.deepcopy([p.detach().clone() for p in participant.model.parameters()])
        for participant in participants
    ]
    batch = _synthetic_batch()
    settings = PPOSettings(epochs=2, minibatch=64)
    for participant in participants:
        optimize_participant(participant, batch, settings, torch.device("cpu"))

    for participant, old_parameters in zip(participants, before):
        assert participant.update_count == 4
        assert participant.parameter_delta_l2() > 0.0
        assert any(
            not torch.equal(old, new)
            for old, new in zip(old_parameters, participant.model.parameters())
        )


def test_coevolution_build_participants_reads_human_coefficients():
    meta = {
        "feature_size": 12,
        "num_actions": 3,
        "num_items": 3,
    }
    config = {
        "participants": [
            {
                "name": "tactician",
                "hidden_sizes": [8, 8],
                "lr": 1e-3,
                "human_action_coef": 0.1,
                "human_buy_coef": 0.2,
            },
            {
                "name": "sparring",
                "hidden_sizes": [8, 8],
                "lr": 1e-3,
            },
        ]
    }
    participants = build_participants(
        config,
        Path("."),
        meta,
        torch.device("cpu"),
        seed=7,
        expansion_noise=0.0,
        lr_scale=1.0,
        human_action_coef=0.05,
        human_buy_coef=0.07,
    )

    assert participants[0].human_action_coef == 0.1
    assert participants[0].human_buy_coef == 0.2
    assert participants[1].human_action_coef == 0.05
    assert participants[1].human_buy_coef == 0.07


def test_human_bc_aux_loss_moves_policy_toward_human_labels():
    model = _model([16, 16], seed=5)
    participant = Participant(
        name="tactician",
        model=model,
        optimizer=torch.optim.Adam(model.parameters(), lr=1e-2),
        lr=1e-2,
        human_action_coef=5.0,
        human_buy_coef=5.0,
        initial_parameters=torch.cat(
            [p.detach().reshape(-1).cpu() for p in model.parameters()]
        ).clone(),
    )
    rng = np.random.default_rng(11)
    human_obs = rng.normal(size=(32, 12)).astype(np.float32)
    dataset = HumanDataset(
        action_obs=human_obs,
        action_mask=np.ones((32, 3), dtype=np.float32),
        action_label=np.zeros((32,), dtype=np.int64),
        action_weight=np.ones((32,), dtype=np.float32),
        buy_obs=human_obs,
        buy_mask=np.ones((32, 4), dtype=np.float32),
        buy_label=np.zeros((32,), dtype=np.int64),
        buy_weight=np.ones((32,), dtype=np.float32),
        stats={},
    )
    human_tensors = {
        "action": tuple(
            torch.from_numpy(array)
            for array in (
                dataset.action_obs,
                dataset.action_mask,
                dataset.action_label,
                dataset.action_weight,
            )
        ),
        "buy": tuple(
            torch.from_numpy(array)
            for array in (
                dataset.buy_obs,
                dataset.buy_mask,
                dataset.buy_label,
                dataset.buy_weight,
            )
        ),
    }
    before = human_metrics(model, dataset, torch.device("cpu"))
    batch = _synthetic_batch()
    batch["advantage"] = np.zeros_like(batch["advantage"])
    batch["return"] = np.zeros_like(batch["return"])
    settings = PPOSettings(epochs=5, minibatch=128, entropy=0.0, value_coef=0.0)

    optimize_participant(
        participant,
        batch,
        settings,
        torch.device("cpu"),
        human_tensors=human_tensors,
    )
    after = human_metrics(model, dataset, torch.device("cpu"))

    assert after["action_nll"] < before["action_nll"]
    assert after["buy_nll"] < before["buy_nll"]
