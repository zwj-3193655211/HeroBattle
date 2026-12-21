# HeroBattle 开发者文档

> 面向接手项目的开发者：运行环境、模块职责、已冻结的规则数值、接口、测试与踩坑。
> 相关文档：[README](../README.md)（玩家/部署）· [AI_TRAINING.md](AI_TRAINING.md)（训练体系与经验）· [QUICK_TRAIN.md](QUICK_TRAIN.md)（一键训练）· [DESKTOP_TUNNEL.md](DESKTOP_TUNNEL.md)（桌面版穿透）

## 1. 环境与常用命令

- **运行游戏**：Node.js ≥ 18（本机 v23.9.0），**零第三方运行时依赖**（只用内置模块 `http`/`fs`/`crypto`/`os`）＋ 浏览器原生 JS / Canvas 2D。不要为了让游戏跑起来引入 npm 包或依赖 Python。
- **离线训练/评估**：Python 环境 `D:\mycuda\envs\mycuda\python.exe`（Python 3.10.19、`torch 2.11.0+cu128`、`numpy 2.2.6`、RTX 5060 Laptop 8GB）。**不要往这个环境里装新包/改依赖**；游戏运行不需要 Python。
- **面向玩家的入口**：[README.md](../README.md)（含网页版、桌面版打包、内网穿透、文档导航）。

```powershell
cd D:\HeroBattle
node --test                                # Node 测试（101 项）
node server.mjs                            # 房主服务，默认端口 8000（自动探测 cpolar）
node server.mjs --port 8127 --no-tunnel    # 本地测试服务
node sim/hb-env.mjs --worker               # 训练环境 worker（JSON 行 stdin/stdout）
& 'D:\mycuda\envs\mycuda\python.exe' -m pytest -q      # Python 测试（106 项）
npm run desktop:build                       # 打包桌面版到 release/（先 npm install）
```

Git 推送（GitHub 直连超时，临时走本机 Clash 代理，仅对单条命令生效）：

```powershell
git -c http.proxy=http://127.0.0.1:7897 -c https.proxy=http://127.0.0.1:7897 push origin main
```

约定：**.gitignore** 忽略 `node_modules/`、`release/`、`release-next/`、`data/`、`*.log`、`__pycache__/`、`*.pyc`、`.pytest_cache/`、`.workbuddy/`、`sim/runs/`（本地训练轨迹与 checkpoint，不进 git）、`sim/weights/*.pt`、`tools/cpolar/`。**运行时权重 `sim/weights/*.json` 与 `sim/weights/pool/`（含 `_retired/`）必须保留在仓库里**，否则人机会降级为随机策略。文档、脚本等文本文件保持 LF；含中文的 PowerShell 脚本（`*.ps1`）必须存为 **UTF-8 with BOM**（PowerShell 5.1 否则按 ANSI 读中文会报错）。

## 2. 模块与职责地图

### 2.1 运行时（Node 服务 + 浏览器前端）

| 文件 | 职责 |
|---|---|
| `game.mjs` | **规则唯一权威**：`MAX_ROUNDS=30`、`START_GOLD=1000`、`BASE_BLOCK=225` 等常量，`HERO_POOL`/`SKILL_LIST`/`EQUIPMENT_POOL`/`HERO_TRAITS`/`TRAIT_PARAMS`，`Fighter`（`getAttack`/`getBlockValue`/`getCritProfile`/`traitView`/`buy` 等），`resolveRoundDetailed(a,b,rng)`（文本 + `events` + 观测统计字段），`judgeRound(a,b,round,labels)`。观测统计字段（`skillIndex/actionHistory/actionCounts/skillReadyRounds/purchases`）**不参与规则结算**。 |
| `server.mjs` | HTTP + SSE 服务：静态页、房间状态机（`pvp`/`ai`/`duel`）、`/api/*` 路由、cpolar 隧道（`resolveCpolarPath`/`startCpolar`/`stopCpolar`、`/api/tunnel` 仅本机）。导出 `createHeroServer(options)`（供测试与 Electron 嵌入）、`runtime` 等。 |
| `store.mjs` | 存档目录 `HEROBATTLE_DATA_DIR`（默认 `./data`）：`history.json`、`human-decisions.jsonl`、`selfplay-decisions.jsonl.gz`；历史列表/复盘展示层把「AI·未知对手」替换为真实模型型号（只改展示不改存档，旧记录用 `human-decisions` 回填、旧同名播报按座位重写）。 |
| `ai.mjs` | 纯 JS 权重推理：`loadAiPolicy`/`chooseAiMove`（5 行动 + 序列多购买最多 4 件）、`unifiedAiPolicyOrder()` 读 `pool/manifest.json` 得到随机池（通用 + 专精 + 内置 `berserker-rule`）、`validateAiPolicy` 兼容 96/41/39 维。 |
| `selfplay.mjs` | 后台模型互搏：每 30 秒从随机池无放回抽两个策略打一局，写 `selfplay-decisions.jsonl.gz`（gzip 独立成员）。主服务默认开启，`--no-selfplay` 可关；`createHeroServer()` 默认不启动计时器。 |
| `electron/main.mjs` | 桌面版主进程：写 `%APPDATA%\HeroBattle\runtime.json`（随机端口 + pid）、`createHeroServer({selfplay:null})` 监听 `0.0.0.0:0`、窗口加载 `http://127.0.0.1:<port>/`、`--tunnel`/`HEROBATTLE_TUNNEL=1` 自动启 cpolar、单实例、退出清 runtime 与 cpolar。 |
| `public/` | 单页前端：`index.html`（大厅/房间/选将/战斗/商店/结算/复盘/规则弹窗）、`app.js`（状态机、API 调用、SSE、历史与复盘渲染）、`stage.js`（Canvas 2D 演出与合成音效）、`heroes.js`（像素立绘分层）、`style.css`、图片素材（`heroes.png`/`title*.png`/`bluff.png`/`valley.png`/`icons.png`/`crest.png`）。 |

