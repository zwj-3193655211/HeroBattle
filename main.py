# main.py - 主程序模块
import os
from hero_battle import Hero, Computer, process_actions, select_hero_and_skill, start_game
from game_data import HERO_POOL, SKILL_LIST, EQUIPMENT_POOL
from network import NetworkManager
import time
net = NetworkManager()
stop_wait = False  # 控制等待状态的全局变量


def load_rank():
    """从文件加载排行榜数据"""
    rank = []
    if os.path.exists("rank.txt"):
        try:
            with open("rank.txt", "r", encoding="utf-8") as f:
                for line in f:
                    name, rounds = line.strip().split(",")
                    rank.append((name, int(rounds)))
        except Exception as e:
            print(f"加载排行榜失败: {str(e)}")
    return sorted(rank, key=lambda x: x[1])[:10]  # 按回合数升序排序，取前10名


def show_rank():
    """显示排行榜"""
    print("\n════ 英雄榜 ════")
    rank = load_rank()
    if not rank:
        print("暂无数据")
        return
    for i, (name, rounds) in enumerate(rank, 1):
        print(f"{i}. {name} - 通关回合数: {rounds}")
    print("══════════════")


def show_rules():
    """显示游戏规则"""
    print("\n════ 英雄对决游戏规则 ════")

    print("\n【游戏目标】")
    print("• 击败对手，成为最后的胜利者！")
    print("• 游戏结束时，回合数越少排名越高，可上榜成为英雄榜中的传奇")

    print("\n【基本规则】")
    print("• 每个回合，玩家和敌人各有一次行动机会")
    print("• 游戏最多进行30回合，超过则按剩余血量判定胜负")
    print("• 当一方血量归零，另一方获胜")
    print("• 如果双方同时阵亡，则判定为玉石俱焚")

    print("\n【行动选择】")
    print("1. 攻击：造成[攻击力-30]到[攻击力]之间的随机伤害")
    print("2. 技能：根据所选技能造成固定伤害或回复生命值")
    print("3. 祈福：增加20点攻击力并获得100金币，但如被攻击则会打断")
    print("4. 恢复：回复250点生命值，但如被攻击则会打断")
    print("5. 格挡：可抵挡最多225点伤害，超出部分仍会受到")
    print("6. 查看状态：显示双方状态信息，不消耗行动")
    print("7. 购买装备：使用金币购买装备提升属性，不消耗行动")

    print("\n【技能系统】")
    print("• 技能使用后会进入冷却状态，需要等待数个回合才能再次使用")
    print("• 技能冷却时间会随使用次数增加而延长（基础冷却+已使用次数）")
    print("• 可选技能详情：")
    print("  - 火球术: 造成130点伤害，冷却2回合")
    print("  - 雷霆击: 造成150点伤害，冷却3回合")
    print("  - 毁灭斩: 造成200点伤害，冷却5回合")
    print("  - 冰爆: 造成100点伤害，冷却1回合")
    print("  - 旋风斩: 造成180点伤害，冷却4回合")
    print("  - 沐浴神光: 回复250点生命值，冷却3回合")

    print("\n游戏愉快！")
    print("══════════════")


def file_management():
    """文件管理功能，包括查看和清空排行榜"""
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


def main_menu():
    """主菜单功能，程序入口点"""
    global stop_wait
    while True:
        print("\n════ 英雄对决游戏 ════")
        print("1. 单机游戏")
        print("2. 联机对战")
        print("3. 查看排行榜")
        print("4. 游戏规则")
        print("5. 文件管理")
        print("6. 查看成就")
        print("0. 退出游戏")

        choice = input("请选择: ")
        if choice == '1':
            player_name = input("\n请输入存档名: ").strip()
            if not player_name:
                print("存档名不能为空！")
                continue
            start_game(player_name)  # 开始单人游戏
        elif choice == '2':
            start_online_game()  # 开始联机对战
        elif choice == '3':
            show_rank()  # 显示排行榜
        elif choice == '4':
            show_rules()  # 显示游戏规则
        elif choice == '5':
            file_management()  # 文件管理
        elif choice == '6':
            if os.path.exists("achievements.txt"):
                print("\n════ 成就记录 ════")
                with open("achievements.txt", "r", encoding="utf-8") as f:
                    print(f.read())
            else:
                print("暂无成就记录")
        elif choice == '0':
            print("感谢游玩！")
            break
        else:
            print("无效选择，请重新输入")
        stop_wait = False  # 重置等待状态


