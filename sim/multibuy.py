"""每回合多次购买的序列采样工具（训练、评估、对手陪练共用）。

约定：购买头最多连续采样 ``max_buys`` 个 token，token=0 表示停止，token=1..N 表示
购买第 token-1 件装备。每个槽位把 ``self_buy_slot_norm`` 特征改为对应槽位归一化值
（0 / 1/3 / 2/3 / 1），因此网络能区分“第一件”和“买过之后的下一件”，从而学会
“只买一件就停”或“连买两件”。每买下一件后按剩余金币收紧下一 token 的可选掩码
（停止始终可选），与 ``ai.mjs`` 的服务端推理保持一致。
"""

from __future__ import annotations

from typing import Any

import numpy as np
import torch
from torch.distributions import Categorical


def unpack_gold(results: list[dict[str, Any]]) -> np.ndarray:
    """从 worker reset/step 结果里提取两座位精确金币，(N, 2) int64。"""
    return np.asarray([r.get("gold") or [0, 0] for r in results], dtype=np.int64)


def sequence_slot_masks(
    buy_mask: np.ndarray,
    gold: np.ndarray,
    tokens: np.ndarray,
    prices: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """由基础购买掩码、购买前金币与 token 序列重建每个槽位的掩码与有效标记。

    buy_mask: (N, buy_dim) float32，第 0 列为停止。
    tokens:   (N, S) int64，-1 表示该槽位未决策（前面已停止）。
    返回 masks: (N, S, buy_dim) float32，valid: (N, S) bool。
    """
    buy_mask = np.asarray(buy_mask, dtype=np.float32)
    tokens = np.asarray(tokens, dtype=np.int64)
    prices = np.asarray(prices, dtype=np.int64)
    n, slots = tokens.shape
    dim = buy_mask.shape[1]
    masks = np.zeros((n, slots, dim), dtype=np.float32)
    valid = np.zeros((n, slots), dtype=bool)
    remaining = np.asarray(gold, dtype=np.int64).copy()

    masks[:, 0, :] = buy_mask
    valid[:, 0] = tokens[:, 0] >= 0
    for t in range(1, slots):
        prev = tokens[:, t - 1]
        continues = valid[:, t - 1] & (prev > 0)
        buy_rows = np.flatnonzero(continues & (prev >= 1) & (prev <= prices.size))
        if buy_rows.size:
            remaining[buy_rows] -= prices[prev[buy_rows] - 1]
        valid[:, t] = continues
        masks[:, t, 0] = 1.0
        if prices.size:
            masks[:, t, 1:] = (remaining[:, None] >= prices[None, :]).astype(
                np.float32
            )
    # 无效槽位保持“只能停止”，避免出现全 0 掩码导致分布报错；其 logp 最终乘 0。
    invalid = ~valid
    masks[invalid] = 0.0
    masks[invalid, 0] = 1.0
    return masks, valid


def sample_buy_sequences(
    model,
    obs: torch.Tensor,
    buy_mask: np.ndarray,
    gold: np.ndarray,
    prices: np.ndarray,
    max_buys: int,
    slot_index: int = -1,
    temperature: float = 1.0,
) -> dict[str, Any]:
    """自回归采样购买序列；每个槽位用带槽位标记的观测重新前向。

    返回 dict:
      tokens: (N, S) int64，-1 表示未决策；
      items:  list[list[int]]，0 基装备下标；
      logp:   (N,) float32，本回合购买 token 的累计对数概率。
    """
    device = obs.device
    base_obs = obs.detach()
    n = base_obs.shape[0]
    dim = buy_mask.shape[1]
    slots = max(1, int(max_buys))
    slot_scale = max(1, slots - 1)
    scale = max(float(temperature), 1e-3)
    tokens = np.full((n, slots), -1, dtype=np.int64)
    logp = np.zeros(n, dtype=np.float32)
    items: list[list[int]] = [[] for _ in range(n)]
    prices_np = np.asarray(prices, dtype=np.int64)
    remaining = np.asarray(gold, dtype=np.int64).copy()
    base_mask = torch.from_numpy(np.asarray(buy_mask, dtype=np.float32)).to(device)
    active_np = np.ones(n, dtype=bool)

    with torch.no_grad():
        for slot in range(slots):
            if slot > 0 and slot_index >= 0:
                slot_obs = base_obs.clone()
                slot_obs[:, slot_index] = float(slot) / slot_scale
            else:
                slot_obs = base_obs
            _, buy_logits, _ = model(slot_obs)

            if slot == 0:
                mask_t = base_mask
            else:
                m = np.zeros((n, dim), dtype=np.float32)
                m[:, 0] = 1.0
                if prices_np.size:
                    m[:, 1:] = (remaining[:, None] >= prices_np[None, :]).astype(
                        np.float32
                    )
                mask_t = torch.from_numpy(m).to(device)
            masked = (buy_logits / scale).masked_fill(mask_t <= 0.5, -1e9)
            if scale <= 0.05:
                choice = masked.argmax(dim=-1).cpu().numpy().astype(np.int64)
                lp = np.zeros(n, dtype=np.float32)
            else:
                dist = Categorical(logits=masked)
                choice_t = dist.sample()
                choice = choice_t.cpu().numpy().astype(np.int64)
                lp = dist.log_prob(choice_t).cpu().numpy().astype(np.float32)

            tokens[active_np, slot] = choice[active_np]
            logp[active_np] += lp[active_np]
            for i in np.flatnonzero(active_np):
                token = int(tokens[i, slot])
                if token > 0:
                    items[i].append(token - 1)
                    remaining[i] -= int(prices_np[token - 1])
            active_np = active_np & (choice > 0)
            if not active_np.any():
                break
    return {"tokens": tokens, "items": items, "logp": logp}


def sample_actions_and_buys(
    model,
    obs: torch.Tensor,
    action_mask: torch.Tensor,
    buy_mask: np.ndarray,
    gold: np.ndarray,
    prices: np.ndarray,
    max_buys: int,
    slot_index: int = -1,
    temperature: float = 1.0,
) -> dict[str, Any]:
    """采样动作 + 购买序列（训练与评估通用）。

    返回 dict: action (N,), tokens (N,S), items, logp (N,) = 动作 logp + 购买序列 logp,
    value (N,)。
    """
    with torch.no_grad():
        action_logits, _, value = model(obs)
        scale = max(float(temperature), 1e-3)
        if scale <= 0.05:
            masked_a = action_logits.masked_fill(action_mask <= 0.5, -1e9)
            action = masked_a.argmax(dim=-1)
            action_logp = torch.zeros(
                action.shape, dtype=torch.float32, device=action.device
            )
        else:
            a_masked = (action_logits / scale).masked_fill(
                action_mask <= 0.5, -1e9
            )
            dist_a = Categorical(logits=a_masked)
            action = dist_a.sample()
            action_logp = dist_a.log_prob(action)
        seq = sample_buy_sequences(
            model,
            obs,
            buy_mask,
            gold,
            prices,
            max_buys,
            slot_index=slot_index,
            temperature=temperature,
        )
        total_logp = action_logp.cpu().numpy().astype(np.float32) + seq["logp"]
        return {
            "action": action.cpu().numpy().astype(np.int64),
            "tokens": seq["tokens"],
            "items": seq["items"],
            "logp": total_logp,
            "value": value.cpu().numpy().astype(np.float32),
        }
