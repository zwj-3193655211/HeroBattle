import random
import time
import os
from game_data import EQUIPMENT_POOL, SKILL_LIST, HERO_POOL

class Skill:
    def __init__(self, name, damage, cool_down):
        self.name = name
        self.damage = damage
        self.cool_down = cool_down
    
    def to_dict(self):
        return {
            "name": self.name,
            "damage": self.damage,
            "cool_down": self.cool_down
        }    

class Hero:
    def set_skill(self, skill):
        self.skill = skill
        self.cool_down = 0

    def __init__(self, name, health, attack_power):
        self.name = name
        self.health = health
        self.attack_power = attack_power
        self.gold = 1000
        self.num = 0
        self.was_attacked = False
        self.is_blocking = False
        self.current_action = None
        self.enemy = None
    def to_dict(self):
            return {
                "name": self.name,
                "health": self.health,
                "attack_power": self.attack_power
            }

    def attack(self, enemy):
        self.enemy = enemy
        self.current_action = 'attack'
        enemy.was_attacked = True

    def use_skill(self, enemy):
        self.enemy = enemy
        enemy.was_attacked = True
        if self.cool_down > 0:
            return False
        else:
            self.current_action = 'skill'
            self.cool_down = min(5, self.skill.cool_down + self.num)
            self.num += 1
            return True

    def is_alive(self):
        return self.health > 0

    def pray(self):
        self.current_action = 'pray'

    def heal(self):
        self.current_action = 'heal'

    def block(self):
        self.is_blocking = True
        self.current_action = 'block'

    def view_status(self, enemy):
        print(f"\n{self.name} 状态：HP={self.health} ATK={self.attack_power} GOLD={self.gold}")
        print(f"{enemy.name} 状态：HP={enemy.health} ATK={enemy.attack_power}")
        return False

    def buy_equipment(self):
        shop = EQUIPMENT_POOL
        print("\n═══ 商店 ════")
        for i, eq in enumerate(shop):
            print(
                f"[{i + 1}] {eq['name']:4} 攻+{eq['attack_bonus']:<3} 血+{eq['health_bonus']:<4} 价格:{eq['price']}")
        print("[0] 离开")
        while True:
            choice = input("选择装备：")
            if choice == '0':
                break
            else:
                try:
                    idx = int(choice) - 1
                    if 0 <= idx < len(shop):
                        if self.gold >= shop[idx]['price']:
                            self.gold -= shop[idx]['price']
                            self.attack_power += shop[idx]['attack_bonus']
                            self.health += shop[idx]['health_bonus']
                            print(f"购买成功！剩余金币：{self.gold}")
                        else:
                            print("金币不足，无法购买")
                except ValueError:
                    print("输入无效，请输入数字编号。")
                except:
                    print("输入发生错误，请重新输入。")

    def get_action(self, enemy):
        print("\n════ 你的回合 ════")
        print("1. 攻击", end=" ")
        print(f"2. 技能（{'冷却中' if self.cool_down > 0 else '可用'}）", end=" ")
        print("3. 祈福", end=" ")
        print("4. 恢复", end=" ")
        print("5. 格挡")
        print("      6. 查看状态", end=" ")
        print("   7. 购买装备")
        while True:
            choice = input("请选择行动：")
            if choice == '1':
                self.attack(enemy)
                return True
            elif choice == '2':
                if self.use_skill(enemy):
                    return True
                else:
                    print("技能冷却中")
            elif choice == '3':
                self.pray()
                return True
            elif choice == '4':
                self.heal()
                return True
            elif choice == '5':
                self.block()
                return True
            elif choice == '6':
                self.view_status(enemy)
            elif choice == '7':
                self.buy_equipment()
            else:
                print("无效选择，请重新输入")


