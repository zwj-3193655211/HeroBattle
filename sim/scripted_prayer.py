"""祈福规则教师：防守/祈福攒钱，并在 1100 金选择纯生存或攻防混合神装。

这个策略不是运行时 AI 的替代品，而是训练用的示范/陪练策略，用来给 PPO
注入「祈福 → 凑够 1100 金 → 购买泰坦之心或荆棘护盾」的行为记忆。
它同时示范刺客用 700 金命运圣剑和分段攻击装备的更早成形路线。

输入数组与 `sim/train_ppo.py` / `sim/eval.py` 的 batch 界面一致：
  - obs: [N, 39]，self 在前 19 维，opp 在后 19 维
  - action_mask: [N, 5]，顺序为 attack/skill/pray/heal/block
  - buy_mask: [N, 10]，下标 0=不买，1..9 对应 EQUIPMENT_POOL
"""

from __future__ import annotations

import numpy as np

ATTACK = 0
SKILL = 1
PRAY = 2
HEAL = 3
BLOCK = 4

# 10 维购买掩码：0=不买；1 匕首，2 布甲，3 长剑，4 铁甲，
# 5 命运圣剑，6 巨斧，7 泰坦之心，8 荆棘护盾，9 板甲。
BUY_NONE = 0
BUY_DAGGER = 1
BUY_CLOTH_ARMOR = 2
BUY_LONG_SWORD = 3
BUY_IRON_ARMOR = 4
BUY_DESTINY_SWORD = 5
BUY_GIANT_AXE = 6
BUY_TITAN_HEART = 7
BUY_THORN_SHIELD = 8
BUY_PLATE_ARMOR = 9
GOD_PRICE = 1100.0
DESTINY_SWORD_PRICE = 700.0
# 距离 1100 神装最多两次成功祈福（+100/次）时才值得憋钱，即 900 金起。
GOD_SAVE_MIN_GOLD = 900.0


def _weighted_choice(rng: np.random.Generator, choices: list[tuple[int, float]]) -> int:
    legal = [(idx, max(0.0, float(w))) for idx, w in choices if w > 0.0]
    if not legal:
        return ATTACK
    total = sum(w for _, w in legal)
    roll = float(rng.random()) * total
    acc = 0.0
    for idx, weight in legal:
        acc += weight
        if roll < acc:
            return int(idx)
    return int(legal[-1][0])


def choose_scripted_buy(
    row_obs: np.ndarray,
    row_buy_mask: np.ndarray,
    rng: np.random.Generator,
) -> int:
    """900 金起囤神装；刺客可用 700 金圣剑提前成形，1100 金按形势选两件神装。"""
    gold = float(row_obs[3]) * 1500.0
    hp_ratio = float(row_obs[0])
    attack_norm = float(row_obs[1])
    round_num = float(row_obs[38]) * 22.0
    deadly = float(row_obs[18]) > 0.5
    tank_trait = float(row_obs[12]) > 0.5 or float(row_obs[13]) > 0.5
    sword_ok = float(row_buy_mask[BUY_DESTINY_SWORD]) > 0.5
    heart_ok = float(row_buy_mask[BUY_TITAN_HEART]) > 0.5
    thorn_ok = float(row_buy_mask[BUY_THORN_SHIELD]) > 0.5
    plate_ok = float(row_buy_mask[BUY_PLATE_ARMOR]) > 0.5

    if gold + 1e-3 >= GOD_PRICE and (heart_ok or thorn_ok):
        if heart_ok and thorn_ok:
            if tank_trait or hp_ratio < 0.75:
                return BUY_TITAN_HEART
            if deadly:
                return BUY_THORN_SHIELD
            if attack_norm > 0.55:
                return BUY_TITAN_HEART
            return BUY_THORN_SHIELD if rng.random() < 0.65 else BUY_TITAN_HEART
        return BUY_THORN_SHIELD if thorn_ok else BUY_TITAN_HEART

    # 致命让装备攻击乘算；健康刺客达到 700 金即可买圣剑，再补生命或长剑。
    if deadly and hp_ratio >= 0.75 and sword_ok and gold + 1e-3 >= DESTINY_SWORD_PRICE:
        return BUY_DESTINY_SWORD

    # 首回合给守卫/铁壁示范一次中档生命件；后续不再重复购买，保证仍能攒到神装。
    if round_num <= 1.05 and gold + 1e-3 >= 1000.0 and plate_ok and tank_trait:
        return BUY_PLATE_ARMOR

    if gold + 1e-3 >= GOD_SAVE_MIN_GOLD:
        return BUY_NONE

    tank_trait = tank_trait or float(row_obs[17]) > 0.5

    def legal(index: int) -> bool:
        return float(row_buy_mask[index]) > 0.5

    # 低于 300 金不扫布甲/匕首，先攒到第一件有效常规装备。
    if gold + 1e-3 < 300.0:
        return BUY_NONE
    if deadly or (attack_norm > 0.45 and hp_ratio >= 0.75):
        preference = (BUY_GIANT_AXE, BUY_LONG_SWORD, BUY_IRON_ARMOR)
    elif tank_trait or hp_ratio < 0.75:
        preference = (BUY_IRON_ARMOR,)
    else:
        preference = (BUY_LONG_SWORD, BUY_IRON_ARMOR)
    for index in preference:
        if legal(index):
            return index
    return BUY_NONE