def wait_player():
    """等待对手决定"""
    global stop_wait
    start_time = time.time()
    while not stop_wait:
        elapsed_time = time.time() - start_time
        if elapsed_time >= 180:  # 3分钟等待时间
            print("等待超时，对手未响应")
            break
        time.sleep(1)


def start_online_game():
    global stop_wait
    print("\n═══ 联机对战 ═══")
    print("1. 创建房间")
    print("2. 加入房间")
    choice = input("请选择: ")

    if choice == '1':
        room_id = net.create_room()
        if room_id:
            print(f"房间创建成功，房间号: {room_id}")
            print("等待对手加入...")
            stop_wait = False
            start_time = time.time()
            # 等待对手加入
            while not stop_wait and time.time() - start_time < 180:
                data = net.receive()
                if data and isinstance(data, dict):
                    if data.get('type') == 'room_activated':
                        stop_wait = True
            if stop_wait:
                hero = select_hero_and_skill()
                print("已选择英雄，等待对手准备...")
                net.send("hero_selected", {
                    "status": "ready",
                    "hero": hero.to_dict(),  # 添加英雄数据
                    "skill": hero.skill.to_dict()  # 添加技能数据
                })
                # 新增同步点（移除旧等待循环）
                net.send("wait", {"status": "ready"})
                # 直接进入战斗准备
                start_online_battle("房主玩家", net, hero)
    elif choice == '2':
        room_id = input("输入房间号: ")
        if net.join_room(room_id):
            print("加入房间成功")
            stop_wait = False
            start_time = time.time()
            # 等待房主激活
            while not stop_wait and time.time() - start_time < 180:
                data = net.receive()
                if data and isinstance(data, dict):
                    if data.get('type') == 'status' and data.get('data') == 'READY':
                        stop_wait = True
            if stop_wait:
                hero = select_hero_and_skill()
                print("已选择英雄，通知房主...")
                net.send("hero_selected", {
                    "status": "ready",
                    "hero": hero.to_dict(),  # 添加完整英雄数据
                    "skill": hero.skill.to_dict()  # 添加完整技能数据
                })
                # 新增同步点（移除旧等待循环）
                net.send("wait", {"status": "ready"})
                # 直接进入战斗准备
                start_online_battle("挑战玩家", net, hero)