def select_hero_and_skill():
    """
    选择英雄和技能
    :return: 选中的英雄对象
    """
    heroes = HERO_POOL

    print("\n═══ 选择英雄 ═══")
    for i, hero in enumerate(heroes):
        print(f"[{i+1}] {hero['name']} 生命值:{hero['health']} 攻击力:{hero['attack_power']}")

    while True:
        try:
            choice = int(input("请选择英雄: ")) - 1
            if 0 <= choice < len(heroes):
                selected_hero = heroes[choice]
                break
            else:
                print("无效选择，请重新输入")
        except ValueError:
            print("请输入数字")

    skills = SKILL_LIST

    print("\n═══ 选择技能 ═══")
    for i, skill in enumerate(skills):
        if skill['damage'] > 0:
            print(f"[{i+1}] {skill['name']} 伤害:{skill['damage']} 冷却:{skill['cool_down']}回合")
        else:
            print(f"[{i+1}] {skill['name']} 治疗:{-skill['damage']} 冷却:{skill['cool_down']}回合")

    while True:
        try:
            choice = int(input("请选择技能: ")) - 1
            if 0 <= choice < len(skills):
                selected_skill = skills[choice]
                break
            else:
                print("无效选择，请重新输入")
        except ValueError:
            print("请输入数字")

    hero = Hero(selected_hero['name'], selected_hero['health'], selected_hero['attack_power'])
    hero.set_skill(Skill(selected_skill['name'], selected_skill['damage'], selected_skill['cool_down']))
    return hero


def process_actions(player, computer):
    """
    处理玩家和电脑的行动结果
    :param player: 玩家角色
    :param computer: 电脑角色
    """
    if player.current_action == 'attack':
        damage = random.randint(player.attack_power - 30, player.attack_power)
        if computer.is_blocking:
            damage = max(0, damage - 225)
            computer.is_blocking = False
        computer.health -= damage
        print(f"{player.name}对{computer.name}造成了{damage}点伤害！")
    elif player.current_action == 'skill':
        if player.skill.damage > 0:
            damage = player.skill.damage
            if computer.is_blocking:
                damage = max(0, damage - 225)
                computer.is_blocking = False
            computer.health -= damage
            print(f"{player.name}使用{player.skill.name}对{computer.name}造成了{damage}点伤害！")
        else:
            player.health = min(player.health + 250, player.health + 250)
            print(f"{player.name}使用{player.skill.name}恢复了250点生命值！")
    elif player.current_action == 'pray' and not player.was_attacked:
        player.attack_power += 20
        player.gold += 100
        print(f"{player.name}祈福成功，攻击力+20，金币+100！")
    elif player.current_action == 'heal' and not player.was_attacked:
        player.health = min(player.health + 250, player.health + 250)
        print(f"{player.name}恢复了250点生命值！")
    elif player.current_action == 'block':
        print(f"{player.name}摆出了防御姿态！")

    if computer.current_action == 'attack':
        damage = random.randint(computer.attack_power - 30, computer.attack_power)
        if player.is_blocking:
            damage = max(0, damage - 225)
            player.is_blocking = False
        player.health -= damage
        print(f"{computer.name}对{player.name}造成了{damage}点伤害！")
    elif computer.current_action == 'skill':
        if computer.skill.damage > 0:
            damage = computer.skill.damage
            if player.is_blocking:
                damage = max(0, damage - 225)
                player.is_blocking = False
            player.health -= damage
            print(f"{computer.name}使用{computer.skill.name}对{player.name}造成了{damage}点伤害！")
        else:
            computer.health = min(computer.health + 250, computer.health + 250)
            print(f"{computer.name}使用{computer.skill.name}恢复了250点生命值！")
    elif computer.current_action == 'pray' and not computer.was_attacked:
        computer.attack_power += 20
        computer.gold += 100
        print(f"{computer.name}祈福成功，攻击力+20，金币+100！")
    elif computer.current_action == 'heal' and not computer.was_attacked:
        computer.health = min(computer.health + 250, computer.health + 250)
        print(f"{computer.name}恢复了250点生命值！")
    elif computer.current_action == 'block':
        print(f"{computer.name}摆出了防御姿态！")

    if player.cool_down > 0:
        player.cool_down -= 1
    if computer.cool_down > 0:
        computer.cool_down -= 1

    player.was_attacked = False
    computer.was_attacked = False

