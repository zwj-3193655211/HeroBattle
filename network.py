# network.py - 网络通信模块
"""
本模块负责游戏的网络通信逻辑，实现了联机对战功能。
主要包括创建房间、加入房间、发送和接收游戏数据等功能。
使用TCP协议进行可靠通信，采用JSON格式进行数据交换。
"""
import socket
import json
import time
import threading
import hero_battle
from threading import RLock


def synchronized(func):
    """
    线程同步装饰器（无需传递锁参数）
    为NetworkManager类的方法设计的装饰器，自动使用实例中的lock
    """
    def wrapper(self, *args, **kwargs):
        with self.lock:
            return func(self, *args, **kwargs)
    return wrapper


class NetworkManager:
    """网络管理器类，处理客户端与服务器之间的所有通信"""

    def __init__(self, host='159.75.186.183', port=65432):
        """
        初始化网络管理器
        :param host: 服务器主机地址
        :param port: 服务器端口号
        """
        self.host = host
        self.port = port
        self.client_socket = None  # 客户端套接字
        self.is_host = False  # 是否为房主
        self.room_id = None  # 房间ID
        self.max_retries = 3  # 最大重试次数
        self.retry_delay = 2  # 重试间隔时间（秒）
        self.wait_event = threading.Event()  # 添加事件对象
        self.wait_event.clear()  # 初始状态为未设置
        self.lock = RLock()  # 添加线程锁

    def create_room(self):
        """
        创建游戏房间
        :return: 成功时返回房间ID，失败时返回None
        """
        for attempt in range(self.max_retries):
            try:
                # 创建socket连接
                self.client_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                self.client_socket.settimeout(10)  # 设置超时时间
                self.client_socket.connect((self.host, self.port))

                # 生成房间ID并发送创建房间请求
                self.room_id = str(int(time.time()))  # 使用时间戳作为房间ID
                self.send("room_create", {"room_id": self.room_id})
                self.is_host = True

                return self.room_id
            except (socket.timeout, ConnectionRefusedError) as e:
                # 处理连接超时或拒绝连接的情况
                print(f"连接服务器失败（错误ID: NW101）: {str(e)}")
                self.client_socket = None
                if attempt < self.max_retries - 1:
                    print(f"正在重试 {attempt + 1}/{self.max_retries}...")
                    time.sleep(self.retry_delay)
                else:
                    return None

    def join_room(self, room_id):
        """
        加入已存在的游戏房间
        :param room_id: 要加入的房间ID
        :return: 成功返回True，失败返回False
        """
        for attempt in range(self.max_retries):
            try:
                # 创建socket连接
                self.client_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                self.client_socket.settimeout(10)  # 设置超时时间
                self.client_socket.connect((self.host, self.port))
                self.room_id = room_id

                # 发送加入房间请求
                self.send("room_join", {"room_id": room_id})  # 替换原来的sendall调用
                print(f"Joined room: {self.room_id}")
                return True
            except (socket.timeout, ConnectionRefusedError) as e:
                # 处理连接失败的情况
                print(f"连接服务器失败（错误ID: NW102）: {str(e)}")
                self.client_socket = None
                if attempt < self.max_retries - 1:
                    print(f"正在重试 {attempt + 1}/{self.max_retries}...")
                    time.sleep(self.retry_delay)
                else:
                    return False

    def _create_message(self, msg_type, data):
        required_fields = {
            'hero_selected': ['status', 'hero', 'skill']
        }
        if msg_type in required_fields:
            if not all(field in data for field in required_fields[msg_type]):
                raise ValueError(f"Missing required fields for {msg_type} message")

        return {
            "type": msg_type,
            "data": data,
            "timestamp": time.time(),
            "version": "1.2"  # 更新协议版本
        }

    def send(self, msg_type, data):
        """发送消息到服务器（修正版）"""
        with self.lock:  # 直接在函数内部使用线程锁
            if msg_type == 'hero_selected':
                if not isinstance(data.get('hero'), dict):
                    raise ValueError('英雄数据格式错误')
                if not isinstance(data.get('skill'), dict):
                    raise ValueError('技能数据格式错误')
            try:
                message = {
                    "type": msg_type,
                    "data": data,
                    "timestamp": int(time.time())
                }
                if self.client_socket:
                    # 当发送wait类型消息时添加特殊处理
                    if msg_type == "wait":
                        self.client_socket.sendall(json.dumps(message).encode('utf-8'))
                    else:
                        # 使用标准消息格式
                        formatted_msg = self._create_message(msg_type, data)
                        self.client_socket.sendall(json.dumps(formatted_msg).encode('utf-8'))
            except Exception as e:
                print(f"发送消息失败：{str(e)}")

    def receive(self):
        """接收服务器消息（最终版）"""
        try:
            data = self.client_socket.recv(4096)
            if data:
                try:
                    message = json.loads(data.decode('utf-8'))
                    if message.get('type') == 'room_activated':
                        # 添加状态验证
                        if message.get('data') and 'status' in message['data']:
                            return message
                    if message.get('type') == 'stop_wait':
                        global stop_wait
                        stop_wait = True
                        # 返回完整的同步完成消息
                        return {
                            "type": "SYNC_COMPLETE",
                            "data": message.get('data', {}),
                            "timestamp": message.get('timestamp')
                        }
                    return message
                except json.JSONDecodeError:
                    return {"type": "raw_data", "data": data.decode('utf-8')}
            return None
        except socket.timeout:
            print("接收消息超时")
            return {"type": "timeout"}
        except Exception as e:
            print(f"接收消息失败：{str(e)}")
            return {"type": "error", "data": str(e)}

    def stop_wait(self):
        """
        停止等待
        """
        print("网络管理器：停止等待")
        hero_battle.stop_wait()  # 调用 player 端的 stop_wait

    def _validate_message_format(self, msg_type, data):
        if msg_type == 'hero_selected':
            if not isinstance(data.get('hero'), dict):
                raise ValueError('英雄数据格式错误')
            if not isinstance(data.get('skill'), dict):
                raise ValueError('技能数据格式错误')
        try:
            json.dumps(data)
        except TypeError as e:
            raise ValueError(f'无效的JSON格式: {str(e)}')