# 英雄对战 HeroBattle

回合制英雄对战小游戏。**网页联机版（新）**：一台电脑当房主，手机 / 电脑 / 平板用浏览器打开同一网址即可对战——**手机不需要装 Python，也不需要线上服务器**。同一 Wi-Fi / 热点下直接局域网直连；跨网络可以用 cpolar 等内网穿透。也可以不联机，直接在大厅点「人机对战」：系统每局从内部对手池随机分配模型，不在界面显示模型身份。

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

1. 房主在电脑浏览器打开地址 → 输入名号 → **创建房间**，记下 4 位房间号；单人可直接点「人机对战」开始，每次开局和重赛都会重新随机分配内部模型。
2. 手机 / 另一台电脑：
   - **同一个 Wi-Fi 或手机热点** → 浏览器打开 `http://<电脑IP>:8000`，输入房间号加入；
   - **4G 或别处网络** → 浏览器打开终端显示的 `https://xxxx.r43.cpolar.top`，输入房间号加入。
3. 双方各自选英雄 + 技能 → 确认出战 → 开始回合制对战。

游戏网页里的大厅和房间页都会显示「同一 Wi-Fi / 热点」和「外网」两个地址，并各带一个复制按钮，直接发给好友即可。

> Windows 首次启动若弹出防火墙提示，请勾选「专用网络 + 公用网络」并允许，否则手机连不上。
> 公共 Wi-Fi / 校园网可能开启 AP 隔离（设备间不能互访），用手机热点最稳。

### 关闭后台进程

训练脚本和游戏服务都是后台跑的，想一次全关掉：

```powershell
# 双击 stop.cmd 即可，或在命令行执行：
powershell -NoProfile -ExecutionPolicy Bypass -File .\stop-background.ps1

# 只看会关掉哪些、不真杀：
powershell -NoProfile -ExecutionPolicy Bypass -File .\stop-background.ps1 -DryRun

# 关别的端口上的服务：
powershell -NoProfile -ExecutionPolicy Bypass -File .\stop-background.ps1 -Ports 8010,8000
```

它会关掉：监听指定端口的游戏服务（含它拉起的 cpolar 隧道）、训练/评估的 python 进程、训练用的 node worker，以及仓库目录下启动的 node 进程。其它项目的进程不受影响。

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
- **统一的人机对战入口**：服务端纯 JS 推理，自动选将、出招、购买装备，无需 Python 进程；每次开局和重赛都从内部模型池均匀随机分配对手。对局进行中页面与接口不暴露具体模型编号，结束后历史记录会写入本局真实模型型号，并在复盘页 AI 信息卡中突出显示（如 `research · update 980`）。每局结束都会把真人的行动、购买和逐回合局面写入训练素材
- 英雄（7 个）与技能（6 个）选择，双方都确认后才开战，选将阶段不暴露对手英雄
- 服务端权威回合判定（双方同时秘密出招，都提交后统一结算并推送战报）
  - 攻击：`[攻击力×80%（向上取整）, 攻击力]` 随机伤害，30% 基础暴击率 ×1.5
  - 技能：伤害技能造成固定伤害并无视格挡；治疗技能「沐浴神光」回复 220 生命，不打断对手蓄势；冷却 = 基础冷却 + 已使用次数，**冷却上限 5 回合（达到上限后不再增加）**；除法师外技能不暴击，法师的技能有 20% 暴击几率（每层「奥术专注」再 +4%，最高 44%），伤害技能暴击 ×1.5 并可触发圣骑士的守护，治疗技能暴击称「效果超群」×1.5 且不触发守护
  - 祈福（金币 +100，再 50% 概率攻 +10 / 50% 概率生命 +150）、恢复（+250 生命）；只有普攻或伤害技能会打断，纯治疗技能不打断；游戏没有生命上限，治疗可直接超过初始生命
  - 格挡：基础抵挡 225；伤害低于格挡值时被攻击方完全格挡，并由格挡者立刻打出一记普攻（格挡反击）；恰好相等时势均力敌，不扣血也不反击；高于格挡值时，被攻击方只承受超出部分
  - 装备商店（9 件装备，**不限购买次数**），不消耗行动；匕首 120 金 +10 攻、布甲 100 金 +120 生命、长剑 300 金 +26 攻、铁甲 440 金 +600 生命；1100 金神装为泰坦之心 +2400 生命、荆棘护盾 +80 攻/+1600 生命；命运圣剑 700 金 +75 攻，巨斧 560 金 +58 攻，板甲 800 金 +1200 生命；30 回合按「当前生命 / 初始生命」比例判定；玉石俱焚 / 平局