### 2.2 训练 / 评估 / 权重（`sim/`）

| 模块 | 职责 |
|---|---|
| `sim/hb-env.mjs` | 无界面训练环境：直接 `import` `game.mjs`（规则单一来源）；`HeroBattleEnv`（`reset`/`step`/`actionMask`/`buyMask`）、96 维观测 `FEATURE_NAMES`/`FEATURE_SIZE`、`--worker` JSON 行协议（`meta/reset/step/vec_reset/vec_step/close`）。 |
| `sim/bridge.py` | Python 侧 Node worker 客户端（零第三方依赖，常驻子进程 + IPC）。 |
| `sim/ppo_model.py` | Actor-Critic 网络（96→128→128→tanh，动作 5 / 购买 10 / 价值 1）与 checkpoint 读写（存 `feature_names`、`buy_mode`、`max_buys`）；`adapt_checkpoint_to_features` 按特征名迁移旧维度权重。 |
| `sim/moe_model.py` / `sim/merge_moe_experts.py` | MoE 网络（共享 256×256 主干 + 每英雄 32 宽专家头，按 `self_trait_<id>` one-hot 硬路由）；把逐英雄 checkpoint 合并成一份 MoE 权重。 |
| `sim/multibuy.py` | 每回合最多 4 个购买 token 的序列采样、槽位掩码、`sample_actions_and_buys`、`sequence_slot_masks`（训练/评估/在线推理同口径）。 |
| `sim/observation_schema.py` | 观测特征版本与升级工具：支持 39→41→96 维升级（`FEATURE_SIZE`、`BUY_SLOT_FEATURE_INDEX`）。 |
| `sim/train_ppo.py` | PPO 训练器：自博弈、`--anchors` 历史锚点联赛、`--combos`/`--adaptive-combos` 42 组合池、`--random-prob`、`--anchor-heroes`、`--target-games`、动作奖励/预期辅助损失（`action_shaping.py`）。 |
| `sim/train_coevolution.py` | 多模型共演化训练器（冻结/更新不同模型的粒度与 `train_ppo.py` 不同）。 |
| `sim/action_shaping.py` | 动作奖励强化（按 `events` 判定动作成功加训练奖励）与动作预期训练（概率目标解析）；**只改训练期信号，不改规则**。 |
| `sim/pretrain_scripted.py` | 用规则教师（`scripted_prayer.py` 等）做示范学习/行为克隆预训练。 |
| `sim/quick_train.py` | **一键训练**：选主角 + 冻结陪练 → 可选动作强化 → 训练 `--target-games` → 评估与报告（含 `berserker-rule` 基线、镜像、新旧自我）→ 纳池/改名/满槽资格赛 → 循环菜单。参数与规则见 [QUICK_TRAIN.md](QUICK_TRAIN.md)。 |
| `sim/eval.py` | 固定种子批量评估、Wilson 95% 置信区间、行动/购买分布、`--combos`。 |
| `sim/generation_eval.py` | 对 n-100/n-200/n-300 固定代际基线评估（基线在 `sim/baselines/`，`index.json` 记录来源）。 |
| `sim/stop_eval.py` | 停训评估：`matrix`（密集两两矩阵、显著三循环/强连通分量、峰谷、maximin、行动 TV）与 `gate`（质量门）。 |
| `sim/export_weights.py` | checkpoint → 纯 JSON 推理权重（`herobattle-policy-v1`），校验特征/动作/装备顺序，写 `buy_mode`/`max_buys`。 |
| `sim/select_pool.py` / `sim/select_specialists.py` | 通用模型选型与导出（0.5×对规则 + 0.5×对随机，未过门扣分）；专精检查点选型并写入 manifest。 |
| `sim/scripted_berserker.py` | 狂战士规则模型（与运行时 `berserker-rule` 同口径，无权重）。 |
| `sim/scripted_paladin.py` / `sim/scripted_counter.py` / `sim/scripted_prayer.py` | 圣骑士规则对手、反打教师（前段格挡/技能、后段祈福买装）、祈福教师；训练/评估用，不替代运行时模型。 |
| `sim/eval_rules.py` | 纯规则模型对打评估（交替座位、Wilson 区间）。 |
| `sim/human_data.py` / `sim/selfplay_data.py` | 真人素材（`data/human-decisions.jsonl`）特征校正与带权张量；互搏 gzip 轨迹读取与统计。 |
| `sim/combos.py` + `sim/combos.json` | 全 42 套英雄×技能组合池解析、自适应权重。 |
| `sim/migrate_checkpoint.py` | 旧 checkpoint 购买头迁移到当前装备表（按装备名对齐，新装备补零权重）。 |
| `sim/diagnose_buy_timing.py` / `diagnose_god_choice.py` / `diagnose_skill_ready.py` | 只读诊断脚本：购买时机、神装选择、技能感知的反事实分析。 |
| `sim/coevolution-*.json` | 多模型共演化实验配置（历史实验配置档）。 |
| `sim/weights/` | **运行时权重**：`pool/manifest.json` + `pool/<id>.json` + `pool/_retired/`；旧槽位 `easy/normal/hard/research/counter/tactician.json` 仅作兼容保留。 |
| `sim/runs/` | 本地训练轨迹/checkpoint/报告（git 忽略）。 |