class Computer(Hero):
    def __init__(self, name, health, attack_power):
        super().__init__(name, health, attack_power)
        self.build_strategy = random.randint(1, 6)
        self.action_strategy = {
            1: {'pray': 2, 'block': 6, 'attack': 4, 'heal': 2},
            2: {'pray': 2, 'block': 3, 'attack': 5, 'heal': 0},
            3: {'pray': 3, 'block': 1, 'attack': 5, 'heal': 0},
            4: {'pray': 1, 'block': 4, 'attack': 4, 'heal': 1},
            5: {'pray': 2, 'block': 6, 'attack': 4, 'heal': 0},
            6: {'pray': 0, 'block': 2, 'attack': 5, 'heal': 1},
        }

    def buy_equipment(self):
        equipments = [
            {"name": "匕首", "attack_bonus": 10, "health_bonus": 0, "price": 100},
            {"name": "布甲", "attack_bonus": 0, "health_bonus": 120, "price": 100},
            {"name": "长剑", "attack_bonus": 25, "health_bonus": 0, "price": 200},
            {"name": "铁甲", "attack_bonus": 0, "health_bonus": 600, "price": 400},
            {"name": "命运圣剑", "attack_bonus": 135, "health_bonus": 0, "price": 1100},
            {"name": "巨斧", "attack_bonus": 62, "health_bonus": 0, "price": 500},
            {"name": "泰坦之心", "attack_bonus": 0, "health_bonus": 1600, "price": 1100},
            {"name": "荆棘护盾", "attack_bonus": 30, "health_bonus": 800, "price": 800}
        ]
        build_paths = [
            [equipments[3]] * 2 + [equipments[1]] * 10,  # 防御
            [equipments[5]] * 2 + [equipments[0]] * 10,  # 攻击
            [equipments[3]] * 2 + [equipments[1]] * 10,
            [equipments[5]] * 2 + [equipments[0]] * 10,
            [equipments[3]] * 2 + [equipments[1]] * 10,
            [equipments[5]] * 2 + [equipments[0]] * 10,
        ]
        target_equipments = build_paths[self.build_strategy - 1]
        for eq in target_equipments:
            while self.gold >= eq["price"]:
                self.gold -= eq["price"]
                self.attack_power += eq["attack_bonus"]
                self.health += eq["health_bonus"]
                print(f"{self.name}购买了 {eq['name']}")

    def take_action(self, enemy):
        self.buy_equipment()
        actions = []
        if self.cool_down <= 0:
            actions += ['skill'] * 10 + ['attack'] * 5
        strategy = self.action_strategy[self.build_strategy]
        actions += ['pray'] * strategy['pray']
        actions += ['block'] * strategy['block']
        actions += ['attack'] * strategy['attack']
        actions += ['heal'] * strategy['heal']
        act = random.choice(actions)
        if act == 'attack':
            self.attack(enemy)
            return True
        elif act == 'pray':
            self.current_action = 'pray'
            return True
        elif act == 'heal':
            self.current_action = 'heal'
            return True
        elif act == 'skill':
            if self.use_skill(enemy):
                return True
            else:
                print("技能冷却中")
                return False
        elif act == 'block':
            self.block()
            return True
        return "未知错误"


def save_rank(name, rounds):
    try:
        with open("rank.txt", "a", encoding="utf-8") as f:
            f.write(f"{name},{rounds}\n")
    except Exception as e:
        print(f"保存排行榜失败: {str(e)}")


def load_rank():
    rank = []
    if os.path.exists("rank.txt"):
        try:
            with open("rank.txt", "r", encoding="utf-8") as f:
                for line in f:
                    name, rounds = line.strip().split(",")
                    rank.append((name, int(rounds)))
        except Exception as e:
            print(f"加载排行榜失败: {str(e)}")
    return sorted(rank, key=lambda x: x[1], reverse=True)[:10]


def show_rank():
    print("\n════ 英雄榜 ════")
    rank = load_rank()
    rank = sorted(rank, key=lambda x: x[1])
    if not rank:
        print("暂无数据")
        return
    for i, (name, rounds) in enumerate(rank, 1):
        print(f"{i}. {name} - 通关回合数: {rounds}")
    print("══════════════")