- **7 位英雄各带成长型特性**：战士「铁壁」（格挡 245 起，每次完全格挡 +5，上限 300；每层使自己的格挡反击伤害 +5%）、圣骑士「守护」（受暴击后获得「庇佑」，每层使所受暴击倍率 −0.25，最多 4 层即累计 −0.25/−0.50/−0.75/−1.00，最低 1.0；完全格挡成功且敌方攻击触发暴击判定时同样叠加；下一次普攻或格挡反击必暴）、游侠「穿隙」（对手选择格挡时触发，包括完全格挡与势均力敌；伤害 = 溢出部分 + 四舍五入(被格挡部分 × 当前穿透率)，初始 20%，每次触发 +3 个百分点且攻击力 +3，最多 6 层至 38%、累计攻击 +18；未格挡不触发也不叠层）、法师「奥术专注」（每次施法后技能效果 +5%，最多 6 层；增幅技能伤害与技能治疗，不增幅通用恢复；技能另有 20% 暴击几率，每层再 +4%）、狂战士「狂怒」（累计已损失生命 / 初始生命，每 10% 永久叠 1 层，每层暴击率 +2%、倍率 +0.04，最多 20 层，满层 70% / 2.3×）、牧师「圣疗」（每次成功治疗后续 +8%，最多 5 层；恢复与技能治疗都生效）、刺客「致命」（攻击 ×1.1）
- **2D 像素战斗舞台**（Canvas 2D，零依赖）：7 位英雄为 128×96 像素分层立绘（`heroes.png` 精灵图，按飘带/下身/后臂/躯干/头部/前臂分层绘制），读招揭示双方行动 → 按结算顺序演出
  - 普通攻击 / 暴击、格挡光盾（完全格挡 → 格挡反击 / 被击穿 / 游侠穿隙）、祈福 / 恢复与打断
  - 6 个技能专属特效：火球术（火球拖尾）、雷霆击（天降闪电）、毁灭斩（蓄力巨刃 + 裂纹震屏）、冰爆（冰晶冰封）、旋风斩（三段旋风）、沐浴神光（金色光柱）
  - 飘字伤害、受击震屏、血条随演出实时增减、终局「胜 / 败 / 平 / 焚」印章
  - WebAudio 合成音效（无素材文件，可一键静音）；舞台右侧可跳过演出
- 结算面板：胜利 / 惜败 / 平局 / 玉石俱焚；联机双方同意后「再来一局」，人机模式直接重开
- **历史战绩与复盘**：每局结束自动存档到 `data/history.json`，大厅可查看战绩列表、排行榜（按获胜回合数排序），点开任意一局可逐回合复盘，并可一键复制战报文本；复盘面板随视口扩展高度，战报区占用剩余空间，AI 一方信息卡显示本局模型型号
- **战报身份与购买记录**：战报中的双方统一写作“玩家名（英雄）”，同名英雄也能直接区分；穿隙每次触发都会写明本次穿透率、叠层后的穿透率和攻击力变化；己方与 AI 的每笔购买都会立即进入战报并随历史存档，旧复盘可从真人素材按回合回填
- 手机优先的响应式界面，无需安装任何 App，也无第三方依赖

## 目录结构

