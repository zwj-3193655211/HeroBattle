# game_data.py - 数据定义模块
"""
本模块定义了游戏中的基础数据结构，包括装备池、技能列表和英雄池。
这些数据被其他模块引用，构成了游戏的通用数据。
"""

# 装备池定义，包含游戏中所有可购买的装备
# name: 装备名称
# attack_bonus: 装备提供的攻击力加成
# health_bonus: 装备提供的生命值加成
# price: 装备价格(金币)
EQUIPMENT_POOL = [
    {"name": "匕首", "attack_bonus": 10, "health_bonus": 0, "price": 100},     # 基础攻击装备
    {"name": "布甲", "attack_bonus": 0, "health_bonus": 120, "price": 100},     # 基础防御装备
    {"name": "长剑", "attack_bonus": 24, "health_bonus": 0, "price": 200},      # 中级攻击装备
    {"name": "铁甲", "attack_bonus": 0, "health_bonus": 600, "price": 400},     # 中级防御装备
    {"name": "命运圣剑", "attack_bonus": 135, "health_bonus": 0, "price": 1100}, # 高级攻击装备
    {"name": "巨斧", "attack_bonus": 62, "health_bonus": 0, "price": 500},      # 中级攻击装备
    {"name": "泰坦之心", "attack_bonus": 0, "health_bonus": 1600, "price": 1100}, # 高级防御装备
    {"name": "荆棘护盾", "attack_bonus": 30, "health_bonus": 800, "price": 800}  # 混合型装备
]

# 技能列表定义，包含游戏中所有可选择的技能
# name: 技能名称
# damage: 技能伤害值(0表示该技能为治疗技能)
# cool_down: 技能基础冷却回合数(使用后需要等待的回合数)
SKILL_LIST = [
    {"name": "火球术", "damage": 130, "cool_down": 2},  # 中等伤害，短冷却
    {"name": "雷霆击", "damage": 150, "cool_down": 3},  # 较高伤害，中等冷却
    {"name": "毁灭斩", "damage": 200, "cool_down": 5},  # 高伤害，长冷却
    {"name": "冰爆", "damage": 100, "cool_down": 1},    # 低伤害，极短冷却
    {"name": "旋风斩", "damage": 180, "cool_down": 4},  # 较高伤害，较长冷却
    {"name": "沐浴神光", "damage": 0, "cool_down": 3}   # 治疗技能，回复250生命值
]

# 英雄池定义，包含游戏中所有可选择的英雄
# name: 英雄名称
# health: 英雄初始生命值
# attack_power: 英雄初始攻击力
HERO_POOL = [
    {"name": "圣骑士", "health": 1200, "attack_power": 85},  # 高生命值，低攻击力，防御型英雄
    {"name": "游侠", "health": 1000, "attack_power": 100},   # 平衡型英雄
    {"name": "法师", "health": 900, "attack_power": 120},    # 低生命值，高攻击力，攻击型英雄
    {"name": "狂战士", "health": 1100, "attack_power": 90},  # 较高生命值，中等攻击力
    {"name": "牧师", "health": 1050, "attack_power": 95},    # 较高生命值，中等攻击力
    {"name": "刺客", "health": 950, "attack_power": 130},    # 低生命值，极高攻击力
    {"name": "战士", "health": 1300, "attack_power": 80}     # 极高生命值，低攻击力
]