def show_rules():
    print("\n════ 游戏规则 ════")
    print("1. 每个回合玩家可以选择行动（攻击、技能等），查看状态和购买不算行动")
    print("2. 敌人会随机行动，可购买装备提升属性")
    print("3. 血量归零则战败，回合数越高排名越高")
    print("4. 祈福可提升20攻击和100金币，恢复可回复250生命")
    print("5. 普通攻击伤害是[ATK - 30,ATK]间的随机数")
    print("6. 格挡可以反弹225伤害下的普攻，伤害超过225只能减伤")
    print('''7.技能介绍:
    火球术: 造成130点伤害，冷却2回合
    雷霆击: 造成150伤害，冷却3回合
    毁灭斩: 造成200点伤害，冷却5回合
    冰爆: 造成100点伤害，冷却1回合
    旋风斩: 造成180伤害，冷却4回合
    沐浴神光: 不造成伤害，回复250血量，冷却3回合，可以打断敌人
    注：技能每使用一次冷却时间+1（冷却上限 5 回合）''')
    print("8. 30回合时未决胜负，将按照血量优胜")
    print("══════════════")


def file_management():
    print("\n═══ 文件管理 ═══")
    print("1. 查看排行榜文件")
    print("2. 清空排行榜数据")
    print("0. 返回主菜单")
    while True:
        choice = input("选择操作: ")
        if choice == '1':
            if os.path.exists("rank.txt"):
                with open("rank.txt", "r", encoding="utf-8") as f:
                    print("\n当前排行榜文件内容:")
                    print(f.read())
            else:
                print("排行榜文件不存在")
        elif choice == '2':
            if os.path.exists("rank.txt"):
                os.remove("rank.txt")
                print("已清空排行榜数据")
            else:
                print("排行榜文件不存在")
        elif choice == '0':
            return
        else:
            print("无效选择")


def save_achievement(player_name, achievement):
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    emoji_map = {
        "玻璃大炮": "🔥",
        "不灭铁壁": "🛡️",
        "千载难逢": "🐉",
        "玉石俱焚": "☠️"
    }
    emoji = emoji_map.get(achievement, "🎉")
    try:
        with open("achievements.txt", "a", encoding="utf-8") as f:
            f.write(f"{timestamp} - {player_name} 解锁成就：{achievement} {emoji}\n")
        print(f"\n🎮 成就解锁：{achievement} {emoji}")
    except Exception as e:
        print(f"成就保存失败: {str(e)}")


