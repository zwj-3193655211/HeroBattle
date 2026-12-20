from __future__ import annotations

import numpy as np
import torch

from sim.multibuy import (
    sample_actions_and_buys,
    sample_buy_sequences,
    sequence_slot_masks,
)
from sim.ppo_model import (
    ActorCritic,
    adapt_checkpoint_to_features,
    checkpoint_buy_mode,
    checkpoint_max_buys,
    save_checkpoint,
)
from sim.train_ppo import sequence_buy_logprob_entropy

PRICES = np.array([120, 100, 300, 440, 700, 560, 1100, 1100, 800], dtype=np.int64)


def base_mask(gold: int, price_list: np.ndarray = PRICES) -> np.ndarray:
    return np.asarray([1.0, *[1.0 if gold >= int(p) else 0.0 for p in price_list]], dtype=np.float32)


def fixed_buy_model(bias: list[float], obs_dim: int = 1) -> ActorCritic:
    model = ActorCritic(obs_dim=obs_dim, action_dim=2, buy_dim=len(bias), hidden_sizes=[])
    with torch.no_grad():
        for parameter in model.parameters():
            parameter.zero_()
        model.buy_head.bias.copy_(torch.tensor(bias, dtype=torch.float32))
    return model


def test_sequence_slot_masks_follow_remaining_gold_and_stop():
    buy_mask = base_mask(250)[None, :]
    gold = np.array([250], dtype=np.int64)
    tokens = np.array([[2, 2, 0, -1]], dtype=np.int64)  # 买两次布甲(100)，再停止

    masks, valid = sequence_slot_masks(buy_mask, gold, tokens, PRICES)

    assert valid.tolist() == [[True, True, True, False]]
    # 槽位 1：剩 150 金，匕首(120)/布甲(100)买得起，长剑(300)买不起
    assert masks[0, 1, 1] == 1.0
    assert masks[0, 1, 2] == 1.0
    assert masks[0, 1, 3] == 0.0
    # 槽位 2：剩 50 金，任何装备都买不起，只能停止
    assert masks[0, 2, 0] == 1.0
    assert float(masks[0, 2, 1:].sum()) == 0.0
    # 未决策槽位保持“只能停止”
    assert masks[0, 3, 0] == 1.0
    assert float(masks[0, 3, 1:].sum()) == 0.0


def test_buy_sequence_respects_budget_limit_and_logp_is_consistent():
    buy_mask = base_mask(350)
    gold = np.array([350], dtype=np.int64)
    model = fixed_buy_model(
        [0.0, 80.0, -80.0, -80.0, -80.0, -80.0, -80.0, -80.0, -80.0, -80.0]
    )
    obs = torch.zeros(1, 1)
    torch.manual_seed(11)
    result = sample_buy_sequences(
        model, obs, buy_mask[None, :], gold, PRICES, max_buys=4, temperature=1.0
    )

    tokens = result["tokens"]
    # 350 金只够两把匕首（240），第三槽位只剩 110 金买不起匕首，选择停止
    assert tokens[0].tolist() == [1, 1, 0, -1]
    assert result["items"][0] == [0, 0]

    masks, valid = sequence_slot_masks(buy_mask[None, :], gold, tokens, PRICES)
    logits_slots = model.buy_head.bias.view(1, 1, 10).expand(1, 4, 10)
    slot_logp, _ = sequence_buy_logprob_entropy(
        logits_slots,
        torch.from_numpy(masks),
        torch.from_numpy(tokens),
    )
    recomputed = float(
        (slot_logp.detach() * torch.from_numpy(valid.astype(np.float32))).sum(dim=1)[0]
    )
    assert abs(recomputed - float(result["logp"][0])) < 1e-4


def test_sample_actions_and_buys_caps_at_max_buys_and_returns_items():
    model = fixed_buy_model(
        [0.0, 80.0, -80.0, -80.0, -80.0, -80.0, -80.0, -80.0, -80.0, -80.0],
        obs_dim=4,
    )
    obs = torch.zeros(1, 4)
    action_mask = torch.ones(1, 2)
    buy_mask = base_mask(1000)[None, :]
    gold = np.array([1000], dtype=np.int64)
    torch.manual_seed(3)
    result = sample_actions_and_buys(
        model, obs, action_mask, buy_mask, gold, PRICES, max_buys=3, slot_index=0
    )
    assert result["tokens"].shape == (1, 3)
    assert result["tokens"][0].tolist() == [1, 1, 1]
    assert result["items"][0] == [0, 0, 0]
    assert result["action"].shape == (1,)
    assert result["value"].shape == (1,)


