# 英雄对决 HeroBattle

> 零依赖、可局域网联机的回合制 1v1 英雄对决游戏：**7 位英雄 × 6 个技能 × 9 件装备**，浏览器即开即玩；内置由 PPO 训练出的 **12 个内部策略随机池**与后台模型互搏素材采集。

网页联机版中，一台电脑当房主，手机 / 电脑 / 平板用浏览器打开同一网址即可对战——**不需要装客户端，也不需要线上服务器**。同一 Wi-Fi / 热点下局域网直连，跨网络可用 cpolar 内网穿透。也可以不联机：在大厅点「人机对战」，系统每局从内部对手池随机分配 AI，对局进行中隐藏模型身份，结束后历史与复盘显示真实模型型号。

## 目录

- [画面预览](#画面预览)
- [快速开始](#快速开始)
- [玩法速览](#玩法速览)
- [功能特性](#功能特性)
- [目录结构](#目录结构)
- [技术要点](#技术要点)
- [运行测试](#运行测试)
- [AI 训练与导出（离线）](#ai-训练与导出离线)
- [延伸阅读](#延伸阅读)

## 画面预览

### 项目宣传片

[![英雄对决宣传片预览，点击打开完整视频](docs/promo/hero-duel-preview.gif)](docs/promo/hero-duel-trailer.mp4)

点击预览可打开 38 秒高清宣传片，介绍英雄特性、克制博弈、战局变数、对局复盘和手机游玩。

### 大厅

![大厅：创建房间、加入好友房间、人机对战与历史战绩入口](docs/screenshots/lobby.png)

### 选择出战阵容

![选择出战阵容：7 位英雄与 6 个技能自由搭配](docs/screenshots/select.png)

### 像素战斗舞台

![像素战斗舞台：法师 vs 狂战士，实时血条与行动面板](docs/screenshots/battle.png)

### 对局复盘

![对局复盘：逐回合战报与 AI 模型型号](docs/screenshots/replay.png)

## 快速开始

房主电脑需要 **Node.js 18+**（本机已装 v23）。在项目目录执行：

```powershell
cd D:\HeroBattle
node server.mjs
```

也可以双击 `play.cmd`（自动启动服务并开启内网穿透）。启动后终端会打印访问地址：

```text
本机打开：      http://localhost:8000
同一 Wi-Fi/热点：http://192.168.43.101:8000

🛜 正在启动 cpolar 内网穿透…
🌐 公网地址：  https://xxxx.r43.cpolar.top
```

> 上面最后两行只在房主已安装 cpolar 时出现；没安装会提示安装方式并只用局域网地址，详见下方「内网穿透（cpolar，可选，仅房主需要）」。

1. 房主在电脑浏览器打开地址 → 输入名号 → **创建房间**（记下 4 位房间号）；单人可直接点「人机对战」开始，每次开局和重赛都会重新随机分配内部对手。
2. 手机 / 另一台电脑：
   - **同一个 Wi-Fi 或手机热点** → 浏览器打开 `http://<电脑IP>:8000`，输入房间号加入；
   - **4G 或别处网络** → 浏览器打开终端显示的 `https://xxxx.r43.cpolar.top`，输入房间号加入。
3. 双方各自选英雄 + 技能 → 确认出战 → 开始回合制对战。

大厅和房间页会显示「同一 Wi-Fi / 热点」和「外网」两个地址，并各带复制按钮，直接发给好友即可。

> Windows 首次启动若弹出防火墙提示，请勾选「专用网络 + 公用网络」并允许，否则手机连不上。
> 公共 Wi-Fi / 校园网可能开启 AP 隔离（设备间不能互访），用手机热点最稳。
>
> **联机方式怎么选？** 同一 Wi-Fi / 热点的局域网对战**不需要安装任何额外软件**；只有跨网络（4G / 异地）才需要**房主电脑**安装 cpolar 做内网穿透（加入房间的玩家不需要装）。cpolar 是可选项：没装时服务仍会正常启动，只是跳过穿透并提示安装方式。

### 命令行参数

| 参数 | 说明 |
|---|---|
| `--port 9000` | 换一个监听端口（默认 8000） |
| `--no-tunnel` | 不启动 cpolar 穿透，只用局域网 |
| `--cpolar "C:\path\to\cpolar.exe"` | 手动指定 cpolar 可执行文件；默认自动查找 `tools\cpolar\cpolar.exe` 与 PATH |
| `--no-selfplay` | 关闭后台模型互搏（也可用 `HEROBATTLE_SELFPLAY=0`） |
| `--selfplay-interval 60000` | 后台互搏间隔毫秒数（最小 1000） |

也可用环境变量 `PORT`、`CPOLAR_PATH`、`HEROBATTLE_SELFPLAY_INTERVAL_MS`（`CPOLAR_PATH` 优先级最高）。

### 内网穿透（cpolar，可选，仅房主需要）

**谁需要安装？** 只有房主电脑需要安装 cpolar；加入房间的玩家只要用浏览器打开链接，不需要装任何东西。同一 Wi-Fi / 手机热点下直接用局域网地址即可，**不需要 cpolar**；只有跨网络（4G / 异地）才需要公网穿透。

**方式 A：一键脚本（Windows 64 位，免管理员）**

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install-cpolar.ps1
```

也可以双击 `install-cpolar.cmd`。脚本会从 cpolar 官网下载官方 zip 并解压到 `tools\cpolar\cpolar.exe`，不修改系统 PATH / 注册表。首次使用需要 cpolar 账号：到 <https://dashboard.cpolar.com> 免费注册并复制 authtoken，然后执行一次：

```powershell
& '.\tools\cpolar\cpolar.exe' authtoken <你的token>
```

（token 只保存在 cpolar 自己的配置里，不会写入本仓库。也可从 <https://www.cpolar.com/download> 手动下载官方安装包，安装后只要 `cpolar` 在 PATH 中即可被自动发现。）

**方式 B：手动指定路径**

```powershell
node server.mjs --cpolar "C:\path\to\cpolar.exe"
# 或设置环境变量
$env:CPOLAR_PATH = "C:\path\to\cpolar.exe"
```

自动查找顺序：`--cpolar` / `CPOLAR_PATH` → 项目内 `tools\cpolar\cpolar.exe` → PATH → 旧默认路径 `D:\tools\cpolar\cpolar.exe`。

**自动穿透行为**

- 找到 cpolar 后自动拉起 `cpolar http <端口>`，并从输出里解析公网地址（优先 https）。
- cpolar 原始输出包含 authtoken 等敏感信息，程序**只在内存里解析地址，不会打印原始日志**。
- 没找到 cpolar 时：终端打印安装提示，服务继续以**局域网模式**运行；穿透失败同样不影响局域网对战。
- 按 Ctrl+C 结束时一并关闭 cpolar 子进程（Windows 下用 taskkill 结束进程树）；`stop-background.ps1` 也会清理隧道。
- cpolar 免费版每次启动的公网域名都会变，属于正常现象；需要固定域名请使用 cpolar 付费版或自建域名。

### 关闭后台进程

训练脚本和游戏服务都可能在后台运行，想一次全关掉：

```powershell
# 双击 stop.cmd 即可，或在命令行执行：
powershell -NoProfile -ExecutionPolicy Bypass -File .\stop-background.ps1

# 只看会关掉哪些、不真杀：
powershell -NoProfile -ExecutionPolicy Bypass -File .\stop-background.ps1 -DryRun

# 关别的端口上的服务：
powershell -NoProfile -ExecutionPolicy Bypass -File .\stop-background.ps1 -Ports 8010,8000
```

它会关掉：监听指定端口的游戏服务（含它拉起的 cpolar 隧道）、训练 / 评估的 Python 进程、训练用的 Node worker，以及仓库目录下启动的 Node 进程。其它项目的进程不受影响。

## 玩法速览

- **30 回合**，打满按「当前生命 / 初始生命」比例判定；血量归零即败；双方同时归零为「玉石俱焚」。
- **克制循环**：普攻 → 祈福 / 恢复 → 格挡 → 普攻；伤害技能无视格挡，也能打断祈福与恢复。7 英雄、6 技能、9 装备组成非传递克制，没有单一策略能对所有对手保持碾压。
- **双方同时秘密出招**，都提交后由服务端统一结算。

### 五种行动

| 行动 | 效果 |
|---|---|
| 攻击 | `[攻击力×80%（向上取整）, 攻击力]` 随机伤害；30% 基础暴击率，暴击 ×1.5；命中会打断祈福 / 恢复 |
| 技能 | 伤害技能造成固定伤害并无视格挡；治疗技能「沐浴神光」回复 220 生命且不打断对手蓄势；冷却 = 基础冷却 + 已用次数，**上限 5 回合**；除法师外技能不暴击，法师技能基础 20% 暴击（每层「奥术专注」再 +4%，最高 44%），伤害暴击 ×1.5（受圣骑士守护影响），治疗暴击称「效果超群」×1.5；圣骑士「庇佑」使下一次行动（含技能）必定「效果超群」 |
| 祈福 | 金币 +100，再 50% 概率攻击 +10 / 50% 概率生命 +150；被普攻或伤害技能命中会打断；「效果超群」时全部收益 ×1.5（金币 +150、攻击 +15 或生命 +225） |
| 恢复 | 回复 250 生命；被普攻或伤害技能命中会打断；「效果超群」时回复 375；没有生命上限，可超过初始生命 |
| 格挡 | 基础格挡 225：伤害低于格挡值 → 完全格挡并立刻普攻反击；恰好相等 → 势均力敌不扣血不反击；高于格挡值 → 只承受超出部分 |

### 七位英雄

| 英雄 | 生命 | 攻击 | 特性 |
|---|---:|---:|---|
| 战士 | 1300 | 80 | **铁壁**：格挡 245 起，每次完全格挡 +10 格挡值（最多 3 层，最高 275）；每层使自己的格挡反击伤害 +15% |
| 圣骑士 | 1200 | 85 | **守护**：受到命中暴击后获得「庇佑」并叠 1 层守护（每层所受暴击倍率 −0.25，最多 4 层，最低 1.0）；完全格挡成功且敌方攻击触发暴击判定时同样叠加；庇佑使下一次行动（普攻/反击、技能、恢复、祈福）必定「效果超群」：收益 ×1.5，攻击可与暴击叠加（×1.5 ×1.5） |
| 游侠 | 1000 | 100 | **穿隙**：对手选择格挡（含完全格挡与势均力敌）时触发，伤害 = 溢出部分 + 四舍五入(被格挡部分 × 当前穿透率)；初始 20%，每次触发 +3 个百分点且攻击力 +3，最多 6 层（最高 38%、累计攻击 +18） |
| 法师 | 900 | 120 | **奥术专注**：每次施法后技能效果 +5%，最多 6 层（增幅技能伤害与技能治疗，不增幅通用恢复）；技能另有 20% 暴击几率，每层再 +4% |
| 狂战士 | 1100 | 90 | **狂怒**：按累计已损失生命 / 初始生命，每 10% 永久叠 1 层，每层暴击率 +2%、暴击倍率 +0.04，最多 20 层（满层 70% / 2.3×） |
| 牧师 | 1050 | 95 | **圣疗**：每次成功治疗（恢复与技能治疗）使后续治疗 +8%，最多 5 层 |
| 刺客 | 950 | 120 | **致命**：攻击 ×1.1 |

### 装备商店（9 件，不限购买次数）

购买装备不消耗行动；AI 层每回合最多连续决定 4 件（每件按剩余金币判定买得起）。初始 1000 金。

| 装备 | 价格 | 效果 |
|---|---:|---|
| 匕首 | 120 | +10 攻 |
| 布甲 | 100 | +120 生命 |
| 长剑 | 300 | +26 攻 |
| 铁甲 | 440 | +600 生命 |
| 命运圣剑 | 700 | +75 攻 |
| 巨斧 | 560 | +58 攻 |
| 泰坦之心 | 1100 | +2400 生命 |
| 荆棘护盾 | 1100 | +80 攻 / +1600 生命 |
| 板甲 | 800 | +1200 生命 |

完整规则以 `game.mjs` 与页面右上角「玩法规则」为准。

## 功能特性

- **联机 / 人机 / 决斗**：建房、4 位房间号加入、离开、断线自动重连（刷新页面恢复现场）；人机决斗公开对手英雄与技能但隐藏当前数值；「再来一局」重赛重新随机内部对手。
- **统一人机入口**：服务端纯 JS 推理，无需 Python 进程；每局从 `sim/weights/pool/manifest.json` 登记的当前随机池（4 个通用模型 + 7 个英雄专精 + 内置 `berserker-rule`，当前共 12 个内部策略）中均匀抽取。对局进行中页面与接口不暴露模型编号，结束后历史记录保存本局真实模型信息，复盘页与战报直接显示模型型号（如 `specialist-berserker-v8-u1840`）。
- **2D 像素战斗舞台**（Canvas 2D，零依赖）：7 位英雄为 128×96 像素分层立绘，读招揭示双方行动 → 按结算顺序演出；含普通攻击 / 暴击、格挡光盾与反击、击穿、游侠穿隙、6 个技能专属特效（火球术、雷霆击、毁灭斩、冰爆、旋风斩、沐浴神光）、飘字伤害、受击震屏、实时血条、终局「胜 / 败 / 平 / 焚」印章、WebAudio 合成音效（可静音，可跳过演出）。
- **结算、战绩与复盘**：每局自动存档到 `data/history.json`；战绩列表 / 排行榜（按获胜回合数） / 逐回合复盘 / 一键复制战报文本。复盘面板随视口扩展高度，AI 信息卡与标题显示本局模型型号。
- **战报身份与购买记录**：战报双方统一写作「玩家名（英雄）」，同名英雄也能区分（例如「甲（狂战士） 击败了 乙（狂战士）」）；穿隙触发写明当前穿透率、叠层与攻击力变化；己方与 AI 的每笔购买都会进入战报并随历史存档，旧复盘可从真人素材按回合回填。
- **训练素材自动积累**：每局人机对战写入 `data/human-decisions.jsonl`（96 维观测、掩码、行动/购买、AI 概率、规则版本、逐回合局面、终局）；后台每 30 秒随机抽取两个内部策略互搏，写入 `data/selfplay-decisions.jsonl.gz`（不进入玩家历史战绩）。
- **手机优先的响应式界面**，无需安装 App，也无第三方依赖。

## 目录结构

```text
server.mjs          Node 房主服务：静态页面 + 房间/对局 HTTP 接口 + SSE 实时推送
game.mjs            规则引擎（英雄/技能/装备数据、回合结算、胜负判定）
store.mjs           对局存档、真人陪练与模型互搏训练记录（history.json、human/selfplay JSONL）
ai.mjs              PPO 权重加载与纯 JS 推理（统一入口随机对手池、人机出招与购买）
selfplay.mjs        后台模型互搏：随机配对各内部模型并采集完整训练轨迹
public/
  index.html        单页界面（大厅/房间/选将/战斗/商店/结算）
  style.css         像素风界面样式（移动端适配）
  heroes.js         像素立绘分层绘制（8 帧图层分层 + 待机/攻击/格挡姿态）
  heroes.png        7 位英雄的 128×96×8 层像素精灵图
  stage.js          2D 像素战斗舞台（Canvas 2D 角色、技能特效、飘字、印章、合成音效）
  title-duel.png / title.png / bluff.png / valley.png / icons.png / crest.png   像素风标题、背景与界面贴图
  app.js            客户端逻辑（原生 JS，无依赖）
docs/screenshots/   README 使用的游戏截图（大厅 / 选将 / 战斗 / 复盘）
docs/QUICK_TRAIN.md 一键训练脚本使用说明（交互步骤、报告解读、动作强化与预期训练、改名纳池、陪练挑选提示、FAQ）
sim/
  hb-env.mjs        无界面训练环境（复用 game.mjs，双座位同时选动作同时结算，JSON 行 worker 模式）
  bridge.py         Python 调用 Node worker 的 JSON 行客户端
  ppo_model.py      Actor-Critic / MoE 网络与 checkpoint 读写
  multibuy.py       多购买序列采样与槽位掩码（最多 4 件/回合，训练与评估共用）
  train_ppo.py      PPO 自博弈 / 历史锚点联赛续训
  quick_train.py    一键训练：选主角模型 + 冻结池内陪练 → 动作强化（可选）→ 训练 → 报告（含狂战士规则基线）→ 是否纳池+改名（专精同英雄迭代；通用 4 槽位，满槽打资格赛、守擂模型可自选）→ 循环菜单
  action_shaping.py 动作奖励强化（按 events 判定动作成功并加训练奖励）+ 动作预期训练（概率目标解析，不改规则）
  eval.py           固定种子批量评估与 Wilson 95% 置信区间
  generation_eval.py 对 n-100 / n-200 / n-300 三代固定基线评估
  stop_eval.py      检查点完整矩阵、显著三循环检测、峰谷回退与质量门
  export_weights.py checkpoint → 纯 JSON 推理权重
  weights/          旧六模型兼容权重与 pool/ 随机池（manifest.json：登记通用模型、英雄专精与内置规则）
  select_pool.py    按“对规则 + 对随机”综合分筛选通用模型并导出到 weights/pool/
  select_specialists.py 评估各英雄专精检查点，选出最优并写入 manifest.specialists
  scripted_counter.py 反打规则教师（前段格挡/技能、后段祈福买装）
  scripted_berserker.py 狂战士规则模型（与运行时 berserker-rule 同口径）
  scripted_paladin.py 圣骑士规则模型（离线反制规则）
  eval_rules.py     纯规则模型对战评估（交替座位、Wilson 区间）
  human_data.py     真人素材加载、规则特征校正与带权训练张量
  selfplay_data.py  模型互搏 gzip 轨迹读取、标签/概率/终局胜负张量与统计
tests/              node:test / pytest 自动化测试（规则 + 联机 + 人机 + 训练环境 + JS 推理）
play.cmd            Windows 双击启动脚本（自动开房主 + 自动内网穿透）
quick-train.cmd     Windows 双击一键训练入口（调用 sim/quick_train.py）
install-cpolar.ps1 / .cmd  可选：一键下载 cpolar 到 tools\cpolar\（仅跨网络联机时房主需要）
stop.cmd            Windows 双击关闭脚本（关服务 + 训练 + 穿透）
stop-background.ps1 关闭后台进程的脚本本体（支持 -DryRun / -Ports）
HANDOFF.md          规则、接口与开发细节交接
HANDOFF_AI_TRAINING_LATEST.md  最新 AI 训练交接（96 维观测 / 多购买序列 / 换池记录）
RETRO_RL_PRACTICE.md 强化学习实践复盘（失败归因、停训指标、奖励设计、MoE / 专精 / 规则 / 256×256 探索）
main.py 等          旧版 Python 终端游戏（保留，可单机运行 python main.py）
```

## 技术要点

- **零依赖**：只用 Node.js 内置模块（`http` / `fs` / `crypto` / `os`），浏览器端原生 JS，无构建步骤。
- **实时同步**：`GET /api/events` 为 SSE 长连接（EventSource 自动重连），`POST` 提交操作；每个玩家只收到属于自己的视角（对手本回合出招在结算前不可见）。
- **结构化战报**：规则引擎每回合除文本 `lines` 外还产出 `events`（攻击 / 暴击 / 完全格挡 / 格挡反击 / 击穿 / 穿隙、技能、祈福、恢复、打断）与双方 `actions`，随状态一起推送；前端 `stage.js` 据此逐条演出，文本战报与旧接口保持兼容。
- **无界面训练环境** `sim/hb-env.mjs`：直接 import `game.mjs`，`env.reset({ heroes, skills, seed })` 后每回合 `env.step([seat0动作, seat1动作])` 同时结算；动作可带 `{ action, buy/buys }` 在回合前买装备（不限购）。观测为每座位 **96 维**特征（原 41 维 + 双方行动 / 购买 / 技能历史 54 维 + 购买序列槽位 1 维）+ 5 动作掩码 + 9 件装备购买掩码；`node sim/hb-env.mjs --worker` 后可用 JSON 行与 Python 训练进程通信（支持 `meta` / `reset` / `step` / `vec_reset` / `vec_step`）。
- **人机推理与模型池**：训练端导出的权重放在 `sim/weights/pool/` 并由 `manifest.json` 登记。
  - **池成员以 `manifest.json` 为准**：`models` 是通用模型（共 4 个槽位 = 3 个系列各 1 个保底 + 1 个浮动位，满 4 槽后再纳新通用要先打满槽资格赛：与守擂模型对打、得分率 > 0.5 才占槽；守擂模型是任意可被替换的旧通用模型，不要求同系列，默认取强度分最弱的末位候选，可自选，当前 4 个：`moe-v14-u260`（MoE 全英雄：共享 256×256 主干 + 每英雄 32 宽专家头，按观测里 `self_trait_<id>` one-hot 硬路由，一个文件覆盖 7 个英雄）、`research-v3-u360`、`tactician-v33-u1315`、`moe-v14-u290`（`tactician-v31-u1170` 在 `_retired/`）；`specialists` 是英雄专精（带 `specialist_hero` 字段，固定绑定英雄、技能随机，每位英雄 1 个专精槽，当前 7 份，圣骑士为 `specialist-paladin-v8-u1634`）；外加不依赖权重文件的规则模型 `berserker-rule`。一键训练纳池：专精只替换同英雄旧专精（每位英雄 1 槽）；通用入池后不超过 4 个时不淘汰，超过 4 个时先在「非系列唯一」（该系列还有别的模型；新模型同系列的旧模型也算，因为新模型会补上该系列名额）的旧通用模型里按强度分选出最弱的守擂候选（无评分排最后），新模型默认与它对打 1000 局资格赛（`--qualifier-games` 可调，0 关闭，`--retire` 指定替换时跳过；守擂模型可在纳池交互里从候选列表选择，命令行用 `--qualifier-opponent` 指定，不要求与新模型同系列），得分率（胜 1 平 0.5）> 0.5 才替换它占槽，否则新权重归档 `pool/_retired/`、池子不变；每个系列（`moe` / `tactician` / `research`）始终至少留 1 个；若各系列都只剩 1 个（例如来了全新系列）则不淘汰，池子允许超过 12 个策略（旧权重移到 `pool/_retired/`）。
  - 以上 12 个策略构成统一入口与后台互搏的随机池；抽到专精时 AI 固定使用其绑定英雄。对局进行中身份保密，结束后在战绩 / 复盘显示真实型号。旧 39 / 41 维单购买权重按特征名投影继续可用，旧 `sim/weights/{easy,normal,hard,research,counter,tactician}.json` 仅作兼容保留。
  - **购买策略**：输出 5 个行动，并按购买序列最多生成 4 个购买 token（0=停止，1..9=装备；每槽位按剩余金币收紧掩码，带槽位特征重新前向），完整购买列表记入 `buyIndices` / `items`；规则模型首回合可连续购买巨斧与铁甲。
  - **真人素材**：每次统一人机对局结束向 `data/human-decisions.jsonl` 追加一行 `herobattle-human-v1`，包含 96 维观测、合法掩码、人类购买与行动、AI 选择与概率、规则版本、回合局面和终局结果；`sim/human_data.py` 会把规则特征校正 / 升级后以低权重辅助损失（行为克隆）加入训练。
- **后台模型互搏**：默认每 30 秒从 12 个内部策略中无放回随机抽两个不同策略，各随机 / 按配置选英雄与技能，复用当前规则完整打一局；每局向 `data/selfplay-decisions.jsonl.gz` 追加独立 gzip 成员（约明文五分之一大小），包含双方模型 id/update/权重指纹、逐回合 96 维观测、动作/购买掩码、实际动作与购买、模型概率、行为混合概率、logits、价值、事件和终局收益；`sim/selfplay_data.py` 可直接读取并汇总模型覆盖与标签张量。`GET /api/selfplay` 可查看运行状态、完成局数与最近一局摘要。
- **身份恢复**：加入房间后 token 存在浏览器 `localStorage`，刷新 / 锁屏重连后自动回到原座位。

### HTTP 接口一览

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/create` | `{name}` 创建联机房间；`{name, mode:"ai"}` 创建统一人机房间并随机分配内部对手（旧 `difficulty` 参数会被忽略）；`duel:true` 开启决斗模式 |
| POST | `/api/join` | `{name, room}` → `{room, token}` |
| POST | `/api/select` | `{room, token, heroIndex, skillIndex}` |
| POST | `/api/action` | `{room, token, action}`，action ∈ attack/skill/pray/heal/block |
| POST | `/api/buy` | `{room, token, index}` |
| POST | `/api/rematch` | `{room, token}` |
| POST | `/api/leave` | `{room, token}` |
| GET | `/api/state?room=&token=` | 当前状态快照 |
| GET | `/api/info` | 端口、局域网地址、公网穿透地址 |
| GET | `/api/selfplay` | 后台模型互搏状态、完成局数与最近一局摘要 |
| GET | `/api/history?limit=50` | 历史战绩摘要列表（最新的在最前；AI 对手显示模型型号） |
| GET | `/api/history/<id>` | 单局完整记录（含逐回合战报，用于复盘） |
| GET | `/api/events?room=&token=` | SSE 状态推送 |

## 运行测试

```powershell
node --test                                              # 100 项（规则 / 联机 / 人机 / 前端 / 训练环境 / JS 推理 / cpolar 路径解析）
& 'D:\mycuda\envs\mycuda\python.exe' -m pytest -q        # 103 项（训练环境对拍 / 观测升级 / 多购买 / 数据读取 / 一键训练 / 动作强化与预期 / 满槽资格赛 / 规则基线评估）
```

## AI 训练与导出（离线）

运行游戏不需要 Python；只有重新训练 AI 时才用到。本机训练环境为 `D:\mycuda\envs\mycuda\python.exe`（不改该环境依赖）。小网络下瓶颈是 Node 环境通信，CPU 实测明显快于 GPU（实测 256×256 网络 1 次更新 CPU 约 1.0 秒、CUDA 约 4.7 秒），脚本默认 `--device cpu`，需要时可显式传 `--device cuda`。

### 一键训练（快速微调）

想直接挑一个现有模型继续训练、不用手敲一长串参数时，在项目目录运行：

```powershell
python sim/quick_train.py
# 或双击 quick-train.cmd
```

> 面向新同学的完整图文步骤、报告解读与常见问题见 **[docs/QUICK_TRAIN.md](docs/QUICK_TRAIN.md)**，下面只列要点。

脚本会列出当前随机池的全部训练模型及其检查点，依次让你选择：

1. **主角模型**：随机池编号 / 模型 id / 任意 checkpoint 路径 / `latest[N]`（自动识别 MoE、专精英雄与网络宽度）；
2. **冻结陪练模型**：从随机池的其他模型中多选（编号列表、范围、模型 id、`all`），训练时每局只在所选陪练中均匀抽取，陪练权重全程冻结，只更新主角模型；专精陪练在训练环境里也按自己的专精英雄出场（`--anchor-heroes`），与评估对位一致；
3. **动作强化（可选）**：直接回车=跳过，直接进行普通训练；可多选 `1` 动作奖励强化（训练期动作“成功”时额外加奖励，支持 attack/skill/pray/heal/block 任意动作）、`2` 动作预期训练（训练期把指定动作的平均出现概率拉向目标值，可多选动作，目标值可写小数 `0.05` 或百分数 `5%`），进入子菜单选择动作并给出示例写法（写法为 `动作,数值`，多个动作用分号隔开，如 `3,0.03`、`3,0.03;4,0.04`、`pray,0.03`、`3,5%`；子菜单里的「只写一个动作再填统一值」方式一次只能填一个动作，多填或 `all` 会提示改用成对写法；直接回车=返回；见下文）；
4. **训练局数**：默认 2000 局（约 15 次 PPO 更新、CPU 约 30～45 秒，可用 `--games` 调整）。

完成后在 `sim/runs/quick-<名称>-<时间>/` 产出：

- `ckpt_<update>.pt` / `latest.pt`：新检查点；
- `report.md` / `report.json`：对阵各陪练胜率（Wilson 95% CI）、规则模型基线（每轮固定与 `berserker-rule` 狂战士规则模型对打，默认同 `--eval-games` 局，`--rule-eval-games` 可调、0 关闭；不参与训练/纳池，仅作参考）、镜像对决（新模型 vs 新模型）与新旧自我对决（新模型 vs 训练前自己）胜率、各出招概率与购买装备倾向（每件装备的购买件数 `件/总局数`、约每几局买 1 件 / 每局约几件，按购买次数从高到低排序），以及本次使用的动作强化设置；
- `eval/*.json`：每项评估的原始报告。

最后脚本会询问是否把新检查点纳入当前人机对战随机池：选择纳入后可以**给新模型改名**（默认沿用原基础名如 `tactician-v31-u1200`；可输入 `tactician-v33` 生成 `tactician-v33-u1200`，方便多轮训练换世代命名），随后自动导出权重到 `sim/weights/pool/`、更新 `manifest.json`：专精只替换同英雄的旧专精（每位英雄 1 个专精槽，不会挤掉其他英雄或通用模型）；通用模型共 4 个槽位（3 个系列各 1 个保底 + 1 个浮动位），入池后不超过 4 个时不淘汰；满 4 槽再入池时先打满槽资格赛：守擂模型从可替换的旧通用模型里选（不要求同系列：包括有多余副本的浮动位模型和新模型同系列旧模型；系列唯一模型受保护；默认末位候选，交互列表可选或 `--qualifier-opponent` 指定），新模型与它默认对打 1000 局（`--qualifier-games` 可调，0 关闭，`--retire` 显式指定替换时跳过），新模型得分率（胜 1 平 0.5）> 0.5 才替换守擂模型占槽，否则新权重归档 `pool/_retired/`、池子不变；任何系列都不会被清空，各系列都只有 1 个时允许池子超过上限；被替换的旧权重 JSON 移入 `pool/_retired/`，manifest 备份保存在本次运行目录；**重启游戏服务后新随机池生效**。非交互可用 `--rename tactician-v33` 或 `--new-id <完整id>`。

**训练完不退出，直接在当前界面继续**：纳池询问结束后进入下一步菜单（双击 `quick-train.cmd` 默认就是这种循环模式；只有异常退出才会暂停窗口）：

1. 以上次新检查点为主角，沿用同样陪练与动作强化设置，再训一轮（继续训练；直接回车即选 1）；
2. 重新选择主角 / 陪练 / 动作强化设置，开新一轮（主角列表里会多出刚生成的新检查点，也可输入 `latest`）；
3. 查看上次训练报告；
4. 退出脚本。

带 `--yes` / `--promote` / `--no-promote` / `--dry-run` 时按非交互脚本运行，只执行一轮后自动退出。

**动作强化（不改游戏规则）**（可组合；报告与 `report.json` 的 `action_shaping` 会记录配置，训练指标记录每次更新的 `pray_rate` / `pray_prob` / `action_target_probs` / `action_bonus_triggers`）：

| 参数 | 生效阶段 | 做法与特点 |
|---|---|---|
| `--action-bonus 3,0.03`（或 `3,0.03;4,0.04`、`all,0.02`） | 仅训练期 | **动作奖励强化**：主角本回合选择的动作**成功**时额外加奖励。`attack`=未被完全格挡/平手且有实际伤害；`skill`=伤害或治疗量 > 0；`pray`/`heal`=未被打断（`success=true`）；`block`=选了格挡且对手普攻落在自己身上。只改训练奖励，不改规则数值。写法为「动作,数值」成对（动作为编号 1-5 / 英文名 / 中文名 / `all`，多个动作之间用分号 `;` 隔开；中文/英文逗号、分号可任意混用；数值可为负数表示惩罚；旧的 `pray=0.05` 写法仍兼容但不推荐） |
| `--pray-bonus 0.05` | 仅训练期 | 旧参数，等价 `--action-bonus 3,0.05` |
| `--action-target "3,0.05;4,3%"`（或 `pray,0.05;heal,3%`、`all,0.05`） | 仅训练期 | **动作预期训练**：对每个选中动作，在 PPO 损失里追加 `系数 × (可用回合里的平均动作概率 − 目标)²`；目标值支持小数 `0.05` 或百分数 `5%`（等价），只统计该动作未被掩码的回合；不保证精确等于目标 |
| `--action-target-coef 1.5` | 仅训练期 | 动作预期辅助损失系数（默认 1.0，越大越用力拉向目标） |
| `--pray-target 0.05` / `--pray-target-coef` | 仅训练期 | 旧参数，等价 `--action-target 3,0.05` / `--action-target-coef` |

**小提示：想多练祈福/恢复？** 陪练完全由你按需求挑，没有内置预设。一个思路是选格挡收益高的专精当陪练（比如战士、圣骑士：`specialist-warrior-v8-u3680`、`specialist-paladin-v8-u1620`），对手频繁格挡时硬拼普攻不划算，模型更容易在训练里学会祈福攒钱与恢复续航；这两个专精会自动以对应英雄出场训练（`--anchor-heroes`）。可与动作奖励组合，例如 `--sparring specialist-warrior-v8-u3680,specialist-paladin-v8-u1620 --action-bonus "heal,0.04;pray,0.04"`。

提示：`--teacher-prob` 的祈福教师只是把**陪练**换成祈福规则脚本，并不会直接提高主角的祈福概率，一键训练默认关闭。训练报告请同时看对阵各陪练胜率、镜像对决（应接近 50%）与新旧自我对决（应 > 50%），不要只看单一动作概率。

非交互用法示例：

```powershell
python sim/quick_train.py --protagonist tactician-v33-u1315 --sparring all --games 2000 --eval-games 200 --no-promote --yes
# 动作奖励强化 + 动作预期训练（写法为「动作,数值」，多个动作用分号隔开，预期值可写小数或百分数）：
python sim/quick_train.py --protagonist latest --sparring all --games 2000 --no-promote --yes --action-bonus "heal,0.04;pray,0.03" --action-target "3,5%;4,3%"
# 战士 + 圣骑士专精陪练：
python sim/quick_train.py --protagonist 2 --sparring specialist-warrior-v8-u3680,specialist-paladin-v8-u1620 --games 2000 --no-promote --yes --action-bonus "heal,0.04;pray,0.04"
# 纳池并改名为新世代（tactician-v33-u<新update>）：
python sim/quick_train.py --protagonist 2 --sparring all --games 2000 --promote --yes --rename tactician-v33
```

常用参数：`--games` 训练局数（默认 2000）、`--eval-games` 每项评估局数（默认 200）、`--rule-eval-games` 狂战士规则基线评估局数（默认同 `--eval-games`，0 关闭）、`--retire <模型id>` 指定淘汰对象（跳过资格赛直接替换）、`--qualifier-games` 满槽资格赛局数（默认 1000，0 关闭）、`--qualifier-opponent <模型id>` 满槽资格赛自选守擂模型（默认末位候选）、`--new-id <id>` / `--rename <基础名>` 指定纳池新模型名、`--device cpu|cuda|auto`、`--action-bonus` / `--pray-bonus` / `--action-target` / `--action-target-coef` 动作强化与预期训练、`--dry-run` 仅查看训练计划。

**未纳池时如何继续训练**：新检查点始终保存在 `sim/runs/quick-<名称>-<时间>/ckpt_<update>.pt`（同目录 `latest.pt` 是最新副本，`sim/runs/` 不进 git）。交互模式训练完在菜单选 `1` 即可直接以上次新检查点接着练；重启脚本或脚本化调用时，把该检查点作为主角即可，不必回到原模型：

```powershell
python sim/quick_train.py --protagonist latest --sparring all
# 或指定路径：
python sim/quick_train.py --protagonist sim/runs/quick-tactician-v32-20261221-122210/ckpt_1244.pt --sparring all
```

交互运行时，主角选择处也会列出最近几次一键训练产物，输入 `latest` 即可选中最近一次的新检查点（`latest2` / `latest#2` / `最近#2` 选最近第 N 次）；从该路径续训会自动沿用原模型的 base id（例如 `tactician-v32-u1244` 续训后仍归入 `tactician-v32`）。

随机池由 `sim/weights/pool/manifest.json` 定义，组成随一键训练纳池动态变化：

- **通用模型**（`manifest.models`，4 个槽位 = 3 个系列保底 + 1 个浮动位，满槽纳新先打资格赛、得分率 > 0.5 才占槽、守擂模型可自选，当前 4 个）：`moe-v14-u260`、`research-v3-u360`、`tactician-v33-u1315`、`moe-v14-u290`（`tactician-v31-u1170` 已按满槽资格赛结果移入 `_retired/`）
- **英雄专精**（`manifest.specialists`，每位英雄 1 个专精槽，当前 7 份）：`specialist-paladin-v8-u1634`、`specialist-ranger-v8-u1760`、`specialist-mage-v8-u2500`、`specialist-berserker-v8-u1840`、`specialist-priest-v8-u2560`、`specialist-assassin-v8-u2380`、`specialist-warrior-v8-u3680`
- **内置规则**：`berserker-rule`

当前共 **12 个隐藏内部对手**（不代表玩家可选档位；精确名单以 `manifest.json` 为准）。池内权重均来自 **96 维观测 + 序列多购买** 环境（v8 专精各 +300 更新；通用模型从旧 41 维权重按名迁移续训），后续通过一键训练纳池迭代成员（专精每位英雄 1 份、通用 4 槽保底 3 系列 + 1 浮动位，满 4 槽后新通用先与守擂模型打资格赛、得分率 > 0.5 才占槽；守擂默认强度末位候选、可自选，不要求同系列；如 `tactician-v33-u1315`、`specialist-paladin-v8-u1634`；被替换的旧权重在 `pool/_retired/`）。「泰坦之心 +3000→+2400 生命」与 2026-12-21「铁壁 / 守护庇佑」两次规则调整后按决定**未重训池内权重**（观测维度与字段未变，仍可加载；如需按新规则精确对位可用 `sim/quick_train.py` 续训）。详细记录见 `HANDOFF_AI_TRAINING_LATEST.md`，完整方法论复盘见 `RETRO_RL_PRACTICE.md`。

以下用 `python` 指代本机 Python 环境（`D:\mycuda\envs\mycuda\python.exe`）：

```powershell
# 1. 自博弈基础训练（约 2 分钟，CPU）
python sim/train_ppo.py --updates 400 --envs 64 --horizon 2048 --out sim/runs/ppo-selfplay

# 2. 带历史锚点的联赛精修（防止只保留近期快照导致循环克制）
python sim/train_ppo.py --resume sim/runs/ppo-selfplay/ckpt_0400.pt `
  --anchors sim/runs/ppo-selfplay/ckpt_0150.pt sim/runs/ppo-selfplay/ckpt_0200.pt sim/runs/ppo-selfplay/ckpt_0300.pt sim/runs/ppo-selfplay/ckpt_0350.pt `
  --anchor-prob 0.65 --updates 160 --entropy 0.04 --lr 0.0001 --out sim/runs/ppo-league

# 3. 全 42 组合自适应续训（7 英雄 × 6 技能）
python sim/train_ppo.py --resume sim/runs/ppo-combo-v3/ckpt_1100.pt `
  --anchors sim/runs/ppo-combo-v3/ckpt_1000.pt sim/runs/ppo-combo-v3/ckpt_1100.pt `
  --anchor-prob 0.4 --updates 100 --entropy 0.025 --lr 0.00005 `
  --combos sim/combos.json --combo-explore 0.1 `
  --adaptive-combos --combo-update-every 10 --combo-floor 0.35 `
  --out sim/runs/ppo-adaptive-v7

# 4. 固定种子评估（2000 局 + Wilson 95% 置信区间；加 --combos 按组合池选将）
python sim/eval.py --model sim/runs/ppo-combo-v3/ckpt_1100.pt --opponent random --games 2000 --combos sim/combos.json

# 5. 代际基线评估：候选模型同时对战 n-100、n-200、n-300
python sim/generation_eval.py --model sim/runs/ppo-adaptive-v10/ckpt_1500.pt --games 1600

# 6. 密集检查点矩阵：显著三循环、峰谷回退、maximin 与行动分布
python sim/stop_eval.py matrix `
  --checkpoints sim/runs/ppo-adaptive-v9/ckpt_1400.pt `
                sim/runs/ppo-adaptive-v10/ckpt_1500.pt `
                sim/runs/ppo-adaptive-v11/ckpt_1600.pt `
                sim/runs/ppo-adaptive-v12/ckpt_1700.pt `
  --games 1600 --jobs 4 --out-dir sim/runs/stop-eval/matrix-demo

# 7. 候选质量门：对随机、历史基线、参考峰值与 42 组合自对弈
python sim/stop_eval.py gate `
  --candidate sim/runs/ppo-adaptive-v11/ckpt_1600.pt `
  --baselines sim/runs/ppo-adaptive-v11/ckpt_1500.pt sim/runs/ppo-adaptive-v8/ckpt_1300.pt sim/runs/ppo-combo-v3/ckpt_1100.pt `
  --reference sim/runs/ppo-adaptive-v9/ckpt_1400.pt `
  --games 1600 --random-games 2000 --self-games 2000 --jobs 5

# 8. 导出新的内部对手权重（不会在页面暴露身份）
python sim/export_weights.py `
  --checkpoint sim/runs/ppo-equipment-v27-counter-refine/ckpt_1120.pt --out sim/weights/counter.json `
  --id counter --label counter --temperature 1.0
```

- `sim/runs/` 是本地训练产物，已被 `.gitignore` 忽略；运行时只读取 `sim/weights/pool/` 与 `sim/weights/*.json`。
- `sim/combos.json` 覆盖 7 个英雄 × 6 个技能共 42 种组合，每个英雄等概率出场。传入 `--adaptive-combos` 时，训练器按各组合的平滑胜率调整该英雄内部的技能权重，并用 `--combo-floor` 保证所有技能仍有探索概率；权重快照写入运行目录的 `combo_weights.json`。
- 固定代际基线保存在 `sim/baselines/ckpt_*.pt`（来源见 `sim/baselines/index.json`）。`sim/generation_eval.py` 读取候选 checkpoint 的更新编号，用同一种子分别对战 n-100、n-200、n-300；单看一条基线会受自博弈非传递性影响，应至少同时观察三代并配合全 42 组合循环赛与随机基准。
- `sim/stop_eval.py` 的停训与质量门口径（历史训练阶段使用）：每 25 次更新保存并跑一次质量门，每 100 次或出现新高时对最近 6–8 个检查点跑完整两两矩阵。得分率按“胜 1、平 0.5、负 0”计算；“显著胜”要求得分率 95% CI 排除 50% 且胜负精确符号检验 p<0.05，只有 A>B、B>C、C>A 同时显著才记为三循环。连续 2 个门显著输给当前峰值且质量门失败即回退停训；连续 4 个门没有新显著峰值且 maximin 不提升即按平台期停训。历史候选更新内部 `hard.json` 的门槛为：对随机 ≥92%、42 组合自对弈英雄得分极差 ≤20pp、平局率 ≤15%、主导行动占比 ≤80%，且对替换前 hard 不显著落后；这些门槛不是当前统一入口的玩家档位规则。n-100 / n-200 / n-300 始终保留为诊断基线。
- 历史稳健续训曾把内部 `hard.json` 从 1100 更新为 `ppo-robust-v16/ckpt_1125.pt`（旧权重备份在 `sim/weights/archive/hard-1100.json`），其固定种子质量门与复核数据见 `HANDOFF.md`；它只作兼容历史保留，页面不再暴露任何难度档位。

## 延伸阅读

- `RETRO_RL_PRACTICE.md`：强化学习实践复盘——失败归因、停训指标、奖励设计、MoE / 专精 / 规则 / 256×256 探索与可复用原则。
- `HANDOFF_AI_TRAINING_LATEST.md`：最新 AI 训练交接——96 维观测、多购买序列、重训与换池记录、规则调整。
- `HANDOFF.md`：规则数值、数据结构、`hb-env` 接口与开发细节。
- `HANDOFF_SCRATCH_TRAINING.md`：早期实验的完整轨迹与数据。

## 旧版（Python 终端版）

`python main.py` 仍可单机运行；其中原联机模式依赖作者已下线的中心服务器（`network.py` 里的 `159.75.186.183`），联机请使用上面的网页版。