### 2.3 测试、脚本与旧版

| 文件 | 说明 |
|---|---|
| `tests/*.test.mjs`（9 个） | `game`（规则数值/特性/事件）、`server`（双客户端全流程 + cpolar 路径 + `/api/tunnel`）、`history`、`hb-env`（固定 seed、原子校验、worker 协议）、`ai`（JS↔Python logits 对拍、掩码、序列购买）、`ai-server`（人机流程、隐藏型号、历史回填）、`frontend-history`（复盘渲染）、`moe`、`selfplay`。 |
| `tests/test_*.py`（16 个） | 训练/评估/工具链：`train_ppo`、`quick_train`、`action_shaping`、`multibuy`、`observation_schema`、`moe_model`/`moe_merge`、`migrate_checkpoint`、`combos`、`coevolution`、`counter_and_human`、`selfplay_data`、三个规则脚本（berserker/paladin/scripted_prayer）。 |
| `play.cmd` | 双击启动房主服务（自动探测 cpolar 穿透）。 |
| `quick-train.cmd` | 双击一键训练（调用 `sim/quick_train.py`；异常退出才暂停）。 |
| `stop.cmd` / `stop-background.ps1` | 关闭后台：指定端口的游戏服务（含其 cpolar）、训练/评估 python、训练 node worker；`-DryRun` 只列不杀，`-Ports` 换端口。 |
| `install-cpolar.ps1` / `.cmd` | 可选：下载官方 cpolar zip 解压到 `tools\cpolar\`（免管理员，不改 PATH/注册表）。 |
| `desktop-tunnel.ps1` / `.cmd` | 桌面版穿透开关：读 `runtime.json` 找端口 → `POST /api/tunnel`（或自动以 `--tunnel` 启动桌面版）。说明见 [DESKTOP_TUNNEL.md](DESKTOP_TUNNEL.md)。 |
| `main.py` / `hero_battle.py` / `network.py` / `server.py` / `game_data.py` | 旧版 Python 终端游戏（保留，可 `python main.py` 单机运行；其联机依赖已下线的中心服务器，网页版不依赖它们）。 |
| `build/icon.ico` | 桌面版图标（多尺寸）。`electron/`、`package.json` 的 `build` 字段是打包配置。 |

## 3. 已冻结的平衡性规则与数值

> 权威来源是 `game.mjs`；本表供快速查阅。改数值需同步：`tests/game.test.mjs`、`public/index.html` 规则弹窗、README 玩法表、`sim/weights/pool/manifest.json` 的 `rule_version`/`rule_note`。

### 3.1 基础规则

| 项目 | 规则 |
|---|---|
| 行动 | `attack` 攻击 / `skill` 技能 / `pray` 祈福 / `heal` 恢复 / `block` 格挡；双方同时秘密选择，一起结算 |
| 普攻区间 | `randInt(ceil(0.8 × 攻击力), 攻击力)` |
| 暴击 | 30% 概率，倍率 **1.5×**；法师技能另有技能暴击判定（基础 20%，每层奥术专注 +4%，最高 44%） |
| 技能 | 固定伤害/治疗，**不吃装备加成**；技能伤害无视格挡；冷却 = 基础冷却 + 已使用次数，每回合末 -1，上限 **5 回合** |
| 祈福 | 金币 +100，并 50% 概率攻击 +10 / 50% 概率当前生命 +150；被普攻或伤害技能打断，纯治疗技能不打断；「效果超群」收益 ×1.5（金币 +150、攻击 +15 或生命 +225） |
| 恢复 | 回复 250 生命（受治疗加成），被普攻或伤害技能打断，纯治疗技能不打断；「效果超群」回复 375 |
| 效果超群 | `SUPER_EFFECTIVE_MULT = 1.5`：法师治疗技能暴击、或圣骑士「庇佑」触发；攻击/反击/伤害技能可与暴击叠加（×1.5×1.5） |
| 治疗 | **没有生命上限、不封顶**；恢复、技能治疗、祈福与装备加血都直接增加当前生命 |
| 格挡 | 基础格挡值 225（战士「铁壁」更高）；伤害 `< 格挡值` → 完全格挡，**格挡者立刻打出一记普攻（格挡反击）**，不再反伤；`= 格挡值` → 势均力敌，实际伤害 0 且不反击；`> 格挡值` → 只承受超出部分，不反击 |
| 格挡反击 | 按格挡者自身攻击力 80%–100%、可暴击、受其特性影响；反击本身不能再被格挡 |
| 30 回合判定 | 按 `health / initialHealth` 比例判胜负，比例相同平局；血量归零落败，同时归零「玉石俱焚」 |
| 装备 | 不限购买次数（可重复买同一件），不消耗行动，战斗中随时可买；加血直接增加当前 `health`，不改初始生命 |

### 3.2 英雄与成长型特性（`HERO_POOL` / `HERO_TRAITS` / `TRAIT_PARAMS`）

| 英雄 | 血 / 攻 | 特性 | 成长规则 |
|---|---|---|---|
| 战士 | 1300 / 80 | 铁壁 `ironwall` | 格挡值 245 起；仅**完全格挡普通普攻**时 +1 层、每层 +10 格挡值（最多 3 层，最高 275），每层自己的格挡反击伤害 +15%（满层 +45%）；势均力敌/被击穿不叠层、不反击 |
| 圣骑士 | 1200 / 85 | 守护 `guard` | 受到命中暴击后叠 1 层（每层所受暴击倍率 −0.25，最多 4 层，最低 1.0）并获得「庇佑」；完全格挡成功且对方攻击触发暴击判定时同样叠层并获得庇佑。**庇佑**：下一次能产生收益的行动（普攻/反击、伤害/治疗技能、恢复、祈福）必定「效果超群」×1.5 并消耗；可与暴击叠加（×1.5×1.5）；被打断的祈福/恢复不消耗；同回合新获得的庇佑不强化本回合已选动作；治疗技能只按 ×1.5 结算一次且不触发守护 |
| 游侠 | 1000 / 100 | 穿隙 `graze` | 对手选择格挡（含完全格挡与势均力敌，未格挡不触发）时：本次伤害 = 溢出 + `round(被格挡部分 × 触发前穿透率)`；初始穿透 20%，每次触发 +3 个百分点且原始攻击力 +3，最多 6 层（穿透 38%，累计攻击 +18） |
| 法师 | 900 / 120 | 奥术专注 `arcane` | 每释放一次技能，后续技能效果（伤害与技能治疗）永久 +5%（最多 6 层，+30%），本次先按已有层数加成再叠层，不增幅通用恢复；技能暴击基础 20% + 每层 4%（最高 44%），伤害暴击 ×1.5（会被守护削减，可触发守护），治疗暴击称「效果超群」×1.5 且不触发守护 |
| 狂战士 | 1100 / 90 | 狂怒 `frenzy` | 每累计损失初始生命 10%：暴击率 +2%、暴击倍率 +0.04（`floor(healthLost / initialHealth × 10)`，最多 20 层，满层 70% / 2.3×）；回血与加装不掉层，累计损失超 100% 仍可继续叠 |
| 牧师 | 1050 / 95 | 圣疗 `grace` | 每次成功治疗（恢复/沐浴神光）后，后续治疗永久 +8%，最多 5 层（+40%）；被打断不叠层；本次治疗按施法前已有层数加成 |
| 刺客 | 950 / 120 | 致命 `deadly` | 攻击力 ×1.1（基础 + 装备 + 祈福之和再乘，四舍五入；裸装 132） |

补充：`Fighter.toView()` 暴露 `initial_health`、`health_lost` 与 `trait: { id, name, desc, stacks, max_stacks, note }`；特性层数除狂怒外存在 `Fighter.traitStacks`。

### 3.3 技能（`SKILL_LIST`）

| 下标 | 技能 | 伤害 | 治疗 | 基础冷却 |
|---|---|---:|---:|---:|
| 0 | 火球术 | 160 | 0 | 2 |
| 1 | 雷霆击 | 160 | 0 | 3 |
| 2 | 毁灭斩 | 200 | 0 | 5 |
| 3 | 冰爆 | 120 | 0 | 1 |
| 4 | 旋风斩 | 180 | 0 | 4 |
| 5 | 沐浴神光 | 0 | 220 | 3 |

### 3.4 装备（`EQUIPMENT_POOL`，初始金币 1000，不限购）

| 下标 | 装备 | 攻击 | 生命 | 价格 |
|---:|---|---:|---:|---:|
| 0 | 匕首 | +10 | 0 | 120 |
| 1 | 布甲 | 0 | +120 | 100 |
| 2 | 长剑 | +26 | 0 | 300 |
| 3 | 铁甲 | 0 | +600 | 440 |
| 4 | 命运圣剑 | +75 | 0 | 700 |
| 5 | 巨斧 | +58 | 0 | 560 |
| 6 | 泰坦之心 | 0 | +2400 | 1100 |
| 7 | 荆棘护盾 | +80 | +1600 | 1100 |
| 8 | 板甲 | 0 | +1200 | 800 |

设计要点：巨斧 560 + 铁甲 440 = 初始 1000 金即可组「一攻一血」；长剑 26 攻性价比最高（按属性÷价格）；两件 1100 神装需祈福凑钱且都带生存属性；新板甲追加为下标 8，保留旧 0..7 装备名到模型购买头的映射。

## 4. HTTP 接口与 SSE

`server.mjs` 暴露的接口（前端 `public/app.js` 与测试都按此调用）：

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/create` | `{name}` 创建联机房间；`{name, mode:"ai"}` 创建统一人机房间并随机分配内部对手（旧 `difficulty` 参数被忽略）；`duel:true` 开启决斗模式 |
| POST | `/api/join` | `{name, room}` → `{room, token}` |
| POST | `/api/select` | `{room, token, heroIndex, skillIndex}` |
| POST | `/api/action` | `{room, token, action}`，action ∈ attack/skill/pray/heal/block |
| POST | `/api/buy` | `{room, token, index}` |
| POST | `/api/rematch` | `{room, token}` |
| POST | `/api/leave` | `{room, token}` |
| POST | `/api/tunnel` | 仅本机（127.0.0.1/::1）：`{action:"start"|"stop"|"status", cpolar?}` 开关 cpolar 隧道（桌面版配套脚本用） |
| GET | `/api/state?room=&token=` | 当前状态快照（各自视角） |
| GET | `/api/info` | 端口、局域网地址、公网穿透地址/状态、英雄列表 |
| GET | `/api/selfplay` | 后台模型互搏状态、完成局数与最近一局摘要 |
| GET | `/api/history?limit=50` | 历史战绩摘要（最新在前；AI 对手显示模型型号） |
| GET | `/api/history/<id>` | 单局完整记录（含逐回合战报） |
| GET | `/api/events?room=&token=` | SSE 状态推送（EventSource 自动重连；结算前对方出招不可见） |