```
server.mjs          Node 房主服务：静态页面 + 房间/对局 HTTP 接口 + SSE 实时推送
game.mjs            规则引擎（英雄/技能/装备数据与回合结算、胜负判定）
store.mjs           对局存档、真人陪练与模型互搏训练记录（history.json、human/selfplay JSONL）
ai.mjs              PPO 权重加载与纯 JS 推理（统一入口随机对手池、人机出招与购买）
selfplay.mjs        后台模型互搏：随机配对各内部模型并采集完整训练轨迹
public/
  index.html        单页界面（大厅/房间/选将/战斗/商店/结算）
  style.css         像素风界面样式（移动端适配）
  heroes.js         像素立绘分层绘制（8 帧图层分层 + 待机/攻击/格挡姿态）
  heroes.png        7 位英雄的 128×96×8 层像素精灵图
  stage.js          2D 像素战斗舞台（Canvas 2D 角色、技能特效、飘字、印章、合成音效）
  bluff.png / valley.png / title.png / icons.png / crest.png   像素风背景与界面贴图
  app.js            客户端逻辑（原生 JS，无依赖）
sim/
  hb-env.mjs        无界面训练环境（复用 game.mjs，双座位同时选动作同时结算，含 JSON 行 worker 模式）
  bridge.py         Python 调用 Node worker 的 JSON 行客户端
  ppo_model.py      Actor-Critic 网络与 checkpoint 读写
  multibuy.py       多购买序列采样与槽位掩码（最多 4 件/回合，训练与评估共用）
  train_ppo.py      PPO 自博弈 / 历史锚点联赛续训
  eval.py           固定种子批量评估与 Wilson 95% 置信区间
  generation_eval.py 对 n-100 / n-200 / n-300 三代固定基线评估
  stop_eval.py      检查点完整矩阵、显著三循环检测、峰谷回退与质量门
  export_weights.py checkpoint → 纯 JSON 推理权重
  weights/          旧六模型权重文件与 pool/ 随机池（manifest.json：1 个 MoE 全英雄模型 + 3 个通用模型）
  select_pool.py    按“对规则+对随机”综合分选前 3 个通用模型并导出到 weights/pool/
  select_specialists.py 评估各英雄专精检查点，选出最优并写入 manifest.specialists
  scripted_counter.py 反打规则教师（前段格挡/技能、后段祈福买装）
  scripted_berserker.py 狂战士规则模型（与运行时 berserker-rule 同口径）
  scripted_paladin.py 圣骑士规则模型（专克狂战士规则的离线反制规则）
  eval_rules.py     纯规则模型对战评估（交替座位、Wilson 区间）
  human_data.py     真人素材加载、规则特征校正与带权训练张量
  selfplay_data.py  模型互搏 gzip 轨迹读取、标签/概率/终局胜负张量与统计
tests/              node:test 自动化测试（规则 + 联机 + 人机 + 训练环境 + JS 推理）
play.cmd            Windows 双击启动脚本（自动开房主 + 自动内网穿透）
stop.cmd            Windows 双击关闭脚本（关服务 + 训练 + 穿透，见上文）
stop-background.ps1 关闭后台进程的脚本本体（支持 -DryRun / -Ports）
RETRO_RL_PRACTICE.md 强化学习实践复盘（失败归因、停训指标、奖励设计、MoE / 专精 / 规则 / 256×256 探索）
main.py 等         旧版 Python 终端游戏（保留，可单机运行 python main.py）
```

## 技术要点

