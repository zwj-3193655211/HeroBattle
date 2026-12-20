"""HeroBattle PPO 策略网络与 checkpoint 读写。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import torch
import torch.nn as nn
from torch.distributions import Categorical


class ActorCritic(nn.Module):
    def __init__(
        self,
        obs_dim: int = 39,
        action_dim: int = 5,
        buy_dim: int = 9,
        hidden_sizes: tuple[int, ...] | list[int] = (128, 128),
    ):
        super().__init__()
        self.obs_dim = int(obs_dim)
        self.action_dim = int(action_dim)
        self.buy_dim = int(buy_dim)
        self.hidden_sizes = tuple(int(x) for x in hidden_sizes)

        layers: list[nn.Module] = []
        prev = self.obs_dim
        for width in self.hidden_sizes:
            layers.append(nn.Linear(prev, width))
            layers.append(nn.Tanh())
            prev = width
        self.trunk = nn.Sequential(*layers) if layers else nn.Identity()
        self.action_head = nn.Linear(prev, self.action_dim)
        self.buy_head = nn.Linear(prev, self.buy_dim)
        self.value_head = nn.Linear(prev, 1)

    def forward(self, obs: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        x = self.trunk(obs)
        return self.action_head(x), self.buy_head(x), self.value_head(x).squeeze(-1)

    @staticmethod
    def masked_distributions(
        action_logits: torch.Tensor,
        buy_logits: torch.Tensor,
        action_mask: torch.Tensor,
        buy_mask: torch.Tensor,
    ) -> tuple[Categorical, Categorical]:
        a_masked = action_logits.masked_fill(action_mask <= 0.5, -1e9)
        b_masked = buy_logits.masked_fill(buy_mask <= 0.5, -1e9)
        return Categorical(logits=a_masked), Categorical(logits=b_masked)

    def config(self) -> dict[str, Any]:
        return {
            "obs_dim": self.obs_dim,
            "action_dim": self.action_dim,
            "buy_dim": self.buy_dim,
            "hidden_sizes": list(self.hidden_sizes),
        }


def save_checkpoint(
    path: str | Path,
    model: ActorCritic,
    *,
    feature_names: list[str],
    actions: list[str],
    items: list[str],
    update: int = 0,
    metadata: dict[str, Any] | None = None,
    buy_mode: str = "sequence",
    max_buys: int = 4,
) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "format": "herobattle-ppo-v1",
        "config": model.config(),
        "feature_names": list(feature_names),
        "actions": list(actions),
        "items": list(items),
        "update": int(update),
        "buy_mode": str(buy_mode),
        "max_buys": int(max_buys),
        "metadata": metadata or {},
        "state_dict": {k: v.detach().cpu() for k, v in model.state_dict().items()},
    }
    torch.save(payload, path)


def checkpoint_buy_mode(payload: dict[str, Any]) -> str:
    """旧 checkpoint 没有 buy_mode 字段，按单次购买（single）处理。"""
    mode = payload.get("buy_mode")
    return "sequence" if mode == "sequence" else "single"


def checkpoint_max_buys(payload: dict[str, Any]) -> int:
    if checkpoint_buy_mode(payload) != "sequence":
        return 1
    try:
        value = int(payload.get("max_buys", 4))
    except (TypeError, ValueError):
        value = 4
    return max(1, value)


def load_checkpoint(path: str | Path, map_location: str | torch.device = "cpu") -> tuple[ActorCritic, dict[str, Any]]:
    payload = torch.load(Path(path), map_location=map_location, weights_only=False)
    cfg = payload["config"]
    if cfg.get("arch") == "moe":
        from sim.moe_model import MoEActorCritic

        model = MoEActorCritic.from_config(cfg)
    else:
        model = ActorCritic(
            obs_dim=cfg["obs_dim"],
            action_dim=cfg["action_dim"],
            buy_dim=cfg["buy_dim"],
            hidden_sizes=cfg.get("hidden_sizes", [128, 128]),
        )
    model.load_state_dict(payload["state_dict"])
    return model, payload


def adapt_checkpoint_to_features(
    payload: dict[str, Any],
    target_feature_names: list[str],
) -> tuple[ActorCritic, dict[str, Any], list[str]]:
    """按特征名迁移 checkpoint 的第一层输入。

    旧特征保留原权重；新增特征列初始化为零，因此迁移后的模型在新增输入尚未训练时
    与原模型完全一致。源特征若在目标中不存在会报错，避免静默丢失输入语义。
    """
    source_names = list(payload.get("feature_names") or [])
    target_names = list(target_feature_names)
    config = dict(payload["config"])
    is_moe = config.get("arch") == "moe"
    source_input = int(config["obs_dim"])
    if len(source_names) != source_input:
        raise ValueError("源 checkpoint 的特征名数量与 obs_dim 不一致")
    if len(set(source_names)) != len(source_names):
        raise ValueError("源 checkpoint 的特征名有重复")
    if len(set(target_names)) != len(target_names):
        raise ValueError("目标特征名有重复")
    if source_names == target_names:
        model, loaded = _build_model_from_payload(payload)
        return model, loaded, []

    missing = [name for name in source_names if name not in target_names]
    if missing:
        raise ValueError(f"目标特征缺少源 checkpoint 字段：{missing}")
    target_input = len(target_names)
    if target_input <= 0:
        raise ValueError("目标特征不能为空")

    source_state = payload["state_dict"]
    hidden_sizes = tuple(config.get("hidden_sizes") or ())
    if is_moe:
        if not hidden_sizes:
            raise ValueError("MoE checkpoint 缺少主干隐藏层，无法迁移输入特征")
        input_weight_keys = ("trunk.0.weight",)
    else:
        input_weight_keys = (
            ("trunk.0.weight",)
            if hidden_sizes
            else ("action_head.weight", "buy_head.weight", "value_head.weight")
        )
    source_index = {name: index for index, name in enumerate(source_names)}
    new_state = dict(source_state)
    for key in input_weight_keys:
        old_weight = source_state[key]
        if old_weight.ndim != 2 or old_weight.shape[1] != source_input:
            raise ValueError(f"源 checkpoint 的 {key} 输入维度错误")
        new_weight = torch.zeros(
            (old_weight.shape[0], target_input),
            dtype=old_weight.dtype,
        )
        for target_index, name in enumerate(target_names):
            old_index = source_index.get(name)
            if old_index is not None:
                new_weight[:, target_index] = old_weight[:, old_index]
        new_state[key] = new_weight

    new_config = dict(config)
    new_config["obs_dim"] = target_input
    new_payload = dict(payload)
    new_payload["config"] = new_config
    new_payload["feature_names"] = target_names
    new_payload["state_dict"] = new_state
    added = [name for name in target_names if name not in source_index]
    new_payload["metadata"] = {
        **dict(payload.get("metadata") or {}),
        "migrated_from_feature_names": source_names,
        "migrated_added_features": added,
    }
    model, loaded = _build_model_from_payload(new_payload)

    return model, loaded, added


def _build_model_from_payload(
    payload: dict[str, Any],
) -> tuple[ActorCritic, dict[str, Any]]:
    config = dict(payload["config"])
    if config.get("arch") == "moe":
        from sim.moe_model import MoEActorCritic

        model = MoEActorCritic.from_config(config)
    else:
        model = ActorCritic(
            obs_dim=config["obs_dim"],
            action_dim=config["action_dim"],
            buy_dim=config["buy_dim"],
            hidden_sizes=config.get("hidden_sizes", [128, 128]),
        )
    model.load_state_dict(payload["state_dict"])
    return model, dict(payload)