要点：房间状态在 `server.mjs` 闭包内；人机房创建即进入 `selecting`、AI 占 1 号座位、玩家确认后 AI 随机选将并开战、玩家交行动时同步跑 AI 决策与购买序列、重赛免投票、离开即删房；对局进行中 `state`/SSE 只给 `difficulty:"unified"`/`AI·未知对手`，结束后历史写 `aiModel`。SSE 观众不在线时单边 API 测试会看到对手「断线…」，属正常。

## 5. 无界面训练环境 `sim/hb-env.mjs`

### 5.1 Node 内

```js
import { HeroBattleEnv, ACTIONS, ACTION_INDEX, NUM_ACTIONS, NUM_ITEMS, FEATURE_NAMES, FEATURE_SIZE, makeRng } from './sim/hb-env.mjs';
const env = new HeroBattleEnv();
const obs = env.reset({ heroes: [2, 5], skills: [0, 2], seed: 42 });
const out = env.step(['attack', { action: 'block', buy: 0, buys: [0, 1] }]);
```

- 动作：`'attack' | 'skill' | 'pray' | 'heal' | 'block'`、下标 `0..4`、或 `{ action, buy?, buys? }`；一次 `step` 的校验是原子的（非法动作/冷却中/装备下标非法/金币不足先抛错，不改状态）。
- 返回：`round`、`nextRound`、`done`、`winner`、`result`、`rewards:[r0,r1]`（胜 +1 / 负 -1 / 平 0）；非 compact 另带 `lines/events/observation`；`{compact:true}` 带 `obs[2][96]`、`mask[2][5]`、`buyMask[2][9]`、`gold[2]`。
- `env.actionMask(seat)`（技能冷却时为 0）、`env.buyMask(seat)`（买得起为 1；不限购，不记录已买）。
- **96 维观测**（`FEATURE_SIZE=96`）：前 41 维 `[self 19, opp 19, round, self_skill_ready, opp_skill_ready]`；其后双方历史各 27 维（`last_action_*` 5 维 one-hot、`action_rate_*` 5 维、`skill_cast_rate`、`equip_0..8` 累计购买件数/5、`buy_count_norm`、6 个技能 one-hot）；最后 1 维 `self_buy_slot_norm`（索引 95，仅购买序列逐槽位前向时写入 `slot/(max_buys-1)`）。
  - 单边 19 维 = 12 标量（`hp_ratio, atk_norm(/300), max_hp_norm(/2500), gold_norm(/1500), skill_cd_norm(/10), skill_num_norm(/10), skill_dmg_norm(/200), skill_heal_norm(/250), block_norm(/300), crit_chance, crit_mult_norm(/2), trait_stacks_norm`）+ 7 维特性 one-hot（`ironwall, guard, graze, arcane, frenzy, grace, deadly`，狂怒用 `getFrenzyLayers()`/20）。
  - 精确顺序看 `FEATURE_NAMES`；JS 推理端（`ai.mjs`）与 Python 端必须同序。