- **零依赖**：只用 Node.js 内置模块（`http` / `fs` / `crypto` / `os`）。
- **实时同步**：`GET /api/events` 为 SSE 长连接（EventSource 自动重连），`POST` 提交操作；每个玩家只收到属于自己的视角（对手本回合出招在结算前不可见）。
- **结构化战报**：规则引擎每回合除文本 `lines` 外还产出 `events`（攻击/暴击/完全格挡/格挡反击/击穿/穿隙、技能、祈福、恢复、打断）与双方 `actions`，随状态一起推送；前端 `stage.js` 据此逐条演出，文本战报与旧接口保持不变。
- **无界面训练环境** `sim/hb-env.mjs`：直接 import `game.mjs`，`env.reset({ heroes, skills, seed })` 后每回合 `env.step([seat0动作, seat1动作])` 同时结算；动作可带 `{ action, buy/buys }` 在回合前买装备（不限购）。观测为每座位 96 维特征（原 41 维 + 双方行动/购买/技能历史 54 维 + 购买序列槽位 1 维）+ 5 动作掩码 + 当前 9 件装备的购买掩码；`node sim/hb-env.mjs --worker` 后可用 JSON 行与 Python 训练进程通信（支持 `meta`/`reset`/`step`/`vec_reset`/`vec_step`）。
- **人机推理与真人素材**：训练端导出的模型放在 `sim/weights/pool/` 并由 `manifest.json` 登记：通用模型由 `sim/select_pool.py` 按综合分筛选前 3；**MoE 全英雄模型**（`architecture.arch="moe"`，共享 256×256 主干 + 每英雄一个专家头，按观测里 `self_trait_<id>` one-hot 硬路由，一个文件覆盖全部 7 个英雄）由 `sim/merge_moe_experts.py` 合并逐英雄专精训练结果得到；英雄专精模型（模型带 `specialist_hero` 字段，固定绑定英雄、技能随机）由 `sim/select_specialists.py` 为每个英雄选出最优检查点；旧 `sim/weights/{easy,normal,hard,research,counter,tactician}.json` 保留为兼容/历史权重。另有一个不依赖权重文件的 `berserker-rule` 内置规则模型；`ai.mjs` 用零依赖 JS 做前向或规则推理与掩码采样。统一入口在 manifest 的 MoE 全英雄权重模型、三个通用权重模型与 `berserker-rule` 共五个内部策略中均匀抽取，抽到专精模型时 AI 固定使用其绑定英雄，对局进行中不会把模型身份下发到页面或接口。策略输出 5 个行动，并按购买序列最多生成 4 个购买 token（0=停止，1..9=装备；每槽位按剩余金币收紧掩码），把完整购买列表记入 `buyIndices` / `items`；规则模型首回合可连续购买巨斧与铁甲。每次统一人机对局结束都会向 `data/human-decisions.jsonl` 追加一行 `herobattle-human-v1` 记录，包含 96 维观测、合法掩码、人类购买与行动、AI 选择与概率、规则版本、回合局面和终局结果；完成后的历史记录另外保存紧凑的 `aiModel`（id、显示名、update、温度），旧记录会从同局真人素材自动回填。`sim/human_data.py` 会校正旧规则特征并把这些样本以低权重辅助损失加入行为克隆。新增装备前导出的旧权重会在加载时按装备名补齐购买头，新装备默认保持不购买，直到重新训练或导出新权重。浏览器和游戏运行时不依赖 Python。
- **后台模型互搏素材**：主服务默认每 30 秒从 manifest 的 MoE 全英雄权重模型、三个通用权重模型与 `berserker-rule` 共五个内部策略中无放回随机抽两个不同模型；MoE 与通用权重随机英雄与技能（MoE 按英雄自动路由到对应专家），规则模型固定狂战士与治疗技能，并复用当前规则完整打一局；只有一个可用模型时才退化为自对弈。每局向 `data/selfplay-decisions.jsonl.gz` 追加一个独立 gzip 成员（压缩后约为明文的五分之一），包含双方模型 id/update/权重指纹、逐回合 96 维观测、动作/购买掩码、实际动作与购买、模型概率、行为混合概率、logits、价值、事件和终局收益；不会进入玩家历史战绩。`sim/selfplay_data.py` 可直接读取该文件并汇总模型覆盖与标签张量。后台任务用 `--no-selfplay` 或 `HEROBATTLE_SELFPLAY=0` 关闭，用 `--selfplay-interval 60000` 或 `HEROBATTLE_SELFPLAY_INTERVAL_MS` 调整间隔（最小 1000 ms），`GET /api/selfplay` 可查看是否运行、完成局数和最近一局模型。
- **身份恢复**：加入房间后 token 存在浏览器 `localStorage`，刷新 / 锁屏重连后自动回到原座位。

