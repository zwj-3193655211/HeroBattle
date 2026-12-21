# 英雄对决 HeroBattle

> 零依赖、可局域网联机的回合制 1v1 英雄对决游戏：**7 位英雄 × 6 个技能 × 9 件装备**，浏览器即开即玩；内置由 PPO 训练出的 **12 个内部策略随机池**与后台模型互搏素材采集。

网页联机版中，一台电脑当房主，手机 / 电脑 / 平板用浏览器打开同一网址即可对战——**不需要装客户端，也不需要线上服务器**。同一 Wi-Fi / 热点下局域网直连，跨网络可用 cpolar 内网穿透。也可以不联机：在大厅点「人机对战」，系统每局从内部对手池随机分配 AI，对局进行中隐藏模型身份，结束后历史与复盘显示真实模型型号。

## 目录

- [文档导航](#文档导航)
- [画面预览](#画面预览)
- [快速开始](#快速开始)
- [桌面版打包（Windows exe）](#桌面版打包windows-exe)
- [玩法速览](#玩法速览)
- [功能特性](#功能特性)
- [目录结构](#目录结构)
- [技术要点](#技术要点)
- [运行测试](#运行测试)
- [AI 训练与导出（离线）](#ai-训练与导出离线)
- [旧版（Python 终端版）](#旧版python-终端版)

## 文档导航

| 文档 | 面向 | 内容 |
|---|---|---|
| `README.md`（本文件） | 玩家 / 部署 | 画面预览、快速开始、cpolar 穿透、桌面版打包、玩法速览、目录结构与技术要点 |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | 开发者 | 环境与常用命令、模块职责地图、已冻结的规则数值、HTTP 接口与 SSE、`hb-env` 协议、测试、踩坑与约束、下一步 |
| [docs/AI_TRAINING.md](docs/AI_TRAINING.md) | 训练 / 调模型 | 训练体系总览、当前随机池与纳池规则、常用命令、训练历程、复盘结论与未验证项 |
| [docs/QUICK_TRAIN.md](docs/QUICK_TRAIN.md) | 第一次用训练脚本 | 一键训练交互步骤、报告解读、动作强化与预期训练、改名纳池、FAQ |
| [docs/DESKTOP_TUNNEL.md](docs/DESKTOP_TUNNEL.md) | 桌面版玩家 | 桌面版内网穿透（cpolar）一次性准备、脚本用法、FAQ |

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

## 桌面版打包（Windows exe）

除了「房主用 Node 起服务 + 浏览器访问」，也可以用 Electron 打成桌面版，双击即玩（玩家不需要装 Node，也不需要自己开浏览器）。桌面版内嵌同一个 `server.mjs`：`electron/main.mjs` 调 `createHeroServer()` 起本机服务，再开应用窗口加载 `http://127.0.0.1:<随机空闲端口>`；存档写到 `%APPDATA%\HeroBattle\data`（通过 `HEROBATTLE_DATA_DIR` 重定向，安装目录只读也没问题）。

- **保留同一 Wi-Fi / 手机热点局域网直连**：服务监听 `0.0.0.0`，大厅里照常显示并复制「局域网地址 + 房间号」，同一网络的手机/电脑用浏览器打开即可加入（首次启动允许 Windows 防火墙提示）。
- **内网穿透（cpolar，可选）**：默认不开启。房主电脑装好 cpolar 并配置 authtoken 后，双击配套脚本 `desktop-tunnel.cmd` 就能给正在运行的桌面版开启/关闭穿透，成功后大厅会显示公网地址与复制按钮；也可以在启动时加 `--tunnel` 参数或设置环境变量 `HEROBATTLE_TUNNEL=1`。详细步骤见 [docs/DESKTOP_TUNNEL.md](docs/DESKTOP_TUNNEL.md)。
- Steam 上架尚未接入 Steamworks（成就 / 云存档 / 联机），当前产物是本地单机 + 局域网直连 + 可选 cpolar 穿透的桌面版。

```powershell
npm install                      # 安装 Electron 与 electron-builder（devDependencies）
npm run desktop                  # 开发模式直接运行桌面窗口
npm run desktop:build            # 打包到 release/（便携版 + NSIS 安装包）
```

产物（`release/` 已被 `.gitignore` 忽略）：

- `release/HeroBattle-<版本>-portable.exe`：免安装便携版
- `release/HeroBattle-<版本>-setup.exe`：NSIS 安装包（可选安装目录、创建「英雄对决」快捷方式，安装目录自带配套脚本与说明）
- `desktop-tunnel.cmd` / `desktop-tunnel.ps1`：桌面版配套的内网穿透开关脚本（便携版把它和 exe 放同一文件夹即可用；安装包已内置）

打包内容：`electron/`、`server.mjs`、`game.mjs`、`ai.mjs`、`store.mjs`、`selfplay.mjs`、`sim/hb-env.mjs`、`sim/weights/**/*.json`、`public/`、`favicon.ico`；应用图标 `build/icon.ico`；打包配置在 `package.json` 的 `build` 字段。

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
docs/
  DEVELOPMENT.md    开发者文档（环境与命令、模块职责、冻结规则、HTTP 接口、hb-env 协议、测试与约束）
  AI_TRAINING.md    AI 训练文档（体系总览、当前随机池与纳池规则、常用命令、训练历程、复盘结论）
  QUICK_TRAIN.md    一键训练脚本使用说明（交互步骤、报告解读、动作强化、改名纳池、FAQ）
  DESKTOP_TUNNEL.md 桌面版内网穿透使用说明（一次性准备、脚本参数、手动 --tunnel、FAQ）
  screenshots/      README 使用的游戏截图（大厅 / 选将 / 战斗 / 复盘）
  promo/            宣传片素材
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
electron/main.mjs   Electron 桌面版主进程（内嵌启动 server.mjs 并用窗口加载本机地址，--tunnel 可选开启穿透）
desktop-tunnel.ps1 / .cmd  桌面版配套：为运行中的桌面版开启/关闭 cpolar 内网穿透（读 runtime.json 找端口）
build/icon.ico      桌面版应用图标（多尺寸 ico，electron-builder 使用）
release/            electron-builder 打包产物（便携 exe / 安装包，已忽略提交）
play.cmd            Windows 双击启动脚本（自动开房主 + 自动内网穿透）
quick-train.cmd     Windows 双击一键训练入口（调用 sim/quick_train.py）
install-cpolar.ps1 / .cmd  可选：一键下载 cpolar 到 tools\cpolar\（仅跨网络联机时房主需要）
stop.cmd            Windows 双击关闭脚本（关服务 + 训练 + 穿透）
stop-background.ps1 关闭后台进程的脚本本体（支持 -DryRun / -Ports）
main.py 等          旧版 Python 终端游戏（保留，可单机运行 python main.py）
```

## 技术要点

- **零依赖**：只用 Node.js 内置模块（`http` / `fs` / `crypto` / `os`），浏览器端原生 JS，无构建步骤。
- **实时同步**：`GET /api/events` 为 SSE 长连接（EventSource 自动重连），`POST` 提交操作；每个玩家只收到属于自己的视角（对手本回合出招在结算前不可见）。
- **结构化战报**：规则引擎每回合除文本 `lines` 外还产出 `events`（攻击 / 暴击 / 完全格挡 / 格挡反击 / 击穿 / 穿隙、技能、祈福、恢复、打断）与双方 `actions`，随状态一起推送；前端 `stage.js` 据此逐条演出，文本战报与旧接口保持兼容。
- **无界面训练环境** `sim/hb-env.mjs`：直接 import `game.mjs`，`env.reset({ heroes, skills, seed })` 后每回合 `env.step([seat0动作, seat1动作])` 同时结算；动作可带 `{ action, buy/buys }` 在回合前买装备（不限购）。观测为每座位 **96 维**特征（原 41 维 + 双方行动 / 购买 / 技能历史 54 维 + 购买序列槽位 1 维）+ 5 动作掩码 + 9 件装备购买掩码；`node sim/hb-env.mjs --worker` 后可用 JSON 行与 Python 训练进程通信（支持 `meta` / `reset` / `step` / `vec_reset` / `vec_step`）。
- **人机推理与模型池**：训练端导出的权重放在 `sim/weights/pool/` 并由 `manifest.json` 登记。
  - **池成员以 `manifest.json` 为准**：`models` 是通用模型（4 个槽位 = `moe` / `research` / `tactician` 三个系列各 1 个保底 + 1 个浮动位）；`specialists` 是英雄专精（带 `specialist_hero` 字段，固定绑定英雄、技能随机，每位英雄 1 个专精槽）；外加不依赖权重文件的规则模型 `berserker-rule`。当前 12 个策略的最新名单见 [docs/AI_TRAINING.md §2](docs/AI_TRAINING.md#2-当前随机池以-simweightspoolmanifestjson-为准)。
  - **纳池规则**：专精只替换同英雄旧专精（每位英雄 1 槽）；通用入池后不超过 4 个不淘汰，满 4 槽再纳新通用要先打**满槽资格赛**（守擂模型从可被替换的旧通用里选，不要求同系列；默认 1000 局、得分率 > 0.5 才占槽，否则新权重归档 `pool/_retired/`）；各系列始终至少留 1 个，池子可超过 4 通用 / 12 策略。细则见 [docs/AI_TRAINING.md §3](docs/AI_TRAINING.md#3-纳池规则simquick_trainpy)。
  - 以上策略构成统一入口与后台互搏的随机池；抽到专精时 AI 固定使用其绑定英雄。对局进行中身份保密，结束后在战绩 / 复盘显示真实型号。旧 39 / 41 维单购买权重按特征名投影继续可用，旧 `sim/weights/{easy,normal,hard,research,counter,tactician}.json` 仅作兼容保留。
  - **购买策略**：输出 5 个行动，并按购买序列最多生成 4 个购买 token（0=停止，1..9=装备；每槽位按剩余金币收紧掩码，带槽位特征重新前向），完整购买列表记入 `buyIndices` / `items`；规则模型首回合可连续购买巨斧与铁甲。
  - **真人素材**：每次统一人机对局结束向 `data/human-decisions.jsonl` 追加一行 `herobattle-human-v1`，包含 96 维观测、合法掩码、人类购买与行动、AI 选择与概率、规则版本、回合局面和终局结果；`sim/human_data.py` 会把规则特征校正 / 升级后以低权重辅助损失（行为克隆）加入训练。
- **后台模型互搏**：默认每 30 秒从当前随机池中无放回随机抽两个不同策略，各随机 / 按配置选英雄与技能，复用当前规则完整打一局；每局向 `data/selfplay-decisions.jsonl.gz` 追加独立 gzip 成员（约明文五分之一大小），包含双方模型 id/update/权重指纹、逐回合 96 维观测、动作/购买掩码、实际动作与购买、模型概率、行为混合概率、logits、价值、事件和终局收益；`sim/selfplay_data.py` 可直接读取并汇总模型覆盖与标签张量。`GET /api/selfplay` 可查看运行状态、完成局数与最近一局摘要。
- **身份恢复**：加入房间后 token 存在浏览器 `localStorage`，刷新 / 锁屏重连后自动回到原座位。

### HTTP 接口一览

完整接口表（联机房间 / 人机 / SSE / 历史 / 互搏 / 桌面版穿透 `/api/tunnel`）见 [docs/DEVELOPMENT.md §4](docs/DEVELOPMENT.md#4-http-接口与-sse)。

## 运行测试

```powershell
node --test                                              # 101 项（规则 / 联机 / 人机 / 前端 / 训练环境 / JS 推理 / cpolar 路径与 /api/tunnel）
& 'D:\mycuda\envs\mycuda\python.exe' -m pytest -q        # 106 项（训练环境对拍 / 观测升级 / 多购买 / 数据读取 / 一键训练 / 动作强化与预期 / 满槽资格赛 / 规则基线评估）
```

## AI 训练与导出（离线）

运行游戏不需要 Python；只有重新训练 / 评估 AI 时才用到 `sim/` 工具链。本机训练环境为 `D:\mycuda\envs\mycuda\python.exe`（不改该环境依赖）。
小网络下瓶颈是 Node 环境通信，**CPU 实测明显快于 GPU**（256×256 网络 1 次更新 CPU 约 1.0 秒、CUDA 约 4.7 秒），脚本默认 `--device cpu`，需要时可显式传 `--device cuda`。

体系结构、当前随机池、纳池规则、全部训练命令、训练历程与复盘结论见 **[docs/AI_TRAINING.md](docs/AI_TRAINING.md)**；一键训练的完整图文步骤见 **[docs/QUICK_TRAIN.md](docs/QUICK_TRAIN.md)**。下面只留最常用的入口。

### 一键训练（快速微调）

```powershell
python sim/quick_train.py
# 或双击 quick-train.cmd
```

流程：**选主角模型 → 选几个冻结陪练 → 可选动作强化 → 训练 2000 局 → 看报告 → 决定是否纳池**（不改游戏规则，不纳池不影响线上游戏）。

- **主角模型**：随机池编号 / 模型 id / 任意 checkpoint 路径 / `latest[N]`（最近第 N 次一键训练产物）；
- **冻结陪练**：从池内其他模型多选（编号列表、范围、模型 id、`all`），每局只在所选陪练中抽取、陪练权重全程冻结，只有主角更新；专精陪练在训练环境里也按自己的专精英雄出场（`--anchor-heroes`），与评估对位一致；
- **动作强化（可选，仅训练期）**：`1` 动作奖励强化（动作「成功」时额外加训练奖励，支持 attack/skill/pray/heal/block 任意动作）、`2` 动作预期训练（把指定动作的平均出现概率拉向目标值，目标可写小数 `0.05` 或百分数 `5%`）；写法为 `动作,数值`，多个动作用分号隔开（`3,0.03`、`3,0.03;4,0.04`、`pray,0.03`）；**只改训练期信号，不改游戏规则**；
- **训练局数**：默认 2000 局（约 15 次 PPO 更新、CPU 约 30～45 秒，`--games` 可调）。

产物在 `sim/runs/quick-<名称>-<时间>/`：`ckpt_<update>.pt` / `latest.pt`（检查点）、`report.md` / `report.json`（对阵各陪练胜率与 Wilson 95% CI、`berserker-rule` 规则基线、镜像对决、新旧自我对决、各出招概率与购买倾向）、`eval/*.json`（各项评估原始报告）。

纳池时可选改名（沿用原基础名，或输入 `tactician-v33` 之类基础名生成 `tactician-v33-u<新update>`），随后导出权重到 `sim/weights/pool/` 并更新 `manifest.json`，**重启游戏服务后生效**；纳池规则（专精同英雄迭代 / 通用 4 槽 + 满槽资格赛）见 [docs/AI_TRAINING.md §3](docs/AI_TRAINING.md#3-纳池规则simquick_trainpy)。

训练与纳池询问结束后进入下一步菜单：以上次新检查点继续练 / 重新选择 / 查看报告 / 退出；`--yes` / `--promote` / `--no-promote` / `--dry-run` 为非交互单轮模式。常用参数：`--games`、`--eval-games`、`--rule-eval-games`、`--retire`、`--qualifier-games`、`--qualifier-opponent`、`--new-id` / `--rename`、`--device`、`--action-bonus` / `--action-target`、`--protagonist latest`。

```powershell
# 续训最近一次产物，不纳池
python sim/quick_train.py --protagonist latest --sparring all --games 2000 --no-promote --yes
# 动作奖励强化 + 动作预期训练
python sim/quick_train.py --protagonist latest --sparring all --action-bonus "heal,0.04;pray,0.03" --action-target "3,5%;4,3%" --no-promote --yes
# 战士 + 圣骑士专精陪练
python sim/quick_train.py --protagonist 2 --sparring specialist-warrior-v8-u3680,specialist-paladin-v8-u1634 --no-promote --yes
# 纳池并改名为新世代
python sim/quick_train.py --protagonist 2 --sparring all --games 2000 --promote --yes --rename tactician-v33
```

### 当前随机池

以 `sim/weights/pool/manifest.json` 为准，当前 12 个策略（11 个训练模型 + 规则模型 `berserker-rule`）：

- **通用（4）**：`moe-v14-u290`（MoE 全英雄：共享 256×256 主干 + 每英雄 32 宽专家头，一个权重覆盖 7 英雄）、`research-v3-u431`、`tactician-v33-u1402`、`tactician-v33-u1447`
- **英雄专精（7）**：`specialist-ranger-v8-u1760`、`specialist-mage-v8-u2500`、`specialist-berserker-v8-u1840`、`specialist-priest-v8-u2560`、`specialist-assassin-v8-u2380`、`specialist-warrior-v8-u3680`、`specialist-paladin-v8-u1634`
- **内置规则**：`berserker-rule`（固定狂战士 + 沐浴神光，无权重文件）

池内权重都来自 96 维观测 + 序列多购买环境；2026-12-21「铁壁 / 庇佑」等规则微调后部分权重按用户决定未重训、按新规则直接结算（`manifest.rule_note` / `models_note` 有记录），需要精确对位时用一键训练续训即可。名单与说明见 [docs/AI_TRAINING.md §2](docs/AI_TRAINING.md#2-当前随机池以-simweightspoolmanifestjson-为准)。

### 其它训练命令

自博弈 / 联赛精修 / 42 组合自适应续训、固定种子评估、三代基线评估、密集矩阵与质量门、导出权重等命令与评估口径见 [docs/AI_TRAINING.md §4](docs/AI_TRAINING.md#4-常用命令)。`sim/runs/` 是本地训练产物，已被 `.gitignore` 忽略；运行时只读取 `sim/weights/pool/` 与 `sim/weights/*.json`。

## 旧版（Python 终端版）

`python main.py` 仍可单机运行；其中原联机模式依赖作者已下线的中心服务器（`network.py` 里的 `159.75.186.183`），联机请使用上面的网页版。