### 5.2 worker 协议（`node sim/hb-env.mjs --worker`，stdin/stdout 每行一个 JSON）

| 命令 | 说明 |
|---|---|
| `reset` | `{cmd, heroes?, skills?, seed?, compact?}` → compact 观测（`done/round/winner/result/obs/mask/buyMask/gold`）；`compact:false` 返回完整 observation |
| `step` | `{cmd, actions, events?, lines?, compact?}` → compact 观测 + `rewards` + `playedRound` |
| `vec_reset` | `{cmd, seeds:[...], heroes?, skills?, indices?}` 批量重建（`indices` 模式只重置指定下标） |
| `vec_step` | `{cmd, actions:[[...],[...]], events?}` 对 envs 0..n-1 同时各走一回合 |
| `close` | 结束 worker |

异常返回 `{ok:false,error}` 不中断进程；`vec_step` 中某个 env 已 `done` 再 step 会让整条命令失败，训练循环要及时重置。批量接口用于 64 env 一次 IPC 往返。

## 6. 人机对战与随机池（运行时）

- **统一入口**：页面只有一个「人机对战」按钮，`POST /api/create {name, mode:"ai"}`，调用方传旧 `difficulty` 会被忽略。随机池 = `manifest.models`（通用模型）+ `manifest.specialists`（英雄专精）+ 必然追加的 `berserker-rule`，每次开局/重赛等概率抽取；进行中隐藏型号，结束后历史与复盘显示真实型号（`aiModel`）。
- **当前池成员以 `sim/weights/pool/manifest.json` 为准**（截至 2026-12-21 为 12 个策略：4 通用 + 7 专精 + `berserker-rule`；最新名单见该文件与 [AI_TRAINING.md](AI_TRAINING.md)）。
- **纳池规则**（`sim/quick_train.py`）：
  - 专精：只替换**同英雄**旧专精（每位英雄 1 个专精槽，同英雄多余副本移入 `_retired/`）。
  - 通用：共 `GENERAL_SLOT_LIMIT = 4` 个槽位 = 3 个系列（`moe`/`tactician`/`research`，缺省取 id 前缀）各 1 个保底 + 1 个浮动/末位淘汰位；入池后通用 ≤4 不淘汰；满 4 槽再纳新通用时先打**满槽资格赛**：守擂候选从可被替换的旧通用里选（不要求同系列；有副本的浮动位模型或新模型同系列旧模型；系列唯一模型受保护；按 `pool_strength` 从弱到强、无评分排最后），交互列表可选或 `--qualifier-opponent` 指定；新模型与它对打 1000 局（`--qualifier-games` 可调、0 关闭、`--retire` 指定的显式替换跳过），得分率（胜 1 平 0.5）**> 0.5** 才占槽，否则新权重归档 `pool/_retired/`、池子不变；各系列都只剩 1 个时不淘汰，池子可超 4 通用/12 策略。
  - 强度分 `pool_strength`：专精取 manifest `real_score`，通用取 `sim/runs/pool-selection/multibuy-eval/summary.json` 的 `combined`。
