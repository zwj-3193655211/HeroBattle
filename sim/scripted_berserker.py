"""狂战士纯规则对手（与运行时 ``berserker-rule`` 保持同一口径）。

规则不使用神经网络或权重：

* 首回合同时购买巨斧与铁甲；
* 技能可用时必放技能；冷却时按持久化的祈福概率选择祈福或普攻；
* 自己普攻被完全格挡时，祈福概率 +20 个百分点；
* 自己普攻没有被完全格挡时，祈福概率 -15 个百分点；
* 祈福成功后下一回合购买一件布甲；
* 概率始终限制在 0–100%，技能不改变概率。

动作接口与 ``scripted_counter.py`` 一致。因为首回合或祈福后可能连续购买，购买
输出是环境使用的 0 基装备下标列表，而不是单个 1 基购买选择编号。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Sequence

import numpy as np

from sim.scripted_prayer import (
    ATTACK,
    BLOCK,
    BUY_CLOTH_ARMOR,
    BUY_GIANT_AXE,
    BUY_IRON_ARMOR,
    BUY_NONE,
    HEAL,
    PRAY,
    SKILL,
)

RULE_AI_ID = "berserker-rule"
BERSERKER_HERO_NAME = "狂战士"
HEALING_SKILL_NAME = "沐浴神光"
OPENING_PURCHASE_COST = 1000.0


@dataclass
class BerserkerRuleState:
    prayer_chance_pct: int = 0
    opening_purchase_done: bool = False
    pending_armor_purchase: bool = False


def _legal(mask: np.ndarray, index: int) -> bool:
    return 0 <= index < len(mask) and float(mask[index]) > 0.5


def choose_berserker_action(
    row_action_mask: np.ndarray,
    state: BerserkerRuleState,
    rng: np.random.Generator,
) -> int:
    """技能就绪必放；否则只在祈福与普攻间按当前概率选择。"""
    if _legal(row_action_mask, SKILL):
        return SKILL
    if (
        state.prayer_chance_pct > 0
        and _legal(row_action_mask, PRAY)
        and (
            state.prayer_chance_pct >= 100
            or float(rng.random()) < state.prayer_chance_pct / 100.0
        )
    ):
        return PRAY
    if _legal(row_action_mask, ATTACK):
        return ATTACK
    legal = np.flatnonzero(np.asarray(row_action_mask) > 0.5)
    return int(legal[0]) if legal.size else ATTACK


def choose_berserker_buys(
    row_obs: np.ndarray,
    row_buy_mask: np.ndarray,
    state: BerserkerRuleState,
    *,
    max_rounds: int = 30,
) -> list[int]:
    """返回 0 基装备下标列表；空列表表示本回合不购买。"""
    if state.pending_armor_purchase:
        if _legal(row_buy_mask, BUY_CLOTH_ARMOR):
            state.pending_armor_purchase = False
            return [BUY_CLOTH_ARMOR - 1]
        return []

    round_number = max(
        1,
        min(int(max_rounds), int(round(float(row_obs[38]) * max_rounds))),
    )
    gold = float(row_obs[3]) * 1500.0
    opening_legal = (
        _legal(row_buy_mask, BUY_GIANT_AXE)
        and _legal(row_buy_mask, BUY_IRON_ARMOR)
        and gold + 1e-3 >= OPENING_PURCHASE_COST
    )
    if not state.opening_purchase_done and round_number == 1 and opening_legal:
        state.opening_purchase_done = True
        return [BUY_GIANT_AXE - 1, BUY_IRON_ARMOR - 1]
    return []


def update_berserker_rule_state(
    state: BerserkerRuleState,
    events: Iterable[dict[str, Any]],
    seat: int,
) -> BerserkerRuleState:
    """按环境权威事件更新跨回合状态，与 JS 服务端规则逐项一致。"""
    for event in events:
        if int(event.get("actor", -1)) != int(seat):
            continue
        if event.get("type") == "pray" and event.get("success") is True:
            state.pending_armor_purchase = True
        elif event.get("type") == "attack":
            delta = 20 if event.get("outcome") == "fullBlock" else -15
            state.prayer_chance_pct = max(
                0, min(100, state.prayer_chance_pct + delta)
            )
    return state


def scripted_berserker_actions(
    obs: np.ndarray,
    action_mask: np.ndarray,
    buy_mask: np.ndarray,
    states: Sequence[BerserkerRuleState],
    rng: np.random.Generator,
    *,
    max_rounds: int = 30,
) -> tuple[np.ndarray, list[list[int]]]:
    """批量产生规则模型动作与 0 基装备购买列表。"""
    obs = np.asarray(obs, dtype=np.float32)
    action_mask = np.asarray(action_mask, dtype=np.float32)
    buy_mask = np.asarray(buy_mask, dtype=np.float32)
    n = obs.shape[0]
    if len(states) < n:
        raise ValueError("每个规则席位都必须有自己的 BerserkerRuleState")
    actions = np.zeros(n, dtype=np.int64)
    buys: list[list[int]] = []
    for i in range(n):
        state = states[i]
        actions[i] = choose_berserker_action(action_mask[i], state, rng)
        buys.append(
            choose_berserker_buys(
                obs[i],
                buy_mask[i],
                state,
                max_rounds=max_rounds,
            )
        )
    return actions, buys


# 保留导入侧可读的常量，避免误把规则模型写成另一套动作/装备编号。
assert BUY_NONE == 0
assert (ATTACK, SKILL, PRAY, HEAL, BLOCK) == (0, 1, 2, 3, 4)
