"""反打规则教师。

针对真人陪练中观察到的模式设计，不替代运行时模型，只用于示范训练：

* 前段不急着买装备，用格挡和可用技能周旋；
* 对手进入残血、后段的防守节奏时，用祈福攒钱；
* 后段再把钱换成生命/攻防混合装备，最后用技能和普攻收尾。

接口与 ``scripted_prayer.py`` 一致：
  - obs: [N, 39]
  - action_mask: [N, 5]
  - buy_mask: [N, 10]，下标 0=不买，1..9 对应 EQUIPMENT_POOL
"""

from __future__ import annotations

import numpy as np

from sim.scripted_prayer import (
    ATTACK,
    BLOCK,
    BUY_CLOTH_ARMOR,
    BUY_DAGGER,
    BUY_DESTINY_SWORD,
    BUY_GIANT_AXE,
    BUY_IRON_ARMOR,
    BUY_LONG_SWORD,
    BUY_NONE,
    BUY_PLATE_ARMOR,
    BUY_THORN_SHIELD,
    BUY_TITAN_HEART,
    HEAL,
    PRAY,
    SKILL,
)


def _weighted_choice(rng: np.random.Generator, choices: list[tuple[int, float]]) -> int:
    legal = [(idx, max(0.0, float(weight))) for idx, weight in choices if weight > 0.0]
    if not legal:
        return ATTACK
    total = sum(weight for _, weight in legal)
    roll = float(rng.random()) * total
    acc = 0.0
    for idx, weight in legal:
        acc += weight
        if roll < acc:
            return int(idx)
    return int(legal[-1][0])


def _legal(mask: np.ndarray, index: int) -> bool:
    return 0 <= index < len(mask) and float(mask[index]) > 0.5


def _pick_legal(rng: np.random.Generator, mask: np.ndarray, preferences: tuple[int, ...]) -> int:
    available = [index for index in preferences if _legal(mask, index)]
    if not available:
        return BUY_NONE
    return int(available[int(rng.integers(0, len(available)))])


def choose_counter_buy(
    row_obs: np.ndarray,
    row_buy_mask: np.ndarray,
    rng: np.random.Generator,
) -> int:
    """前段留钱；进入后段后再购买装备，优先做出生命/攻防平衡。"""
    gold = float(row_obs[3]) * 1500.0
    hp_ratio = max(0.0, float(row_obs[0]))
    attack_norm = float(row_obs[1])
    opp_hp_ratio = max(0.0, float(row_obs[19]))
    round_num = float(row_obs[38]) * 30.0
    deadly = float(row_obs[18]) > 0.5
    tank_trait = float(row_obs[12]) > 0.5 or float(row_obs[13]) > 0.5

    # 前期刻意不买：先靠格挡和技能活下来，把 1000 金留到对手转守时使用。
    late_phase = round_num >= 10.0 or (round_num >= 7.0 and opp_hp_ratio <= 0.42)
    if not late_phase:
        return BUY_NONE

    # 神装包先检查；每回合最多购买一件，由环境执行先后顺序。
    if gold + 1e-3 >= 1100.0:
        if tank_trait or hp_ratio < 0.78:
            preference = (BUY_TITAN_HEART, BUY_THORN_SHIELD)
        elif deadly or opp_hp_ratio <= 0.45:
            preference = (BUY_THORN_SHIELD, BUY_TITAN_HEART)
        else:
            preference = (BUY_TITAN_HEART, BUY_THORN_SHIELD)
        if tank_trait or hp_ratio < 0.78 or deadly or opp_hp_ratio <= 0.45:
            picked = next(
                (index for index in preference if _legal(row_buy_mask, index)),
                BUY_NONE,
            )
        else:
            picked = _pick_legal(rng, row_buy_mask, preference)
        if picked != BUY_NONE:
            return picked

    # 1000 金只差一次祈福即可买神装，优先等一手；800~949 金则先买板甲。
    if (
        800.0 - 1e-3 <= gold < 950.0
        and _legal(row_buy_mask, BUY_PLATE_ARMOR)
    ):
        return BUY_PLATE_ARMOR

    # 已有明显血量优势、对手残血时，才把中价装备转成收尾伤害。
    aggressive = deadly or hp_ratio >= 1.02 or attack_norm >= 0.45
    if (
        gold + 1e-3 >= 700.0
        and aggressive
        and (opp_hp_ratio <= 0.45 or round_num >= 15.0)
        and _legal(row_buy_mask, BUY_DESTINY_SWORD)
    ):
        return BUY_DESTINY_SWORD
    if gold + 1e-3 >= 560.0 and aggressive and _legal(row_buy_mask, BUY_GIANT_AXE):
        return BUY_GIANT_AXE
    if gold + 1e-3 >= 440.0 and hp_ratio < 0.82 and _legal(row_buy_mask, BUY_IRON_ARMOR):
        return BUY_IRON_ARMOR
    return BUY_NONE