def test_slot_feature_gives_each_buy_slot_its_own_logits():
    model = ActorCritic(obs_dim=2, action_dim=2, buy_dim=3, hidden_sizes=[])
    with torch.no_grad():
        model.buy_head.weight.zero_()
        # obs[:,1]（槽位特征）：推高“停止”token 0，压低“买装备”token 1
        model.buy_head.weight[0, 1] = 10.0
        model.buy_head.weight[1, 1] = -10.0
        model.buy_head.bias.copy_(torch.tensor([0.0, 1.0, -100.0]))
    obs = torch.zeros(1, 2)
    buy_mask = np.ones((1, 3), dtype=np.float32)
    gold = np.array([1000], dtype=np.int64)
    prices = np.array([100, 500], dtype=np.int64)

    result = sample_buy_sequences(
        model, obs, buy_mask, gold, prices, max_buys=3, slot_index=1, temperature=0.05
    )
    # 槽位0（槽位特征 0）：买装备 logit=1 > 停止 0 → 买一件；
    # 槽位1（槽位特征 0.5）：停止 logit=5 > 买装备 -4 → 停止
    assert result["tokens"][0].tolist() == [1, 0, -1]
    assert result["items"][0] == [0]

    # slot_index=-1 时不改写槽位特征，各槽位共用同一份 logits → 连续买满
    shared = sample_buy_sequences(
        model, obs, buy_mask, gold, prices, max_buys=3, slot_index=-1, temperature=0.05
    )
    assert shared["tokens"][0].tolist() == [1, 1, 1]
    assert shared["items"][0] == [0, 0, 0]


def test_checkpoint_buy_mode_defaults_to_legacy_single_and_sequence_roundtrip(tmp_path):
    model = ActorCritic(obs_dim=2, action_dim=2, buy_dim=2, hidden_sizes=[])
    path = tmp_path / "seq.pt"
    save_checkpoint(
        path,
        model,
        feature_names=["a", "b"],
        actions=["x", "y"],
        items=["i"],
        buy_mode="sequence",
        max_buys=3,
    )
    payload = torch.load(path, map_location="cpu", weights_only=False)
    assert checkpoint_buy_mode(payload) == "sequence"
    assert checkpoint_max_buys(payload) == 3

    legacy_payload = dict(payload)
    legacy_payload.pop("buy_mode")
    legacy_payload.pop("max_buys")
    assert checkpoint_buy_mode(legacy_payload) == "single"
    assert checkpoint_max_buys(legacy_payload) == 1


def test_moe_checkpoint_supports_feature_name_migration():
    from sim.moe_model import MoEActorCritic

    torch.manual_seed(0)
    model = MoEActorCritic(
        obs_dim=2,
        action_dim=2,
        buy_dim=2,
        hidden_sizes=[8],
        expert_hidden=4,
        experts=[{"hero": "a", "trait": "x"}],
        trait_ids=["x"],
        trait_columns=[0],
    )
    model.eval()
    payload = {
        "config": model.config(),
        "feature_names": ["x", "f1"],
        "state_dict": {k: v.clone() for k, v in model.state_dict().items()},
        "metadata": {},
        "buy_mode": "sequence",
        "max_buys": 4,
    }
    adapted, new_payload, added = adapt_checkpoint_to_features(
        payload, ["x", "f1", "new_feature"]
    )
    assert adapted.obs_dim == 3
    assert added == ["new_feature"]
    assert new_payload["config"]["trait_columns"] == [0]

    obs = torch.tensor([[1.0, 0.4]])
    padded = torch.tensor([[1.0, 0.4, 0.0]])
    a0, b0, v0 = model(obs)
    a1, b1, v1 = adapted(padded)
    assert torch.allclose(a0, a1, atol=1e-6)
    assert torch.allclose(b0, b1, atol=1e-6)
    assert torch.allclose(v0, v1, atol=1e-6)