def start_game(player_name):
    skill = [
        Skill("火球术", 130, 2),
        Skill("雷霆击", 150, 3),
        Skill("毁灭斩", 200, 5),
        Skill("冰爆", 100, 1),
        Skill("旋风斩", 180, 4),
        Skill("沐浴神光", 0, 3)
    ]
    hero_pool = [
        {"name": "圣骑士", "health": 1200, "attack_power": 85},
        {"name": "游侠", "health": 1000, "attack_power": 100},
        {"name": "法师", "health": 900, "attack_power": 120},
        {"name": "狂战士", "health": 1100, "attack_power": 90},
        {"name": "牧师", "health": 1050, "attack_power": 95},
        {"name": "刺客", "health": 950, "attack_power": 130},
        {"name": "战士", "health": 1300, "attack_power": 80}
    ]
    print("════ 选择你的英雄 ════")
    for i, hero_info in enumerate(hero_pool):
        print(f"{i + 1}. {hero_info['name']} (HP:{hero_info['health']} ATK:{hero_info['attack_power']})")
    while True:
        try:
            choice = int(input("输入编号：")) - 1
            if 0 <= choice < len(hero_pool):
                break
            else:
                print("编号超出范围，请重新输入。")
        except ValueError:
            print("输入无效，请输入数字编号。")
    player_info = hero_pool[choice]
    hero1 = Hero(player_info["name"], player_info["health"], player_info["attack_power"])
    while True:
        try:
            choice_skill = int(input("选择技能：1.火球术 2.雷霆击 3.毁灭斩 4.冰爆 5.旋风斩 6.沐浴神光 :"))
            if 1 <= choice_skill <= 6:
                break
            else:
                print("技能编号超出范围，请重新输入。")
        except ValueError:
            print("输入无效，请输入数字编号。")
    hero1.set_skill(skill[choice_skill - 1])
    print(
        f"你选择了：{hero1.name} HP:{hero1.health} ATK:{hero1.attack_power} 技能：{hero1.skill.name} {hero1.skill.damage} 冷却:{hero1.skill.cool_down}")
    enemy_info = random.choice([h for h in hero_pool if h != player_info])
    hero2 = Computer(enemy_info["name"], enemy_info["health"], enemy_info["attack_power"])
    hero2.set_skill(skill[random.randint(0, len(skill) - 1)])
    print(
        f"敌人是：{hero2.name} HP:{hero2.health} ATK:{hero2.attack_power} 技能：{hero2.skill.name} {hero2.skill.damage} 冷却:{hero2.skill.cool_down}")
    hero2.buy_equipment()
    round_count = 1
    while hero1.is_alive() and hero2.is_alive():
        print(f"\n════ 第 {round_count} 回合 ════")
        hero2.buy_equipment()
        finish = False
        while not finish:
            finish = hero1.get_action(hero2)
        if hero2.is_alive():
            hero2.take_action(hero1)
        print("\n════ 判定阶段 ════")
        for hero in [hero1, hero2]:
            if hero.current_action == 'attack':
                damage = random.randint(hero.attack_power - 30, hero.attack_power)
                if random.random() < 0.3:
                    damage *= 2
                    print(f"⚡{hero.name} 触发暴击！")
                if hero.enemy.is_blocking:
                    if damage < 225:
                        print(f"🛡️{hero.enemy.name} 完全格挡！反弹 {damage} 伤害！")
                        hero.health -= damage
                    else:
                        effective_damage = damage - 225
                        print(f"🛡️{hero.enemy.name} 格挡部分伤害，受到 {effective_damage}点伤害！")
                        hero.enemy.health -= effective_damage
                else:
                    hero.enemy.health -= damage
                print(f"🗡️{hero.name} 攻击造成 {damage} 点伤害！")
            elif hero.current_action == 'skill':
                if hero.skill.name == "沐浴神光":
                    hero.health += 250
                    print(f"💖{hero.name} 回复 250 生命值！当前 HP: {hero.health}")
                else:
                    hero.enemy.health -= hero.skill.damage
                    print(f"🎇{hero.name} 技能造成 {hero.skill.damage} 伤害！")
            elif hero.current_action == 'pray':
                if hero.was_attacked:
                    print(f"🍀{hero.name} 祈福被打断！")
                else:
                    hero.attack_power += 20
                    hero.gold += 100
                    print(f"🍀{hero.name} 祈福成功！攻击+20，金币+100")
            elif hero.current_action == 'heal':
                if hero.was_attacked:
                    print(f"💔{hero.name} 恢复被打断！")
                else:
                    hero.health += 250
                    print(f"💖{hero.name} 恢复 250 生命值！")
            elif hero.current_action == 'block':
                print(f"🛡️{hero.name} 使用了格挡！")
        for hero in [hero1, hero2]:
            hero.was_attacked = False
            hero.is_blocking = False
            hero.current_action = None
            hero.cool_down = max(0, hero.cool_down - 1)
        round_count += 1
        input("按回车继续...")
        if round_count > 30:
            print("\n════ 龙争虎斗点到为止 ════")
            if hero1.health > hero2.health:
                print(f"🎉{hero1.name} 以血量优势获胜！")
                save_rank(player_name, round_count - 1)
                save_achievement(player_name, "不灭铁壁")
            elif hero2.health > hero1.health:
                print(f"❌{hero1.name} 战败，敌人 {hero2.name} 获胜！")
                save_rank(player_name, round_count - 1)
            else:
                print("🐉 龙争虎斗，势均力敌！ 🐯")
                save_achievement(player_name, "千载难逢")
            break
    print(f"\n════ 游戏结束 ════")
    if round_count <= 30:
        if hero1.is_alive():
            print(f"🎉{hero1.name} 获胜！")
            save_rank(player_name, round_count - 1)
            if round_count - 1 <= 10:
                save_achievement(player_name, "玻璃大炮")
        elif hero2.is_alive():
            print(f"🎉{hero2.name} 获胜！")
            save_rank(player_name, round_count - 1)
        else:
            print("☠️ 龙争虎斗，玉石俱焚！")
            save_achievement(player_name, "玉石俱焚")
