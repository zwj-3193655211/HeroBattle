# server.py - 服务器模块
import socket
import threading
import json
import time


class GameServer:
    """游戏服务器类，用于处理网络连接和消息转发"""

    def __init__(self, host='0.0.0.0', port=65432):
        """
        初始化服务器
        :param host: 监听地址，默认0.0.0.0(所有网卡)
        :param port: 监听端口，默认65432
        """
        self.host = host  # 服务器监听地址
        self.port = port  # 服务器监听端口
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)  # 创建TCP套接字
        self.rooms = {}  # 房间字典，key为房间ID，value为房间信息
        self.room_ready = {}  # 房间准备状态
        self.player_connections = {}  # 玩家连接信息
        self.lock = threading.Lock()  # 线程锁，用于保护共享资源

    def start(self):
        """启动服务器，监听客户端连接"""
        try:
            self.sock.bind((self.host, self.port))
            self.sock.listen()
            print(f"服务器已启动，监听端口：{self.port}")
            while True:
                conn, addr = self.sock.accept()
                print(f"新连接：{addr}")
                threading.Thread(target=self.handle_client, args=(conn, addr)).start()
        except Exception as e:
            print(f"服务器启动时发生错误：{str(e)}")
        finally:
            self.sock.close()

    def handle_client(self, conn, addr):
        """
        处理客户端连接
        :param conn: 客户端连接套接字
        :param addr: 客户端地址
        """
        room_id = None
        player_index = None
        try:
            # 接收初始握手数据
            data = conn.recv(1024)
            if not data:
                return

            try:
                message = json.loads(data.decode('utf-8'))
            except json.JSONDecodeError:
                # 尝试兼容旧版客户端直接发送房间号的情况
                try:
                    room_id = data.decode('utf-8')
                    message = {'type': 'room_join', 'data': {'room_id': room_id}, 'timestamp': time.time()}
                except:
                    print(f"客户端 {addr} 发送了无效的数据")
                    return

            # 验证消息格式
            required_keys = ['type', 'data', 'timestamp']
            if not isinstance(message, dict) or not all(k in message for k in required_keys):
                conn.sendall(json.dumps({
                    "type": "error",
                    "data": "INVALID_FORMAT",
                    "timestamp": int(time.time())
                }).encode('utf-8'))
                return

            # 处理房间创建/加入
            with self.lock:
                msg_type = message['type']

                # 根据消息类型处理请求
                if msg_type == 'room_create':
                    room_id = message['data'].get('room_id')
                    if not room_id or len(room_id) != 10:
                        conn.sendall(json.dumps({
                            "type": "error",
                            "data": "INVALID_ROOM_ID",
                            "timestamp": int(time.time())
                        }).encode('utf-8'))
                        return

                    if room_id not in self.rooms:
                        self.rooms[room_id] = {
                            "players": [None, None],
                            "status": "waiting",
                            "hero_selected": [False, False],
                            "wait_status": [False, False]  # 新增等待状态跟踪
                        }
                        self.room_ready[room_id] = [False, False]
                        print(f"创建房间：{room_id}")

                    player_index = 0
                    self.rooms[room_id]["players"][player_index] = conn
                    print(f"房主加入房间 {room_id}")

                elif msg_type == 'room_join':
                    room_id = message['data'].get('room_id')
                    if not room_id or len(room_id) != 10:
                        conn.sendall(json.dumps({
                            "type": "error",
                            "data": "INVALID_ROOM_ID",
                            "timestamp": int(time.time())
                        }).encode('utf-8'))
                        return

                    if room_id not in self.rooms:
                        conn.sendall(json.dumps({
                            "type": "error",
                            "data": "ROOM_NOT_FOUND",
                            "timestamp": int(time.time())
                        }).encode('utf-8'))
                        return

                    player_index = 1
                    if self.rooms[room_id]["players"][player_index] is not None:
                        conn.sendall(json.dumps({
                            "type": "error",
                            "data": "ROOM_FULL",
                            "timestamp": int(time.time())
                        }).encode('utf-8'))
                        return

                    self.rooms[room_id]["players"][player_index] = conn
                    print(f"玩家2加入房间 {room_id}")

            # 发送准备状态
            status_msg = {
                "type": "status",
                "data": "WAITING" if player_index == 0 else "READY",
                "timestamp": int(time.time())
            }
            conn.sendall(json.dumps(status_msg).encode('utf-8'))
            if player_index == 1:
                time.sleep(1)

            # 如果是第二个玩家加入，通知房主开始游戏
            if player_index == 1:
                # 初始化玩家数据容器
                player_data = [None, None]  # 将此行移动到此处

                # 通知房主
                try:
                    if self.rooms[room_id]["players"][0] and self.rooms[room_id]["players"][1]:
                        # 修改数据源为房间状态
                        self.rooms[room_id]["players"][0].sendall(json.dumps({
                            "type": "room_activated",
                            "data": {
                                "status": "READY",
                                "players": [
                                    self.rooms[room_id]["hero_selected"][0],
                                    self.rooms[room_id]["hero_selected"][1]
                                ]
                            },
                            "timestamp": int(time.time())
                        }).encode('utf-8'))
                        print(f"已发送完整的room_activated消息给房主")
                except Exception as e:
                    print(f"通知房主失败：{str(e)}")

            # 存储玩家英雄和技能信息
            player_data = [None, None]

            # 等待双方都准备完毕
            waiting_for_ready = True
            while waiting_for_ready:
                try:
                    data = conn.recv(4096)
                    if not data:
                        break

                    message = json.loads(data.decode('utf-8'))
                    if message.get('type') == 'hero_selected':
                        # 保存玩家英雄和技能信息到临时存储
                        if 'data' in message and isinstance(message['data'], dict):
                            msg_data = message['data']
                            # 确保数据中包含所需字段
                            if 'hero' in msg_data and 'skill' in msg_data:
                                player_data[player_index] = {
                                    "hero": msg_data['hero'],
                                    "skill": msg_data['skill']
                                }
                                print(f"已保存玩家{player_index + 1}的英雄和技能数据")
                            else:
                                print(f"玩家{player_index + 1}发送的数据缺少hero或skill字段")
                        else:
                            print(f"玩家{player_index + 1}发送的ready消息格式错误")

                        # 检查双方准备状态
                        with self.lock:
                            if all(p is not None for p in player_data):
                                # 添加双重验证确保数据完整性
                                if all('hero' in pd and 'skill' in pd for pd in player_data):
                                    time.sleep(1)
                                    # 添加连接状态检查
                                    for p in [0, 1]:
                                        if not self.rooms[room_id]["players"][p]:
                                            print(f"[WARN] 玩家{p + 1}连接已断开")
                                            continue

                                    # 为双方玩家创建对手数据包
                                    for p in [0, 1]:
                                        opponent = 1 - p
                                        start_packet = {
                                            "type": "start",
                                            "data": {
                                                "enemy_hero": player_data[opponent]["hero"],
                                                "enemy_skill": player_data[opponent]["skill"]
                                            },
                                            "timestamp": int(time.time())
                                        }

                                        # 获取对应玩家的连接对象
                                        target_conn = self.rooms[room_id]["players"][p]
                                        if target_conn:
                                            try:
                                                # 发送JSON格式数据包
                                                target_conn.sendall(
                                                    json.dumps(start_packet).encode('utf-8')
                                                )
                                                print(f"[SERVER] 已向玩家{p + 1}发送开始指令")  # 调试日志
                                            except Exception as send_error:
                                                print(f"发送开始指令失败：{str(send_error)}")
                                    # 结束等待循环
                                    waiting_for_ready = False

                except Exception as e:
                    print(f"等待准备时出错: {str(e)}")
                    break

            # 消息转发循环
            while True:
                try:
                    data = conn.recv(4096)
                    if not data:
                        break

                    # 验证消息格式
                    try:
                        message = json.loads(data.decode('utf-8'))
                        if not all(k in message for k in ['type', 'data', 'timestamp']):
                            continue
                    except:
                        continue

                    # 新增等待状态同步机制
                    if message.get('type') == 'wait':
                        with self.lock:
                            # 记录玩家等待状态
                            if room_id in self.rooms:
                                self.rooms[room_id]['wait_status'][player_index] = True

                                # 当双方都处于等待状态时触发继续
                                if all(self.rooms[room_id]['wait_status']):
                                    # 重置等待状态
                                    self.rooms[room_id]['wait_status'] = [False, False]

                                    # 通知双方停止等待
                                    for p in [0, 1]:
                                        target_conn = self.rooms[room_id]["players"][p]
                                        if target_conn:
                                            try:
                                                target_conn.sendall(json.dumps({
                                                    "type": "stop_wait",
                                                    "data": {},
                                                    "timestamp": int(time.time())
                                                }).encode('utf-8'))
                                            except Exception as e:
                                                print(f"发送停止等待指令失败：{str(e)}")
                        continue

                    # 转发给对手
                    opponent = self.rooms[room_id]["players"][1 - player_index]
                    if opponent:
                        opponent.sendall(data)

                except (ConnectionResetError, BrokenPipeError):
                    break

        except Exception as e:
            print(f"处理客户端时出错：{str(e)}")
        finally:
            with self.lock:
                if room_id and room_id in self.rooms:
                    self.rooms[room_id]["players"][player_index] = None
                    if all(p is None for p in self.rooms[room_id]["players"]):
                        del self.rooms[room_id]
                        print(f"房间 {room_id} 已关闭")
            conn.close()

    def send_to_all_players(self, room_id, message):
        """
        向房间内所有玩家发送消息
        :param room_id: 房间ID
        :param message: 消息内容
        """
        with self.lock:
            if room_id in self.rooms:
                for player in self.rooms[room_id]["players"]:
                    if player:
                        try:
                            player.sendall(json.dumps(message).encode('utf-8'))
                        except Exception as e:
                            print(f"发送消息失败：{str(e)}")


if __name__ == "__main__":
    server = GameServer()
    try:
        server.start()
    except KeyboardInterrupt:
        print("\n服务器已安全关闭")