- **`berserker-rule`**：固定狂战士 + 沐浴神光，首回合买巨斧 + 铁甲；技能就绪必放；冷却时按持久化祈福概率在祈福/普攻间抽取（完全格挡 +20pp、未被完全格挡的普攻 −15pp 并夹在 0–100%）；祈福成功则下回合买一件布甲。无权重文件。
- **推理（`ai.mjs`）**：`chooseAiMove` 返回 5 动作与 `buyChoices/buyIndices`（最多 4 件，每槽位改写 `features[95]` 重新前向并按剩余金币收紧掩码）；旧 39/41 维权重按特征名投影兼容；权重缺失/损坏时降级为合法随机（能开局 ≠ AI 正常，排障先看启动日志与 `tests/ai.test.mjs`）。
- **素材闭环**：每次人机对局结束向 `data/human-decisions.jsonl` 追加 `herobattle-human-v1`（96 维观测、掩码、行动/购买、AI 概率、规则版本、逐回合局面、终局，不含 token）；后台互搏写 `data/selfplay-decisions.jsonl.gz`。

## 7. 桌面版（Electron）与内网穿透

- **打包**：`npm install` → `npm run desktop:build`（electron-builder，x64，便携版 `HeroBattle-<ver>-portable.exe` + NSIS 安装包 `HeroBattle-<ver>-setup.exe`）；`build` 字段列出打进 `app.asar` 的文件（`electron/`、运行时 `.mjs`、`sim/hb-env.mjs`、`sim/weights/**/*.json`、`public/`、`favicon.ico`）；`extraFiles` 把 `desktop-tunnel.*`、`install-cpolar.*`、`docs/DESKTOP_TUNNEL.md` 放到安装目录。
- **行为**：`electron/main.mjs` 在 ready 后 `import('../server.mjs')`（动态 import 前先设 `HEROBATTLE_DATA_DIR=%APPDATA%\HeroBattle\data`），`createHeroServer({selfplay:null})` 监听 `0.0.0.0` 随机空闲端口 → 写 `%APPDATA%\HeroBattle\runtime.json`（`{port,pid,startedAt}`）→ 窗口加载 `http://127.0.0.1:<port>/`。局域网直连保留（大厅显示/复制局域网地址）。单实例锁；退出时 `stopCpolar()`、关服务、删 `runtime.json`。
- **穿透**：桌面版默认不自动开启 cpolar；`--tunnel` 或 `HEROBATTLE_TUNNEL=1` 启动时自动开启；已运行的窗口可由 `desktop-tunnel.cmd`（读 `runtime.json` → `POST /api/tunnel`）或第二次带 `--tunnel` 启动来开启。详见 [DESKTOP_TUNNEL.md](DESKTOP_TUNNEL.md)。
- **Steam**：尚未接入 Steamworks（成就 / 云存档 / Steam 大厅与 P2P 联机），当前是本地单机 + 局域网直连 + 可选 cpolar 穿透的桌面版。

