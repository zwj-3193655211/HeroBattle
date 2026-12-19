"""圣骑士纯规则对手（专门克制内置狂战士规则）。

规则不使用神经网络或权重：

* 固定使用圣骑士与「沐浴神光」，开局同时购买巨斧与铁甲；
* 技能就绪时必放技能（纯治疗技能不会被打断）；
* 按与狂战士规则完全相同的整数百分点口径，从权威事件追踪对手的祈福概率：
  对手普攻被完全格挡 +20，对手普攻没有被完全格挡 -15，范围 0–100%；
* 祈福概率为 0 时选择格挡：此时狂战士规则只会普攻，格挡可以吃掉普攻并反击；
* 祈福概率大于 0 时选择普攻：对手若祈福就被打断，若普攻则把祈福概率降低 15，
  直到重新归零，再回到格挡；
* 第 22 回合共享动作掩码禁止祈福，双方都无法祈福，技能冷却时选择格挡。

动作/购买接口与 ``scripted_berserker.py`` 一致：购买输出是环境使用的 0 基装备
下标列表，因为首回合会同时购买两件装备。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Sequence

import numpy as np

from sim.scripted_prayer import (
    ATTACK,
    BLOCK,
    BUY_GIANT_AXE,
    BUY_IRON_ARMOR,
    HEAL,
    PRAY,
    SKILL,
)

RULE_AI_ID = "paladin-rule"
PALADIN_HERO_NAME = "圣骑士"
HEALING_SKILL_NAME = "沐浴神光"
OPENING_PURCHASE_COST = 1000.0
BLOCK_PRAYER_THRESHOLD_PCT = 0


@dataclass
class PaladinRuleState:
    """每个规则席位独立维护的跨回合状态。"""

    opp_prayer_chance_pct: int = 0
    opening_purchase_done: bool = False


def _legal(mask: np.ndarray, index: int) -> bool:
    return 0 <= index < len(mask) and float(mask[index]) > 0.5


def choose_paladin_action(
    row_action_mask: np.ndarray,
    state: PaladinRuleState,
    *,
    block_threshold_pct: int = BLOCK_PRAYER_THRESHOLD_PCT,
) -> int:
    """技能优先；否则按对手当前祈福概率在格挡与普攻之间切换。"""
    if _legal(row_action_mask, SKILL):
        return SKILL
    if _legal(row_action_mask, PRAY):
        if state.opp_prayer_chance_pct <= int(block_threshold_pct):
            return BLOCK if _legal(row_action_mask, BLOCK) else ATTACK
        return ATTACK if _legal(row_action_mask, ATTACK) else BLOCK
    # 第 22 回合祈福被掩码禁用：对手（狂战士规则）也不能祈福，用格挡吃普攻。
    if _legal(row_action_mask, BLOCK):
        return BLOCK
    if _legal(row_action_mask, ATTACK):
        return ATTACK
    legal = np.flatnonzero(np.asarray(row_action_mask) > 0.5)
    return int(legal[0]) if legal.size else ATTACK


def choose_paladin_buys(
    row_obs: np.ndarray,
    row_buy_mask: np.ndarray,
    state: PaladinRuleState,
    *,
    max_rounds: int = 22,
) -> list[int]:
    """返回 0 基装备下标列表；只有首回合购买巨斧与铁甲。"""
    if state.opening_purchase_done:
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
    if round_number == 1 and opening_legal:
        state.opening_purchase_done = True
        return [BUY_GIANT_AXE - 1, BUY_IRON_ARMOR - 1]
    return []


def update_paladin_rule_state(
    state: PaladinRuleState,
    events: Iterable[dict[str, Any]],
    opp_seat: int,
) -> PaladinRuleState:
    """用对手的权威事件追踪其狂战士规则祈福概率。"""
    for event in events:
        if int(event.get("actor", -1)) != int(opp_seat):
            continue
        if event.get("type") == "attack":
            delta = 20 if event.get("outcome") == "fullBlock" else -15
            state.opp_prayer_chance_pct = max(
                0, min(100, state.opp_prayer_chance_pct + delta)
            )
    return state


def scripted_paladin_actions(
    obs: np.ndarray,
    action_mask: np.ndarray,
    buy_mask: np.ndarray,
    states: Sequence[PaladinRuleState],
    rng: np.random.Generator | None = None,
    *,
    max_rounds: int = 22,
    block_threshold_pct: int = BLOCK_PRAYER_THRESHOLD_PCT,
) -> tuple[np.ndarray, list[list[int]]]:
    """批量产生规则模型动作与 0 基装备购买列表（rng 仅为接口兼容保留）。"""
    del rng
    obs = np.asarray(obs, dtype=np.float32)
    action_mask = np.asarray(action_mask, dtype=np.float32)
    buy_mask = np.asarray(buy_mask, dtype=np.float32)
    n = obs.shape[0]
    if len(states) < n:
        raise ValueError("每个规则席位都必须有自己的 PaladinRuleState")
    actions = np.zeros(n, dtype=np.int64)
    buys: list[list[int]] = []
    for i in range(n):
        state = states[i]
        actions[i] = choose_paladin_action(
            action_mask[i],
            state,
            block_threshold_pct=block_threshold_pct,
        )
        buys.append(
            choose_paladin_buys(
                obs[i],
                buy_mask[i],
                state,
                max_rounds=max_rounds,
            )
        )
    return actions, buys


# 保留导入侧可读的常量，避免误把规则模型写成另一套动作/装备编号。
assert BUY_GIANT_AXE == 6
assert BUY_IRON_ARMOR == 4
assert (ATTACK, SKILL, PRAY, HEAL, BLOCK) == (0, 1, 2, 3, 4)