def choose_counter_action(
    row_obs: np.ndarray,
    row_action_mask: np.ndarray,
    rng: np.random.Generator,
) -> int:
    hp_ratio = max(0.0, float(row_obs[0]))
    attack_norm = float(row_obs[1])
    skill_damage = float(row_obs[6])
    skill_heal = float(row_obs[7])
    opp_hp_ratio = max(0.0, float(row_obs[19]))
    round_num = float(row_obs[38]) * 30.0

    skill_ok = _legal(row_action_mask, SKILL)
    heal_ok = _legal(row_action_mask, HEAL)
    block_ok = _legal(row_action_mask, BLOCK)
    damaging_skill_ok = skill_ok and skill_damage > 0.01
    healing_skill_ok = skill_ok and skill_heal > 0.01

    def legal_weights(weights: dict[int, float]) -> list[tuple[int, float]]:
        result: list[tuple[int, float]] = []
        for index, weight in weights.items():
            if weight <= 0.0:
                continue
            if index == SKILL and not skill_ok:
                continue
            if index == HEAL and not heal_ok:
                continue
            if index == BLOCK and not block_ok:
                continue
            result.append((index, weight))
        return result

    if hp_ratio < 0.34:
        return _weighted_choice(
            rng,
            legal_weights(
                {
                    SKILL: 0.62 if healing_skill_ok else 0.0,
                    HEAL: 0.25,
                    BLOCK: 0.20,
                    ATTACK: 0.05 if not (healing_skill_ok or heal_ok) else 0.0,
                }
            ),
        )

    if opp_hp_ratio <= 0.25:
        return _weighted_choice(
            rng,
            legal_weights(
                {
                    SKILL: 0.58 if damaging_skill_ok else 0.0,
                    ATTACK: 0.34,
                    BLOCK: 0.08,
                }
            ),
        )

    # 对手进入残血/后段防守期：此时祈福不容易被普攻节奏打断。
    late_phase = round_num >= 10.0 or (round_num >= 7.0 and opp_hp_ratio <= 0.42)
    equipped_or_late = (
        hp_ratio >= 1.08
        or attack_norm >= 0.47
        or round_num >= 17.0
    )

    if not late_phase:
        # 前段不买装、不主动对攻：技能优先，其余用格挡吃掉普攻。
        return _weighted_choice(
            rng,
            legal_weights(
                {
                    SKILL: 0.78 if (damaging_skill_ok or (healing_skill_ok and hp_ratio < 0.80)) else 0.0,
                    BLOCK: 0.20 if damaging_skill_ok else 0.78,
                    ATTACK: 0.02,
                }
            ),
        )

    if equipped_or_late:
        # 已有装备/进入收官：技能和普攻接管。
        return _weighted_choice(
            rng,
            legal_weights(
                {
                    SKILL: 0.58 if damaging_skill_ok else 0.0,
                    ATTACK: 0.34,
                    BLOCK: 0.08,
                }
            ),
        )

    return _weighted_choice(
        rng,
        legal_weights(
            {
                PRAY: 0.67,
                BLOCK: 0.23,
                SKILL: 0.07 if damaging_skill_ok else 0.0,
                ATTACK: 0.03,
            }
        ),
    )


def scripted_counter_actions(
    obs: np.ndarray,
    action_mask: np.ndarray,
    buy_mask: np.ndarray,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    """批量输出反打规则教师的动作与购买选择。"""
    obs = np.asarray(obs, dtype=np.float32)
    action_mask = np.asarray(action_mask, dtype=np.float32)
    buy_mask = np.asarray(buy_mask, dtype=np.float32)
    n = obs.shape[0]
    actions = np.zeros(n, dtype=np.int64)
    buys = np.zeros(n, dtype=np.int64)
    for i in range(n):
        buys[i] = choose_counter_buy(obs[i], buy_mask[i], rng)
        if not _legal(buy_mask[i], int(buys[i])):
            buys[i] = BUY_NONE
        action = choose_counter_action(obs[i], action_mask[i], rng)
        if not _legal(action_mask[i], action):
            legal = np.flatnonzero(action_mask[i] > 0.5)
            action = int(legal[0]) if legal.size else ATTACK
        actions[i] = action
    return actions, buys