### HTTP 接口一览

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/create` | `{name}` 创建联机房间；`{name, mode:"ai"}` 创建统一人机房间并随机分配内部对手（旧 `difficulty` 参数会被忽略） |
| POST | `/api/join` | `{name, room}` → `{room, token}` |
| POST | `/api/select` | `{room, token, heroIndex, skillIndex}` |
| POST | `/api/action` | `{room, token, action}`，action ∈ attack/skill/pray/heal/block |
| POST | `/api/buy` | `{room, token, index}` |
| POST | `/api/rematch` | `{room, token}` |
| POST | `/api/leave` | `{room, token}` |
| GET | `/api/state?room=&token=` | 当前状态快照 |
| GET | `/api/info` | 端口、局域网地址、公网穿透地址 |
| GET | `/api/selfplay` | 后台模型互搏状态、完成局数与最近一局摘要 |
| GET | `/api/history?limit=50` | 历史战绩摘要列表（最新的在最前） |
| GET | `/api/history/<id>` | 单局完整记录（含逐回合战报，用于复盘） |
| GET | `/api/events?room=&token=` | SSE 状态推送 |

## 运行测试

```powershell
node --test
```

## AI 训练与导出（离线）

运行游戏不需要 Python；只有重新训练 AI 时才用到。训练环境为 `D:\mycuda\envs\mycuda\python.exe`（不改该环境依赖）。小网络下瓶颈是 Node 环境通信，CPU 实测明显快于 GPU，因此脚本默认 `--device cpu`，需要时可显式传 `--device cuda`。

当前运行时只有一个统一的「人机对战」入口。线上随机池由 `sim/weights/pool/manifest.json` 定义：**4 个通用权重模型**（`v11-moe-u3660`（MoE 全英雄，7 个专家头由 7 个专精 + 4 通用模型池逐英雄冻结主干训练后合并）、`v27-tactician-u870`（大参数 256×256，对手池含 v11 MoE 与 7 专精）、`v24-tactician-u930`、`r30-research-u060`）+ **7 个英雄专精**（`specialist-paladin-r30-u260`、`specialist-ranger-r30-u240`、`specialist-mage-r30-u280`、`specialist-berserker-r30-u300`、`specialist-priest-r30-u220`、`specialist-assassin-r30-u280`、`specialist-warrior-r30-u220`），加内置 `berserker-rule`，共 12 个隐藏内部对手，不代表玩家可选档位。以上权重均为 **30 回合规则**（AI 第 29–30 回合禁祈福）下重训并重新入池：通用模型由 `sim/runs/apply_rule30_pool.py`、专精由 `sim/select_specialists.py --apply`、MoE v11 由 `sim/runs/apply_moe_v11_to_pool.py` 登记。旧 `sim/weights/easy.json`、`normal.json`、`hard.json`、`research.json`、`counter.json`、`tactician.json` 仅为兼容旧实验流程保留。以下命令和质量门记录包含历史训练过程，其中旧称“困难档”指的是当时是否更新内部 `hard.json`，与当前页面入口无关。

```powershell
# 1. 自博弈基础训练（约 2 分钟，CPU）
& 'D:\mycuda\envs\mycuda\python.exe' sim/train_ppo.py --updates 400 --envs 64 --horizon 2048 --out sim/runs/ppo-selfplay

# 2. 带历史锚点的联赛精修（防止只保留近期快照导致循环克制）
& 'D:\mycuda\envs\mycuda\python.exe' sim/train_ppo.py --resume sim/runs/ppo-selfplay/ckpt_0400.pt `
  --anchors sim/runs/ppo-selfplay/ckpt_0150.pt sim/runs/ppo-selfplay/ckpt_0200.pt sim/runs/ppo-selfplay/ckpt_0300.pt sim/runs/ppo-selfplay/ckpt_0350.pt `
  --anchor-prob 0.65 --updates 160 --entropy 0.04 --lr 0.0001 --out sim/runs/ppo-league

# 3. 全 42 组合自适应续训（7 英雄 × 6 技能，不再限制每英雄两个技能）
& 'D:\mycuda\envs\mycuda\python.exe' sim/train_ppo.py --resume sim/runs/ppo-combo-v3/ckpt_1100.pt `
  --anchors sim/runs/ppo-combo-v3/ckpt_1000.pt sim/runs/ppo-combo-v3/ckpt_1100.pt `
  --anchor-prob 0.4 --updates 100 --entropy 0.025 --lr 0.00005 `
  --combos sim/combos.json --combo-explore 0.1 `
  --adaptive-combos --combo-update-every 10 --combo-floor 0.35 `
  --out sim/runs/ppo-adaptive-v7

# 4. 固定种子评估（2000 局 + Wilson 95% 置信区间；加 --combos 则按组合池选将）
& 'D:\mycuda\envs\mycuda\python.exe' sim/eval.py --model sim/runs/ppo-combo-v3/ckpt_1100.pt --opponent random --games 2000 --combos sim/combos.json

# 5. 代际基线评估：候选模型同时对战 n-100、n-200、n-300
& 'D:\mycuda\envs\mycuda\python.exe' sim/generation_eval.py `
  --model sim/runs/ppo-adaptive-v10/ckpt_1500.pt --games 1600

