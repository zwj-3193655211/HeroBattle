from __future__ import annotations

import unittest

import torch

from sim.migrate_checkpoint import migrate_payload
from sim.ppo_model import ActorCritic, adapt_checkpoint_to_features


class MigrateCheckpointTest(unittest.TestCase):
    def test_maps_existing_items_by_name_and_disables_new_items(self) -> None:
        old = ActorCritic(obs_dim=3, action_dim=2, buy_dim=3, hidden_sizes=[4])
        with torch.no_grad():
            old.buy_head.weight.copy_(torch.arange(12, dtype=torch.float32).reshape(3, 4))
            old.buy_head.bias.copy_(torch.tensor([1.0, 2.0, 3.0]))
        payload = {
            "config": old.config(),
            "items": ["旧A", "旧B"],
            "state_dict": old.state_dict(),
            "metadata": {"seed": 7},
        }

        model, migrated = migrate_payload(payload, ["旧A", "新肉装", "旧B"], missing_bias=-20.0)

        assert model.config()["buy_dim"] == 4
        assert migrated["items"] == ["旧A", "新肉装", "旧B"]
        assert torch.equal(model.buy_head.weight[0], old.buy_head.weight[0])
        assert torch.equal(model.buy_head.weight[1], old.buy_head.weight[1])
        assert torch.count_nonzero(model.buy_head.weight[2]) == 0
        assert model.buy_head.bias[2].item() == -20.0
        assert torch.equal(model.buy_head.weight[3], old.buy_head.weight[2])
        assert migrated["state_dict"]["buy_head.weight"].shape[0] == 4
        assert migrated["metadata"]["migrated_added_items"] == ["新肉装"]

    def test_adds_feature_columns_with_zero_weights_and_preserves_output(self) -> None:
        torch.manual_seed(7)
        old = ActorCritic(obs_dim=3, action_dim=2, buy_dim=2, hidden_sizes=[4])
        old.eval()
        payload = {
            "config": old.config(),
            "feature_names": ["a", "b", "c"],
            "state_dict": old.state_dict(),
            "metadata": {"seed": 7},
        }
        target_names = ["a", "b", "c", "ready"]
        sample = torch.tensor([[0.2, -0.4, 0.9]])

        with torch.no_grad():
            before = old(sample)
        migrated, adapted_payload, added = adapt_checkpoint_to_features(
            payload, target_names
        )
        migrated.eval()
        with torch.no_grad():
            after = migrated(torch.cat([sample, torch.ones((1, 1))], dim=1))

        self.assertEqual(added, ["ready"])
        self.assertEqual(migrated.obs_dim, 4)
        self.assertEqual(adapted_payload["feature_names"], target_names)
        self.assertEqual(torch.count_nonzero(migrated.trunk[0].weight[:, 3]), 0)
        for actual, expected in zip(after, before):
            torch.testing.assert_close(actual, expected, rtol=0.0, atol=0.0)


if __name__ == "__main__":
    unittest.main()
