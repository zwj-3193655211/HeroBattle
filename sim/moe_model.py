"""HeroBattle MoE 策略网络：共享主干 + 每英雄一个专家，按 self_trait one-hot 硬路由。

设计动机
--------
普通策略（ActorCritic）只有一套头，必须同时服务 7 个英雄，训练时容易收敛到
"对某个英雄极强、对另一个英雄极弱"的单一打法（自博弈英雄极差高达 70~90pp）。
英雄专精模型（每个英雄单独一个网络）没有这个问题，但需要 7 份权重。

MoE 把两者折中：一个大主干负责通用局面表征，每个英雄一个专家头负责该英雄的
具体打法，路由直接来自观测里本来就有的 `self_trait_<id>` one-hot（英雄与特性
一一对应），因此推理时不需要额外输入，也不会引入路由不确定性。

结构：
    obs(41) ──trunk(256→256, tanh)──┬─► expert[hero].hidden(256→E, tanh)──► action(5) / buy(10)
                                     └─► value_head(256→1)
"""

from __future__ import annotations

from typing import Any

import torch
import torch.nn as nn


class HeroExpert(nn.Module):
    """单个英雄的专家：主干输出 → 自己的小网络 → 行动头 / 购买头。"""

    def __init__(
        self,
        input_dim: int,
        expert_hidden: int,
        action_dim: int,
        buy_dim: int,
    ):
        super().__init__()
        self.hidden = nn.Linear(input_dim, expert_hidden)
        self.action = nn.Linear(expert_hidden, action_dim)
        self.buy = nn.Linear(expert_hidden, buy_dim)

    def forward(self, x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        h = torch.tanh(self.hidden(x))
        return self.action(h), self.buy(h)


class MoEActorCritic(nn.Module):
    """共享主干 + 每英雄一个专家的策略网络。"""

    def __init__(
        self,
        obs_dim: int = 41,
        action_dim: int = 5,
        buy_dim: int = 10,
        hidden_sizes: tuple[int, ...] | list[int] = (256, 256),
        expert_hidden: int = 32,
        experts: list[dict[str, str]] | None = None,
        trait_ids: list[str] | None = None,
        trait_columns: list[int] | None = None,
    ):
        super().__init__()
        self.obs_dim = int(obs_dim)
        self.action_dim = int(action_dim)
        self.buy_dim = int(buy_dim)
        self.hidden_sizes = tuple(int(x) for x in hidden_sizes)
        self.expert_hidden = int(expert_hidden)
        self.expert_meta = [dict(item) for item in (experts or [])]
        self.trait_ids = [str(t) for t in (trait_ids or [])]
        self.trait_columns = [int(c) for c in (trait_columns or [])]
        if not self.expert_meta:
            raise ValueError("MoE 至少需要一个英雄专家")
        if len(self.trait_columns) != len(self.trait_ids):
            raise ValueError("MoE 的 trait_ids 与 trait_columns 长度必须一致")
        if len(self.expert_meta) != len(self.trait_columns):
            raise ValueError("MoE 的专家数量必须与特性列数量一致（英雄与特性一一对应）")

        layers: list[nn.Module] = []
        prev = self.obs_dim
        for width in self.hidden_sizes:
            layers.append(nn.Linear(prev, width))
            layers.append(nn.Tanh())
            prev = width
        self.trunk = nn.Sequential(*layers) if layers else nn.Identity()
        self.experts = nn.ModuleList(
            HeroExpert(prev, self.expert_hidden, self.action_dim, self.buy_dim)
            for _ in self.expert_meta
        )
        self.value_head = nn.Linear(prev, 1)

        # 路由矩阵：(特性列数 × 专家数)，one-hot 乘它得到每个样本的专家权重
        routing = torch.zeros(len(self.trait_columns), len(self.expert_meta))
        for column, trait in enumerate(self.trait_ids):
            for index, expert in enumerate(self.expert_meta):
                if expert.get("trait") == trait:
                    routing[column, index] = 1.0
        self.register_buffer("routing", routing)

    def forward(self, obs: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        x = self.trunk(obs)
        columns = self.trait_columns
        gate = obs[:, columns] @ self.routing  # (batch, experts)
        action = None
        buy = None
        for index, expert in enumerate(self.experts):
            expert_action, expert_buy = expert(x)
            weight = gate[:, index : index + 1]
            action = expert_action * weight if action is None else action + expert_action * weight
            buy = expert_buy * weight if buy is None else buy + expert_buy * weight
        if action is None or buy is None:  # pragma: no cover - 构造时已保证至少一个专家
            raise RuntimeError("MoE 缺少专家输出")
        return action, buy, self.value_head(x).squeeze(-1)

    @staticmethod
    def masked_distributions(
        action_logits: torch.Tensor,
        buy_logits: torch.Tensor,
        action_mask: torch.Tensor,
        buy_mask: torch.Tensor,
    ):
        from torch.distributions import Categorical

        a_masked = action_logits.masked_fill(action_mask <= 0.5, -1e9)
        b_masked = buy_logits.masked_fill(buy_mask <= 0.5, -1e9)
        return Categorical(logits=a_masked), Categorical(logits=b_masked)

    def config(self) -> dict[str, Any]:
        return {
            "arch": "moe",
            "obs_dim": self.obs_dim,
            "action_dim": self.action_dim,
            "buy_dim": self.buy_dim,
            "hidden_sizes": list(self.hidden_sizes),
            "expert_hidden": self.expert_hidden,
            "experts": [dict(item) for item in self.expert_meta],
            "trait_ids": list(self.trait_ids),
            "trait_columns": list(self.trait_columns),
        }

    @staticmethod
    def from_config(config: dict[str, Any]) -> "MoEActorCritic":
        return MoEActorCritic(
            obs_dim=int(config["obs_dim"]),
            action_dim=int(config["action_dim"]),
            buy_dim=int(config["buy_dim"]),
            hidden_sizes=config.get("hidden_sizes", [256, 256]),
            expert_hidden=int(config.get("expert_hidden", 32)),
            experts=config.get("experts"),
            trait_ids=config.get("trait_ids"),
            trait_columns=config.get("trait_columns"),
        )


def clone_model(model: nn.Module) -> nn.Module:
    """深拷贝一份冻结模型（ActorCritic / MoEActorCritic 都适用）。"""
    import copy

    clone = copy.deepcopy(model)
    clone.to(next(model.parameters()).device)
    clone.eval()
    for parameter in clone.parameters():
        parameter.requires_grad_(False)
    return clone