def choose_scripted_action(
    row_obs: np.ndarray,
    row_action_mask: np.ndarray,
    rng: np.random.Generator,
) -> int:
    hp_ratio = max(0.0, float(row_obs[0]))
    opp_hp_ratio = max(0.0, float(row_obs[19]))
    round_num = float(row_obs[38]) * 22.0
    skill_ok = float(row_action_mask[SKILL]) > 0.5
    skill_is_damage = float(row_obs[6]) > 0.01
    skill_is_heal = float(row_obs[7]) > 0.01
    opp_skill_is_heal = float(row_obs[26]) > 0.01
    heal_ok = float(row_action_mask[HEAL]) > 0.5
    block_ok = float(row_action_mask[BLOCK]) > 0.5
    damaging_skill_ok = skill_ok and skill_is_damage
    healing_skill_ok = skill_ok and skill_is_heal

    # 能击杀时优先收尾，避免无限防守
    if opp_hp_ratio < 0.30:
        return _weighted_choice(
            rng,
            [
                (ATTACK, 0.48),
                (SKILL, 0.35 if damaging_skill_ok else 0.0),
                (PRAY, 0.12),
                (BLOCK, 0.05 if block_ok else 0.0),
            ],
        )

    # 低血量优先保命，但仍保留少量祈福作为反打窗口
    if hp_ratio < 0.35:
        return _weighted_choice(
            rng,
            [
                (SKILL, 0.55 if healing_skill_ok else 0.0),
                (HEAL, 0.25 if heal_ok else 0.0),
                (BLOCK, 0.15 if block_ok else 0.0),
                (PRAY, 0.05),
                (ATTACK, 0.0 if healing_skill_ok or heal_ok else 0.25),
            ],
        )

    # 中/高血量：开局防守 + 祈福攒钱，后期逐渐转为进攻收尾
    if hp_ratio < 0.70:
        weights = {
            BLOCK: 0.36 if block_ok else 0.0,
            PRAY: 0.34,
            HEAL: 0.16 if heal_ok else 0.0,
            SKILL: 0.10 if (damaging_skill_ok or healing_skill_ok) else 0.0,
            ATTACK: 0.04,
        }
    elif round_num >= 16.0:
        weights = {
            ATTACK: 0.24,
            SKILL: 0.23 if damaging_skill_ok else 0.0,
            PRAY: 0.28,
            BLOCK: 0.25 if block_ok else 0.0,
            HEAL: 0.0,
        }
    else:
        weights = {
            ATTACK: 0.10,
            SKILL: 0.10 if (damaging_skill_ok or healing_skill_ok) else 0.0,
            PRAY: 0.42,
            BLOCK: 0.38 if block_ok else 0.0,
            HEAL: 0.0,
        }

    # 对手带纯治疗技能时，更偏向用祈福吃它的治疗回合
    if opp_skill_is_heal and hp_ratio >= 0.35:
        weights[PRAY] += 0.12
        weights[BLOCK] = max(0.0, weights[BLOCK] - 0.08)
        weights[ATTACK] = max(0.0, weights[ATTACK] - 0.04)

    return _weighted_choice(rng, [(idx, weights[idx]) for idx in range(5)])


def scripted_prayer_actions(
    obs: np.ndarray,
    action_mask: np.ndarray,
    buy_mask: np.ndarray,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    """批量输出规则教师的动作与购买选择。"""
    obs = np.asarray(obs, dtype=np.float32)
    action_mask = np.asarray(action_mask, dtype=np.float32)
    buy_mask = np.asarray(buy_mask, dtype=np.float32)
    n = obs.shape[0]
    actions = np.zeros(n, dtype=np.int64)
    buys = np.zeros(n, dtype=np.int64)
    for i in range(n):
        buys[i] = choose_scripted_buy(obs[i], buy_mask[i], rng)
        action = choose_scripted_action(obs[i], action_mask[i], rng)
        if action_mask[i, action] <= 0.5:
            legal = np.flatnonzero(action_mask[i] > 0.5)
            action = int(legal[0]) if legal.size else ATTACK
        actions[i] = action
    return actions, buys