def start_online_battle(player_name, net, hero=None):
    try:
        print("等待服务器确认双方准备状态...")
        start_time = time.time()
        retry_count = 0
        max_retries = 10  # 增加重试次数
        while time.time() - start_time < 300:  # 延长至5分钟
            data = net.receive()
            if data:
                print(f"[DEBUG] 收到协议类型：{data.get('type')}")  # 调试日志
                if data.get("type") == "start":
                    print("双方都已准备完成，战斗开始！")
                    # 添加数据完整性校验
                    if all(key in data['data'] for key in ['enemy_hero', 'enemy_skill']):
                        enemy_hero_data = data.get("data").get("enemy_hero")
                        enemy_skill_data = data.get("data").get("enemy_skill")
                        # 创建对手英雄实例
                        from hero_battle import Hero, Skill
                        enemy_hero = Hero(enemy_hero_data["name"], enemy_hero_data["health"],
                                          enemy_hero_data["attack_power"])
                        enemy_hero.set_skill(
                            Skill(enemy_skill_data["name"], enemy_skill_data["damage"], enemy_skill_data["cool_down"]))
                        break
                    elif data.get("type") == "error":
                        print(f"服务器错误：{data.get('data')}")
                        return
                    else:
                        retry_count += 1
                        if retry_count >= max_retries:
                            print("超过最大重试次数，终止等待")
                            return
                        time.sleep(3)

        # 添加心跳线程
        def heartbeat():
            while True:
                net.send("heartbeat", {"timestamp": time.time()})
                time.sleep(5)

        threading.Thread(target=heartbeat, daemon=True).start()

        # 添加双重等待机制
        print("等待服务器确认双方准备状态...")
        start_time = time.time()
        while time.time() - start_time < 180:  # 3分钟最大等待时间
            data = net.receive()
            if data:
                if data.get("type") == "start":
                    print("双方都已准备完成，战斗开始！")
                    enemy_hero_data = data.get("data").get("enemy_hero")
                    enemy_skill_data = data.get("data").get("enemy_skill")
                    # 创建对手英雄实例
                    from hero_battle import Hero, Skill
                    enemy_hero = Hero(enemy_hero_data["name"], enemy_hero_data["health"],
                                      enemy_hero_data["attack_power"])
                    enemy_hero.set_skill(
                        Skill(enemy_skill_data["name"], enemy_skill_data["damage"], enemy_skill_data["cool_down"]))
                    break
                elif data.get("type") == "SYNC_COMPLETE":
                    continue  # 忽略同步完成消息，等待开始信号
                time.sleep(0.5)
        else:
            print("等待服务器响应超时")
            return

        print("联机战斗开始！")
        round_count = 1
        while hero.is_alive() and enemy_hero.is_alive():
            print(f"\n════ 第 {round_count} 回合 ════")

            # 玩家行动完成后发送等待状态
            finish = False
            while not finish:
                finish = hero.get_action(enemy_hero)

            # 发送玩家行动给服务器
            net.send("action", {"player_action": hero.current_action})

            # 等待对手行动
            while True:
                data = net.receive()
                if data and data.get("type") == "action":
                    enemy_hero.current_action = data.get("data").get("player_action")
                    break
                time.sleep(1)

            # 更新敌人的was_attacked状态
            if hero.current_action == 'attack' or hero.current_action == 'skill':
                enemy_hero.was_attacked = True

            # 更新玩家的was_attacked状态
            if enemy_hero.current_action == 'attack' or enemy_hero.current_action == 'skill':
                hero.was_attacked = True

            # 处理双方行动
            process_actions(hero, enemy_hero)

            # 更新冷却时间和状态
            for h in [hero, enemy_hero]:
                h.was_attacked = False  # 重置被攻击标记
                h.is_blocking = False  # 重置格挡状态
                h.current_action = None  # 重置当前行动
                h.cool_down = max(0, h.cool_down - 1)  # 技能冷却时间-1

            round_count += 1
            input("按回车继续...")

            # 检查是否到达回合上限
            if round_count > 30:
                print(f"\n════ 游戏结束 ════")
                if hero.health > enemy_hero.health:
                    print(f"🎉{hero.name} 获胜！")
                elif enemy_hero.health > hero.health:
                    print(f"🎉{enemy_hero.name} 获胜！")
                else:
                    print(f"🐉龙虎相争，点到为止！双方英雄血量相同，游戏以平局结束！")
                break

        # 游戏正常结束（有一方血量归零）
        if round_count <= 30:
            print(f"\n════ 游戏结束 ════")
            if not hero.is_alive() and not enemy_hero.is_alive():
                print(f"☠️玉石俱焚！游戏结束！")
            else:
                if hero.is_alive():
                    print(f"🎉{hero.name} 获胜！")
                else:
                    print(f"🎉{enemy_hero.name} 获胜！")


    except Exception as e:
        print(f"联机战斗异常：{str(e)}")

if __name__ == "__main__":
    main_menu()  # 程序入口点