# 6. 密集检查点矩阵：显著三循环、峰谷回退、maximin 与行动分布
& 'D:\mycuda\envs\mycuda\python.exe' sim/stop_eval.py matrix `
  --checkpoints sim/runs/ppo-adaptive-v9/ckpt_1400.pt `
                sim/runs/ppo-adaptive-v10/ckpt_1500.pt `
                sim/runs/ppo-adaptive-v11/ckpt_1600.pt `
                sim/runs/ppo-adaptive-v12/ckpt_1700.pt `
  --games 1600 --jobs 4 --out-dir sim/runs/stop-eval/matrix-demo

# 7. 候选质量门：对随机、历史基线、参考峰值与 42 组合自对弈
& 'D:\mycuda\envs\mycuda\python.exe' sim/stop_eval.py gate `
  --candidate sim/runs/ppo-adaptive-v11/ckpt_1600.pt `
  --baselines sim/runs/ppo-adaptive-v11/ckpt_1500.pt sim/runs/ppo-adaptive-v8/ckpt_1300.pt sim/runs/ppo-combo-v3/ckpt_1100.pt `
  --reference sim/runs/ppo-adaptive-v9/ckpt_1400.pt `
  --games 1600 --random-games 2000 --self-games 2000 --jobs 5

# 8. 导出新的内部对手权重（不会在页面暴露身份）
& 'D:\mycuda\envs\mycuda\python.exe' sim/export_weights.py `
  --checkpoint sim/runs/ppo-equipment-v27-counter-refine/ckpt_1120.pt --out sim/weights/counter.json `
  --id counter --label counter --temperature 1.0
```

`sim/runs/` 是本地训练产物，已加入 `.gitignore`；运行时只读取 `sim/weights/*.json`。

`sim/combos.json` 覆盖 7 个英雄 × 6 个技能共 42 种组合，每个英雄等概率出场，不再限制适配技能数量。传入 `--adaptive-combos` 时，训练器按各组合的平滑胜率调整该英雄内部的技能权重，并用 `--combo-floor` 保证所有技能仍有探索概率；每次重算的权重快照写入运行目录的 `combo_weights.json`。修改 JSON 可调整初始权重或采样探索率。

固定代际基线保存在 `sim/baselines/ckpt_*.pt`（来源见 `sim/baselines/index.json`）。`sim/generation_eval.py` 会读取候选 checkpoint 的更新编号，用同一随机种子分别对战 n-100、n-200、n-300，并汇总胜负、平局、得分与 Wilson 区间。单看一条基线会受自博弈非传递性影响，应至少同时观察三代基线，并配合全 42 组合循环赛与随机基准。

以下是历史训练阶段使用的停训与质量门记录（工具仍为 `sim/stop_eval.py`）：每 25 次更新保存并跑一次质量门，每 100 次或出现新高时对最近 6–8 个检查点跑完整两两矩阵。得分率按“胜 1、平 0.5、负 0”计算；“显著胜”要求得分率 95% CI 排除 50% 且胜负精确符号检验 p<0.05，只有 A>B、B>C、C>A 同时显著才记为三循环。连续 2 个门显著输给当前峰值且质量门失败即回退停训；连续 4 个门没有新显著峰值且 maximin 不提升即按平台期停训，三循环本身不自动停。历史候选更新内部 `hard.json` 的门槛为：对随机 ≥92%、42 组合自对弈英雄得分极差 ≤20pp、平局率 ≤15%、主导行动占比 ≤80%，且对替换前 hard 不显著落后；这些门槛不是当前统一入口的玩家档位规则。n-100/n-200/n-300 始终保留为诊断基线。

历史稳健续训曾把内部 `hard.json` 从 1100 更新为 `ppo-robust-v16/ckpt_1125.pt`：从 1100 出发、均匀 42 组合、关闭自适应组合权重、随机对手比例 50%、`lr=2e-5`，训练 25 次更新。固定种子 20261246 的正式质量门为：对 1100 得分 54.3%（p=0.00043）、对随机 96.1%、英雄极差 13.5pp、平局率 11.4%、主导行动攻击 53.3%；独立种子 20261288 复核为：对 1100 54.5%（p=0.00025）、对随机 96.4%、英雄极差 16.3pp、平局率 10.2%、主导行动攻击 52.8%，两个种子均通过全部门禁。旧权重备份在 `sim/weights/archive/hard-1100.json`，对应 checkpoint 固化在 `sim/baselines/ckpt_1125.pt`。1600 仍是头对头峰值，但英雄极差过大、未通过质量门；1125 的目标是更均衡且强于 1100，不宣称是头对头最强。

## 旧版（Python 终端版）

`python main.py` 仍可单机运行；其中原联机模式依赖作者已下线的中心服务器（`network.py` 里的 `159.75.186.183`），联机请使用上面的网页版。