## 8. 测试与验证

- `node --test`：**101 项通过**（约 3 秒）。覆盖规则数值/特性/事件、完整双人联机与 SSE、存档与复盘、cpolar 路径与 `/api/tunnel`、`hb-env` 固定 seed/原子校验/worker、JS↔Python logits 对拍与掩码、人机流程/隐藏型号/回填、前端复盘渲染、MoE、后台互搏。
- `pytest -q`：**106 项通过**（约 20 秒）。覆盖训练器/动作强化与预期/多购买/观测升级/MoE/迁移/组合池/共演化/一键训练与纳池资格赛/规则脚本/真人素材/互搏数据。
- 改特征维度时三端必须同步：`sim/hb-env.mjs` 的 `FEATURE_NAMES`、`sim/observation_schema.py`、`ai.mjs`（再跑 `tests/ai.test.mjs` 对拍）。
- 改规则数值时同步：`tests/game.test.mjs`、`public/index.html` 规则弹窗、README 玩法表、manifest `rule_version`/`rule_note`。

## 9. 踩坑与约束

- **零依赖约束**：运行时只用 Node 内置模块与浏览器原生 API；不要引入 npm 包（devDependencies 里的 electron/electron-builder 仅用于打包）。
- **PowerShell 5.1**：不支持 `&&`/`||`；含中文的 `.ps1` 必须 UTF-8 BOM；不要用中文 `node -e` 内联脚本（引号编码易炸），复杂脚本写文件再跑。
- **技能冷却算法**：`coolDown = 基础冷却 + num`（旧逻辑保留，上限 5），回合末 -1，做数值核算时按此算，别当成固定冷却。
- **事件协议**：`events.outcome` 取值 `hit`/`fullBlock`/`counter`/`pierce`/`graze`；`fullBlock` 带 `block` 不再有 `reflect`；`pierce`/`graze` 带 `block` 与 `effective`；效果超群事件带 `superEffective: true`（旧的 `guaranteedCrit` 已删）；顺序示例：`attack(fullBlock)` → `attack(counter)` → `block`。
- **特性边界**（已固定，勿随意改）：见第 3.2 节表格；特别是铁壁仅完全格挡叠层、庇佑跨回合保留且被打断不消耗、穿隙任意格挡触发、奥术/圣疗先按旧层数加成再叠层、狂怒回血不掉层。
- **`hb-env` 的 compact 输出**：`obs` 是 `[2][96]`（不是旧文档里的 39/41）；96 维里索引 95 是购买槽位。
- **训练瓶颈在 Node worker IPC**：小网络下 CPU 明显快于 CUDA（实测 256×256：CPU ~1.0s/更新、CUDA ~4.7s/更新），脚本默认 `--device cpu`，不要因为 `torch.cuda.is_available()` 为真就切 GPU。
- **仿真/自博弈非传递性**：改训练阶段时保留永久锚点，评估至少同时看 42 组合循环赛、对随机基准、n-100/n-200/n-300 三代；只看单个对手或对随机胜率会被循环克制误导。
- **权重 JSON 格式 `herobattle-policy-v1`**：动作顺序、装备顺序、特征顺序、隐藏层、`buy_mode`（sequence/single）、`max_buys`、输出头必须一致；`export_weights.py` 与 `ai.mjs` 都会校验；改特征或旧装备顺序后必须重训/重导出。
- **`sim/weights/*.json` 不可加入 .gitignore**；`sim/runs/`、`sim/weights/*.pt` 可忽略。权重缺失时服务端告警并降级随机。
- 行尾：仓库文件为 LF（Git autocrlf 提示可忽略）。

## 10. 交接状态与下一步

- **已完成**：规则冻结与平衡性重构、零依赖网页版（联机/人机/决斗/复盘/排行榜/素材采集）、统一随机池（96 维 + 序列多购买）与一键训练/纳池/满槽资格赛、桌面版 exe 打包与配套穿透脚本、README 与文档整理。
- **Steam 上架待办**：申请 Steam Direct/AppID → 接入 Steamworks（`steamworks.js`/`@electron/rebuild`：成就、云存档、覆盖层）→ Steam 大厅 + P2P 联机（替代 cpolar 作为跨网方案）→ 商店页素材与审核。
- **训练方面的已知缺口**（保留自复盘）：① 决斗盲局没有训练环境与评估；② 质量门自战的 `hero_spread` 口径未改；③ 补强规则后未重跑纯规则 7×7 英雄平衡。
- **用户偏好**：不要擅自 commit / push，需用户明确要求才提交/推送；模型重训与否由用户拍板（如泰坦调整、铁壁/庇佑调整后按决定未重训，权重与规则版本在 manifest 注明）。
