# 英雄对战 HeroBattle

回合制英雄对战小游戏。**网页联机版（新）**：一台电脑当房主，手机 / 电脑 / 平板用浏览器打开同一网址即可对战——**手机不需要装 Python，也不需要线上服务器**。同一 Wi-Fi / 热点下直接局域网直连；跨网络可以用 cpolar 等内网穿透。

## 快速开始（网页版）

房主电脑需要 Node.js 18+（本机已装 v23）。

```powershell
cd D:\HeroBattle
node server.mjs
```

启动后终端会打印访问地址，例如：

```
本机打开：      http://localhost:8000
同一 Wi-Fi/热点：http://192.168.43.101:8000

🛜 正在启动 cpolar 内网穿透…
🌐 公网地址：  https://xxxx.r43.cpolar.top
```

1. 房主在电脑浏览器打开地址 → 输入名号 → **创建房间**，记下 4 位房间号。
2. 手机 / 另一台电脑：
   - **同一个 Wi-Fi 或手机热点** → 浏览器打开 `http://<电脑IP>:8000`，输入房间号加入；
   - **4G 或别处网络** → 浏览器打开终端显示的 `https://xxxx.r43.cpolar.top`，输入房间号加入。
3. 双方各自选英雄 + 技能 → 确认出战 → 开始回合制对战。

游戏网页里的大厅和房间页都会显示「同一 Wi-Fi / 热点」和「外网」两个地址，并各带一个复制按钮，直接发给好友即可。

> Windows 首次启动若弹出防火墙提示，请勾选「专用网络 + 公用网络」并允许，否则手机连不上。
> 公共 Wi-Fi / 校园网可能开启 AP 隔离（设备间不能互访），用手机热点最稳。

### 命令行参数

| 参数 | 说明 |
|---|---|
| `--port 9000` | 换一个监听端口（默认 8000） |
| `--no-tunnel` | 不启动 cpolar 穿透，只用局域网 |
| `--cpolar "D:\other\cpolar.exe"` | 指定 cpolar 可执行文件路径（默认 `D:\tools\cpolar\cpolar.exe`） |

也可用环境变量 `PORT`、`CPOLAR_PATH`。

### 关于自动穿透

- 房主服务会自动拉起 `cpolar http <端口>`，并从它的输出里解析出公网地址（优先 https）。
- cpolar 的原始输出包含 authtoken 等敏感信息，程序**只在内存里解析地址，不会打印原始日志**。
- 按 Ctrl+C 结束时，会一并关闭 cpolar 子进程（Windows 下用 taskkill 结束进程树）。
- cpolar 免费版**每次启动的公网域名都会变**，属于正常现象；需要固定域名请使用 cpolar 付费版或自建域名。
- 穿透失败不会影响局域网对战，终端会给出提示并继续以局域网模式运行。

## 已实现的功能

- 建房 / 4 位房间号加入 / 离开 / 断线自动重连（刷新页面恢复现场）
- 英雄（7 个）与技能（6 个）选择，双方都确认后才开战，选将阶段不暴露对手英雄
- 服务端权威回合判定（双方同时秘密出招，都提交后统一结算并推送战报）
  - 攻击 `[攻击力-30, 攻击力]` 随机伤害，20% 暴击翻倍
  - 技能伤害 / 治疗，冷却 = 基础冷却 + 已使用次数
  - 祈福（攻 +20、金币 +100）、恢复（+250 生命），被攻击或技能命中会打断
  - 格挡最多 225：不足 225 完全反弹，超出部分才扣血
  - 装备商店（8 件装备），不消耗行动；22 回合按血量判定；玉石俱焚 / 平局
- 结算面板：胜利 / 惜败 / 平局 / 玉石俱焚，双方同意后「再来一局」
- **历史战绩与复盘**：每局结束自动存档到 `data/history.json`，大厅可查看战绩列表、排行榜（按获胜回合数排序），点开任意一局可逐回合复盘，并可一键复制战报文本
- 手机优先的响应式界面，无需安装任何 App，也无第三方依赖

## 目录结构

```
server.mjs          Node 房主服务：静态页面 + 房间/对局 HTTP 接口 + SSE 实时推送
game.mjs            规则引擎（英雄/技能/装备数据与回合结算、胜负判定）
store.mjs           对局存档（data/history.json，原子写入，最多保留 500 局）
public/
  index.html        单页界面（大厅/房间/选将/战斗/商店/结算）
  style.css         墨色国风样式（移动端适配）
  app.js            客户端逻辑（原生 JS，无依赖）
tests/              node:test 自动化测试（规则引擎 + 双客户端完整对局）
play.cmd            Windows 双击启动脚本（自动开房主 + 自动内网穿透）
main.py 等         旧版 Python 终端游戏（保留，可单机运行 python main.py）
```

## 技术要点

- **零依赖**：只用 Node.js 内置模块（`http` / `fs` / `crypto` / `os`）。
- **实时同步**：`GET /api/events` 为 SSE 长连接（EventSource 自动重连），`POST` 提交操作；每个玩家只收到属于自己的视角（对手本回合出招在结算前不可见）。
- **身份恢复**：加入房间后 token 存在浏览器 `localStorage`，刷新 / 锁屏重连后自动回到原座位。

### HTTP 接口一览

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/create` | `{name}` → `{room, token}` |
| POST | `/api/join` | `{name, room}` → `{room, token}` |
| POST | `/api/select` | `{room, token, heroIndex, skillIndex}` |
| POST | `/api/action` | `{room, token, action}`，action ∈ attack/skill/pray/heal/block |
| POST | `/api/buy` | `{room, token, index}` |
| POST | `/api/rematch` | `{room, token}` |
| POST | `/api/leave` | `{room, token}` |
| GET | `/api/state?room=&token=` | 当前状态快照 |
| GET | `/api/info` | 端口、局域网地址、公网穿透地址 |
| GET | `/api/history?limit=50` | 历史战绩摘要列表（最新的在最前） |
| GET | `/api/history/<id>` | 单局完整记录（含逐回合战报，用于复盘） |
| GET | `/api/events?room=&token=` | SSE 状态推送 |

## 运行测试

```powershell
node --test
```

## 旧版（Python 终端版）

`python main.py` 仍可单机运行；其中原联机模式依赖作者已下线的中心服务器（`network.py` 里的 `159.75.186.183`），联机请使用上面的网页版。
