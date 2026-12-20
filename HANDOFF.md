# HeroBattle 交接文档

> 更新日期：2026-12-18
> 项目目录：`D:\HeroBattle`（Git 分支 `main`，远端 `origin` = https://github.com/zwj-3193655211/HeroBattle）
> 本文档面向接手本项目的下一位 Agent / 开发者，记录进度、已冻结的规则数值、代码地图、验证方式与下一步计划。

---

## 0. 一句话现状

- **平衡性重构已完成并验证通过**：普攻区间、暴击 1.5、成长型英雄特性、格挡成功改为格挡者打出一记普攻、技能/装备新数值、30 回合按「当前生命 / 初始生命」判定；游戏无生命上限、治疗不封顶。12-18 最新规则以 `HANDOFF_AI_TRAINING_LATEST.md` 和 `game.mjs` 为准：穿隙初始 20% 穿透，在对手选择格挡时触发（包括完全格挡与势均力敌，未格挡不触发），每次 +3 个百分点且攻击 +3，最多 6 层；狂怒每层暴击率 +2%、倍率 +0.08（满层 60% / 3.1×）。
- **无界面训练环境 `sim/hb-env.mjs` 已完成**（复用 `game.mjs`、双座位同时选动作同时结算、支持 JSON 行 worker 批量调用），并有自动化测试。
- **统一人机对战与真人素材闭环已完成**：页面只保留单个「人机对战」入口，不再显示简单/一般/困难/研究档。服务端每次开局和重赛都从 `easy / normal / hard / research / counter` 内部权重池均匀随机选择，对局进行中不公开型号；结束后历史记录通过 `aiModel` 保存并显示本局真实模型型号。所有统一人机对局都会采集真人行动、购买、观测与终局素材。
- **反打教师与新候选已接入训练**：`sim/scripted_counter.py` 实现“前段格挡/技能、后段祈福买装”的规则教师；`sim/human_data.py` 校正并加载旧真人记录。反打路线最佳点 `ppo-equipment-v27-counter-refine/ckpt_1120.pt` 已导出为 `sim/weights/counter.json`，但 PPO 最终仍偏向前期买甲，未保留完整反打路线，仅作为隐藏研究对手。
- **当前 Node 测试 66/66 通过，Python 单测 35/35 通过**；统一入口、随机内部模型、进行中身份隐藏、历史型号记录与旧记录回填、完整真人素材采集、反打教师、真人数据校正及 JS/Python 推理对拍均有自动化覆盖。
- **所有改动尚未提交 Git**（含之前“水墨→像素”文案修改），工作区状态见第 2 节。

---

## 1. 项目与运行环境

- 技术栈：Node.js 纯内置模块（零第三方依赖），浏览器端原生 JS + Canvas 2D；手机免 Python。
- 当前 Node：`v23.9.0`（要求 `>=18`）。
- 启动服务：`cd D:\HeroBattle; node server.mjs`（默认端口 8000，自动拉起 cpolar 穿透）；测试用 `node server.mjs --port 8127 --no-tunnel`。
- 运行测试：`cd D:\HeroBattle; node --test`（当前 **58/58 通过**，约 2 秒）；Python 训练端 `python -m unittest discover -s tests -p 'test_*.py'` 当前 **21/21 通过**。
- 最近一次提交：`48cb5cb feat: 像素角色建模与战斗舞台，新增历史战绩、复盘与排行榜`。
- **Python 训练虚拟环境（用户已拍板）**：复用 `D:\mycuda\envs\mycuda\python.exe`（只用于离线训练/评估/导出，游戏运行不依赖 Python）
  - Python 3.10.19，`torch 2.11.0+cu128`，`torch.cuda.is_available() == True`（RTX 5060 Laptop 8GB），`numpy 2.2.6`。
  - 用户选择“零下载复用”，**不要往这个环境里装新包/改它**；训练脚本直接指向它的 `python.exe`。
  - 本机另有 `uv` / 全局 Python 3.13，但本项目不用。
- 旧版 Python 终端游戏（`main.py`、`hero_battle.py`、`network.py`、`server.py`、`game_data.py`）保留未动，网页版不依赖它们。

### 常用命令

```powershell
cd D:\HeroBattle
node --test                                   # 全部测试
node server.mjs --port 8127 --no-tunnel       # 本地测试服务（8127）
node sim/hb-env.mjs --worker                  # 启动训练环境 worker（JSON 行 stdin/stdout）
& 'D:\mycuda\envs\mycuda\python.exe' sim/train_ppo.py --updates 400 --out sim/runs/ppo-selfplay
& 'D:\mycuda\envs\mycuda\python.exe' sim/eval.py --model sim/runs/ppo-league/ckpt_0560.pt --opponent random --games 2000
& 'D:\mycuda\envs\mycuda\python.exe' sim/export_weights.py --checkpoint sim/runs/ppo-equipment-v27-counter-refine/ckpt_1120.pt --out sim/weights/counter.json --id counter --label counter --temperature 1.0
```

Git 推送（GitHub 直连超时，必须临时走本机 Clash 代理，仅对单条命令生效）：

```powershell
cd D:\HeroBattle
git -c http.proxy=http://127.0.0.1:7897 -c https.proxy=http://127.0.0.1:7897 push origin main
```

---

## 2. Git 状态（重要）

相对 `48cb5cb` 的未提交改动：

```
 M .gitignore
 M README.md
 M game.mjs
 M public/app.js
 M public/index.html
 M public/stage.js
 M public/style.css
 M server.mjs
 M tests/game.test.mjs
 M tests/server.test.mjs
?? HANDOFF.md
?? ai.mjs
?? sim/                    (hb-env.mjs、bridge.py、ppo_model.py、train_ppo.py、eval.py、export_weights.py、weights/*.json)
?? tests/ai.test.mjs
?? tests/ai-server.test.mjs
?? tests/hb-env.test.mjs
```

- 其中 `README.md / game.mjs / tests/game.test.mjs / tests/server.test.mjs` 里还包含上一轮“水墨→像素舞台”文案替换的未提交修改。
- `sim/runs/` 是本地训练轨迹/checkpoint（已忽略）；运行时权重 `sim/weights/{easy,normal,hard}.json` 未忽略，需要随项目保留。
- **用户偏好：不要擅自 commit / push，需要用户明确要求才提交/推送。**
- 仓库当前没有 `HANDOFF.md` 以外的额外文档目录；`README.md` 面向玩家与部署，`HANDOFF.md` 面向开发者交接。
- 行尾提醒：仓库文件为 LF，Git 提示 next touch 会按 autocrlf 转 CRLF，保持现有约定即可。

---

## 3. 已冻结的平衡性规则与数值（用户逐项确认）

### 3.1 基础规则

| 项目 | 规则 |
|---|---|
| 行动 | `attack` 攻击 / `skill` 技能 / `pray` 祈福 / `heal` 恢复 / `block` 格挡；双方同时秘密选择，一起结算 |
| 普攻区间 | `randInt(ceil(0.8 × 攻击力), 攻击力)` |
| 暴击 | 20% 概率，倍率 **1.5×**（技能不暴击） |
| 技能 | 固定伤害/治疗，**不吃装备加成**；技能伤害无视格挡；冷却 = 基础冷却 + 已使用次数，每回合末 -1 |
| 祈福 | 金币 +100，并 50% 概率攻击 +10（累加到 `attackPower` 原始值）/ 50% 概率当前生命 +150；被普攻或伤害技能打断，纯治疗技能不打断 |
| 恢复 | 回复 250 生命（受治疗加成），被普攻或伤害技能打断，纯治疗技能不打断 |
| 治疗 | **没有生命上限，不封顶**；恢复、技能治疗、祈福与装备加血都直接增加当前生命 |
| 格挡 | 基础格挡值 225（战士「铁壁」更高）；普攻伤害 `< 格挡值` → 完全格挡，**格挡者立刻打出一记普攻（格挡反击）**，不再反伤；伤害 `=` 格挡值 → 势均力敌，实际伤害 0 且不反击；伤害 `>` 格挡值 → 被攻击方只承受超出部分，不反击 |
| 格挡反击 | 按格挡者自身攻击力计算 80%–100%、可暴击、受其特性影响；反击本身不能再被格挡 |
| 30 回合判定 | 按**当前生命 / 初始生命**（`health / initialHealth`）判定胜负，比例相同平局；血量归零落败，同时归零「玉石俱焚」 |
| 装备 | 不限购买次数（可重复买同一件），不消耗行动，战斗中随时可买 |
| 装备加血 | 购买时直接增加当前 `health`，不改变初始生命，也不存在上限 |

### 3.2 英雄与成长型特性（`game.mjs` → `HERO_POOL` / `HERO_TRAITS` / `TRAIT_PARAMS`）

| 下标 | 英雄 | 血 / 攻 | 特性 | 成长规则 |
|---|---|---|---|---|
| 0 | 圣骑士 | 1200 / 85 | 守护 `guard` | 第 k 次受到暴击时暴击倍率 = `max(1.0, 攻击者当前暴击倍率 − 0.25×k)`，最多 4 层（累计减免 0.25/0.50/0.75/1.00）；同时获得「庇佑」，使下一次普攻或格挡反击必定暴击（伤害技能不暴击也不消耗）；完全格挡成功且敌方攻击触发暴击判定时同样叠加守护并获得庇佑 |
| 1 | 游侠 | 1000 / 100 | 穿隙 `graze` | 初始穿透 20%；对手选择格挡时触发（包括完全格挡与势均力敌，未格挡不触发）：本次伤害 = `溢出 + round(被格挡部分 × 触发前穿透率)`；随后穿透 +3 个百分点、原始攻击力 +3，最多 6 层（穿透 38%，累计攻击 +18），满层后不再增长。格挡本身的完全格挡反击/势均力敌不反击/击穿不反击边界保持不变 |
| 2 | 法师 | 900 / 120 | 奥术专注 `arcane` | 每释放一次技能，后续技能效果（伤害与技能治疗）永久 +5%，最多 6 层（+30%）；本次施法先按已有层数加成再叠层；不增幅通用「恢复」；技能另有暴击判定：基础 20% + 每层 4%（最高 44%），伤害技能暴击 ×1.5（会被守护削减）并可触发守护，治疗技能暴击称「效果超群」×1.5 且不触发守护 |
| 3 | 狂战士 | 1100 / 90 | 狂怒 `frenzy` | 每累计损失初始生命的 10%：暴击率 +2%、暴击倍率 +0.04（`floor(healthLost / initialHealth × 10)`，上限 20 层）；受伤累计、回血与加装不掉层，累计损失超过 100% 仍可继续叠层。累计 100% 为 10 层（50% / 1.9×），200% 为 20 层（70% / 2.3×） |
| 4 | 牧师 | 1050 / 95 | 圣疗 `grace` | 每次成功治疗（通用恢复/沐浴神光），后续治疗永久 +8%，最多 5 层（+40%）；被打断不叠层 |
| 5 | 刺客 | 950 / 120 | 致命 `deadly` | 攻击力 ×1.1（基础 + 装备 + 祈福之和再乘，四舍五入）；裸装 132 |
| 6 | 战士 | 1300 / 80 | 铁壁 `ironwall` | 格挡值 245 起（225+20），仅在攻击威力严格低于格挡值（**完全格挡**）时 +5，上限 300（11 层）；每层使自己的格挡反击伤害 +5%（满层 +55%）；势均力敌或被击穿不叠层、不反击 |

补充：
- `Fighter.getAttack()` 计算实际攻击力；`attackPower` 字段保留为未计特性修正的原始值。
- `Fighter.toView()` 暴露 `initial_health`、`health_lost` 与 `trait: { id, name, desc, stacks, max_stacks, note }`（`note` 供前端直接展示，如 `格挡 250`、`受暴击降为1.25`、`免疫暴击`、`穿透 23% · 攻击 +3`、`技能 +15%`、`治疗 +16%`、`暴击 40% ×2.3`、`攻击 ×1.1`）。
- 特性层数统一存于 `Fighter.traitStacks`（狂怒例外：按 `Fighter.healthLost / initialHealth` 计算层数，不存字段；所有扣血通过 `applyDamage` 累加 `healthLost`，回血与购买装备不会减少该值）。

### 3.3 技能最终数值（`SKILL_LIST`）

| 下标 | 技能 | 伤害 | 治疗 | 基础冷却 |
|---|---|---|---|---|
| 0 | 火球术 | 160 | 0 | 2 |
| 1 | 雷霆击 | 160 | 0 | 3 |
| 2 | 毁灭斩 | 200 | 0 | 5 |
| 3 | 冰爆 | 120 | 0 | 1 |
| 4 | 旋风斩 | 180 | 0 | 4 |
| 5 | 沐浴神光 | 0 | 220 | 3 |

> 数值来源：用户最初同意 160/155/175/145/180/200，随后指出“毁灭斩不够毁灭、冰爆 + 短冷却 + 法师叠层会超标”，最终用户拍板：**毁灭斩 200、冰爆 120、雷霆击 160**。
> 核算依据（30 回合、按冷却递增规则）：施放次数 火球 6 / 雷霆 5 / 毁灭斩 4 / 冰爆 7 / 旋风 4；法师叠满时冰爆 120 的满层单次 156 < 火球基础 160，总伤 966 < 火球法师 1080。
> 注意：2026-12-17 拍板后 雷霆击 160 与火球术 160 同伤但冷却 3 对 2（用户明确选择 160，不要擅自再改）。

### 3.4 装备方案 B（`EQUIPMENT_POOL`，初始金币 1000，不限购）

| 下标 | 装备 | 攻击 | 生命 | 价格 |
|---|---|---|---|---|
| 0 | 匕首 | +10 | 0 | 120 |
| 1 | 布甲 | 0 | +120 | 100 |
| 2 | 长剑 | +26 | 0 | 300 |
| 3 | 铁甲 | 0 | +600 | 440 |
| 4 | 命运圣剑 | +75 | 0 | 700 |
| 5 | 巨斧 | +58 | 0 | 560 |
| 6 | 泰坦之心 | 0 | +2400 | 1100 |
| 7 | 荆棘护盾 | +80 | +1600 | 1100 |
| 8 | 板甲 | 0 | +1200 | 800 |

设计意图（2026-12-18 调整）：攻击通过匕首、长剑、巨斧、命运圣剑分段投入；巨斧 560 金/+58 攻，与铁甲 440 金/+600 生命正好合计 1000 金，使玩家用初始金币就能组成一攻一血，板甲以 800 金/+1200 生命补足中档生存投入。命运圣剑 700 金、+75 攻：刺客单剑为 215 攻，加一把匕首为 226 攻，二者按 95% 锚点计算均低于 225 普通格挡，避免靠圣剑加匕首迅速获得压制优势。两件 1100 金神装都需要祈福凑钱，并都提供生命：泰坦之心偏向纯生存，荆棘护盾 +80 攻/+1600 生命承担攻防混合路线。装备不限购（用户明确否决“限购 1 件”）。新板甲追加为下标 8，保留旧 0..7 装备名到模型购买头的映射。

**装备调整（2026-12-20，用户决定）**：匕首 130 → 120 金（+10 攻不变）；长剑攻击力 24 → 26（300 金不变）；**泰坦之心生命 +3000 → +2400**（价格仍 1100）。性价比主口径是**属性 ÷ 价格**（`sim/runs/calc_equipment_unit_value.mjs`）：匕首每金币 0.0833 攻 → 0.686 点伤害，长剑每金币 0.0867 攻 → **0.713 点伤害**（1 点攻击 ≈ 8.23 点生命，对手普攻口径实测）——**长剑 26 攻后已是攻击装里性价比最高的一件**，匕首若维持 130 金则只有 0.63。泰坦之心调整后每金币生命为 2.182，仍是纯生命装第一，但不再过度碾压板甲（1.500）与铁甲（1.364）。完整排名与口径见 `HANDOFF_AI_TRAINING_LATEST.md` 的「装备性价比」章节。匕首改的是价格（改变「什么时候买得起」）→ 专精按新价格重训；长剑只改属性（购买掩码不变）→ 但最后一轮仍在含长剑 26 攻的最终规则下重跑（`specialist-<slug>-v5-*`）。泰坦之心只改属性、购买掩码不变，按用户决定**本轮不重训模型**。

---

## 4. 代码改动地图

### 关闭后台进程：`stop-background.ps1` + `stop.cmd`（2026-12-20 新增）

- `stop.cmd`（双击）→ 调用 `stop-background.ps1`。会关掉：监听指定端口的游戏服务（默认 8010，含它拉起的 cpolar 隧道）、训练/评估的 python 进程（按命令行里的 `sim\...py` 特征匹配，因为训练脚本都是相对仓库根启动的）、训练用的 node worker（`hb-env.mjs`）、仓库目录下启动的 node 进程。
- 参数：`-DryRun`（只列不杀）、`-Ports 8010,8000`（换端口）。
- **坑**：脚本文件必须存成 **UTF-8 with BOM**，否则 PowerShell 5.1 按 ANSI 读中文会花屏并报「字符串缺少终止符」。
- 其它项目的进程（Tabbit、hermes、MCP 等）不受影响，已实测。

### `game.mjs`（核心规则，约 470 行）
- 导出常量：`MAX_ROUNDS=30`、`START_GOLD=1000`、`ACTIONS`、`BASE_BLOCK=225`、`CRIT_CHANCE=0.3`、`CRIT_MULT=1.5`、`ATTACK_MIN_RATE=0.8`、`HEAL_ACTION=250`、`SKILL_COOLDOWN_CAP=5`、`TRAIT_PARAMS`、`HERO_TRAITS`、`HERO_POOL`（含 `trait_name/trait_desc`）、`SKILL_LIST`、`EQUIPMENT_POOL`、`ACTION_LABEL`、`RULES_TEXT`。
- `Fighter`：`getAttack()` / `getBlockValue()` / `getFrenzyLayers()` / `getCritProfile()` / `getArcaneBonus()` / `getSkillCritChance()` / `getGraceBonus()` / `traitView()` / `toView()` / `buy(index)`（不限购）。
- 内部函数：`rollBasicAttack()`（含守护暴击减免计算）、`rollSkillAttack()`（法师技能暴击判定）、`critNoteOf()`、`addGuardStack()`、`addGrazeStack()`、`healAmount()`、`applyHeal()`。
- `resolveRoundDetailed(a, b, rng)`：保持旧签名；内部 `counterAttack()` 处理格挡反击。
  - 事件 `outcome` 取值：`hit` / `fullBlock` / `counter` / `pierce` / `graze`；`fullBlock` 事件带 `block`，**不再有 `reflect` 字段**；`pierce`/`graze` 带 `block` 与 `effective`。
  - 事件顺序示例（甲攻击、乙格挡且完全格挡）：`attack(fullBlock)` → `attack(counter)` → `block`。
- `judgeRound(a, b, round)`：30 回合按 `health / initialHealth` 比较（epsilon 1e-9），reason 文案含“血量比例”。
- 导出 `resolveRound(a,b,rng)` 旧文本接口不变。

### 前端
- `public/index.html`：规则弹窗 8 条更新；大厅新增 `#preview-trait`；选将新增 `#select-trait-desc`；商店提示加“不限购买次数”。
- `public/app.js`：
  - 大厅预览显示特性名与说明；选将卡片显示 `.p-trait` 徽章、技能治疗读 `s.heal`（默认 200）、选中/默认时更新 `#select-trait-desc`。
  - 战斗属性 `fighterStats()` 新增特性 chip（`h.trait.name + · + h.trait.note`）。
  - 攻击按钮副标题 `ceil(attack_power × 0.8) ~ attack_power`；格挡按钮副标题用铁壁 `trait.note`（否则 `格挡225`）。
  - 血条按各自 `hero.initial_health` 归一化；当前生命超过初始生命时数字显示真实值、血条封满。
- `public/stage.js`：
  - `attack` 事件 `outcome === 'hit' || 'counter'` 共用命中演出；`counter` 飘“格挡反击”与“反击 -X”。
  - `fullBlock` 只播护盾 + “完全格挡”（已移除反弹演出）。
  - `pierce` / `graze` 共用击穿演出，`graze` 飘“穿隙”。
  - 沐浴神光默认治疗 220；恢复/治疗事件改用 `??` 取值（避免 0 被当缺省）。
- `public/style.css`：新增 `.preview-trait`、`.pick .p-trait`、`.trait-hint`、`.chip.trait-chip` 小幅样式。

### 测试
- `tests/game.test.mjs`：覆盖普攻区间/暴击 1.5、格挡反击、击穿、治疗不封顶、装备方案 B 价格与不限购、30 回合按初始生命比例判定、七个特性成长、事件结构、`toView`。
- `tests/server.test.mjs`：完整双客户端流程（刺客 950/120、匕首 120 → 金币 880、攻击 143、火球 160、events 校验）。
- `tests/history.test.mjs`：未改动，仍通过。
- `tests/hb-env.test.mjs`：6 项；固定 seed 复现、双座位同时结算、非法动作原子拒绝、60 局随机合法对局终止与零和奖励、compact 输出、worker 单局/向量命令。

### 新增 `sim/hb-env.mjs`（无界面环境，约 380 行）
- 直接 `import` 自 `../game.mjs`，**规则单一来源**：改 `game.mjs` 自动同步到环境。
- Node API 与 worker 协议见第 5 节。

---

## 5. `sim/hb-env.mjs` 接口速查

### 5.1 Node 内

```js
import { HeroBattleEnv, ACTIONS, ACTION_INDEX, NUM_ACTIONS, NUM_ITEMS, FEATURE_NAMES, FEATURE_SIZE, makeRng } from './sim/hb-env.mjs';

const env = new HeroBattleEnv();
const obs = env.reset({ heroes: [2, 5], skills: [0, 2], seed: 42 }); // 省略 heroes/skills 则用 rng 随机选（同 seed 可复现）
const out = env.step(['attack', { action: 'block', buy: 0, buys: [0, 1] }]); // 双座位同时动作；买装备在结算前顺序执行
```

- 动作格式：`'attack' | 'skill' | 'pray' | 'heal' | 'block'`，或下标 `0..4`，或对象 `{ action, buy?, buys? }`。
- 一次 `step` 的校验是原子的：两边动作非法、技能冷却中、装备下标非法或金币不足都会先抛错，不改任何状态。
- `step(actions)` 返回：
  - `round`（刚结算的回合）、`nextRound`、`done`、`winner`（0/1/null）、`result: { type, winner, reason }`、`rewards: [r0, r1]`（胜 +1 / 负 -1 / 平或玉石俱焚 0，零和）。
  - 非 compact：`lines`、`events`、`observation`。
  - `{ compact: true }`：`obs[2][96]`、`mask[2][5]`、`buyMask[2][9]`、`gold[2]`。
- `env.actionMask(seat)`：5 个动作是否合法（技能冷却时为 0）；`env.buyMask(seat)`：9 件装备是否买得起（不回传已经买过什么，买过仍可为 1 —— 因为不限购）。
- `env.reset()` 返回完整 observation：`{ done, round, winner, result, seats: [seatView0, seatView1] }`；每个 seatView 含 `self/opp` 快照、`actionMask`、`buyMask`、`features`。
- 观测特征 **96 维**（`FEATURE_SIZE=96`）：前 41 维保持旧布局 `[self 19 维, opp 19 维, round 1 维, self_skill_ready, opp_skill_ready]`；其后是双方历史块各 27 维（`last_action_*` 5 维 one-hot、`action_rate_*` 5 维、`skill_cast_rate`、`equip_0..8` 累计购买件数/5、`buy_count_norm`、6 个技能 one-hot）；最后 1 维 `self_buy_slot_norm` 为购买序列槽位标记（索引 95，仅购买头逐槽位前向时写入 `slot/(max_buys-1)`）。
  - 单边 19 维 = 12 个标量：`hp_ratio, atk_norm(/300), max_hp_norm(/2500), gold_norm(/1500), skill_cd_norm(/10), skill_num_norm(/10), skill_dmg_norm(/200), skill_heal_norm(/250), block_norm(/300), crit_chance, crit_mult_norm(/2，狂怒高层可超过 1), trait_stacks_norm`（狂怒用 `getFrenzyLayers()` 的累计层数/20）+ 7 维特性 one-hot（`ironwall, guard, graze, arcane, frenzy, grace, deadly`）。
  - 历史特征来自 `game.mjs` 写入的观测统计字段（`actionHistory/actionCounts/skillReadyRounds/purchases`，不参与规则结算）；`skill_cast_rate = 释放技能次数 / 技能就绪回合数`。`buildFeatures(self, opp, round, buySlot)` 第 4 参为购买槽位。
  - 精确顺序见 `FEATURE_NAMES`；JS 推理端必须复用同一顺序。
- 胜负规则与服务器一致（30 回合、血量百分比），平局/同归于尽 `winner=null`、奖励 `[0,0]`。

### 5.2 worker 协议（Python 训练进程用）

启动：`node D:\HeroBattle\sim\hb-env.mjs --worker`；stdin/stdout 每行一个 JSON。

命令与响应（成功都有 `ok:true`，异常 `{ok:false,error}` 不中断进程）：

| 命令 | 请求示例 | 说明 |
|---|---|---|
| `reset` | `{"cmd":"reset","heroes":[2,5],"skills":[0,2],"seed":42}` | 响应含 compact 观测 `done/round/winner/result/obs[2][96]/mask[2][5]/buyMask[2][9]/gold[2]`；`"compact":false` 返回完整 observation |
| `step` | `{"cmd":"step","actions":["attack",{"action":"block","buys":[0]}],"events":true}` | 返回 compact 观测 + `rewards` + `playedRound`（+ `events`；`lines:true` 带战报；`compact:false` 带完整 observation/events/lines） |
| `vec_reset` | `{"cmd":"vec_reset","seeds":[1,2,3,...]}` | 重建全部 env，返回 `results[]`；可选 `heroes/skills`（每局 `[[h0,h1],...]` 或统一 `[h0,h1]`）；`indices` 模式只重置指定下标（`{"cmd":"vec_reset","indices":[0,5],"seeds":[...,...],"heroes":[[2,5],...],"skills":[[0,2],...]}`） |
| `vec_step` | `{"cmd":"vec_step","actions":[["attack","block"],["skill","pray"],...]}` | 对 envs 0..n-1 同时各走一回合，返回 `results[]`（加 `"events":true` 带事件） |
| `close` | `{"cmd":"close"}` | 结束 worker |

批量接口设计目的：64 个 env 一次 IPC 往返，摊薄 Node↔Python 通信开销。注意 `vec_step` 里若某个 env 已 `done` 再 `step` 会返回该条错误（整条命令失败），训练循环应先重置/替换已结束的 env。

---

## 6. 验证记录（2026-12-18）

- `cd D:\HeroBattle; node --test` → **58 tests / 58 pass / 0 fail**。
- `D:\mycuda\envs\mycuda\python.exe -m unittest discover -s tests -p 'test_*.py'` → **21 tests / 21 pass**。
- 自动化覆盖：
  - `tests/game.test.mjs` / `tests/server.test.mjs` / `tests/history.test.mjs`：规则数值、守护四层减免与倍率（1.25 → 1.0 免暴）、完整双人联机流程、存档与 SSE 全部通过。
  - `tests/hb-env.test.mjs`：固定 seed 复现、双座位同时结算、非法动作原子拒绝、worker 单局/批量命令，以及新增 `meta` 命令的特征/动作/装备元数据断言。
  - `tests/ai.test.mjs`：五份内部权重与顺序校验、统一入口随机抽签、39 维前向输出、Python checkpoint 与 JS 在同一局面的 logits 对拍、冷却与购买掩码、权重缺失时的合法随机降级。
  - `tests/ai-server.test.mjs`：统一人机建房、忽略客户端旧难度参数、对局进行中隐藏型号、结束后历史记录真实 `aiModel`、旧记录从真人素材回填、每次开局及重赛随机分配内部模型、整局至结算、立即重赛、素材采集和离开销毁房间。
  - `tests/test_counter_and_human.py`：反打规则教师的阶段行为与购买优先级、真人素材加载、旧规则特征校正、权重与跳过统计。
- 旧三档阶段的历史固定种子 2000 局评估仍保留在下方记录中：简单权重 **65.65%**、一般权重 **86.45%**、困难权重 **96.05%**。这些数字只描述旧内部权重，不再是当前可选档位或当前规则下的结论。
- 历史跨权重与稳定性验证：
  - 一般档对简单档胜率 **75.65%**；困难档对一般档胜率 **73.65%**。
  - 最终困难档对 100 次模型 **82.4%**、对 300 次模型 **71.6%**、对原始 400 次模型 **66.0%**；对 200 次模型胜率 47.7% + 平局 25.1%，综合得分 **60.25%**，未被任一早期锚点明显克制。
- 旧版无头 Edge + 真实本地服务手机视口（390×844）冒烟的历史记录：
  - 大厅显示简单/一般/困难入口且无横向溢出；点困难 → 选圣骑士与火球术 → 进入战斗 → 12 回合完成整局 → 显示惜败与“再来一局”。
  - 战报包含 AI 行动；点击重赛直接回到选将，无需投票。
  - 全程无失败请求、无页面脚本异常。临时冒烟脚本、截图和临时权重已删除。
- `tests/hb-env.test.mjs` 包含 worker 真实子进程测试（`meta`/reset/step/非法动作/vec_reset/vec_step/局部重置）。

---

## 7. PPO 自博弈 AI 与统一人机对战（原三档设计已归档）

最初目标是训练一个小模型操控人机，提供**简单 / 一般 / 困难**三档；2026-12-18 起为了减少玩家针对固定模型套路的空间，改为统一的「人机对战」入口。训练、评估、导出、服务端推理和页面入口均已按统一随机池运行。

### 7.0 当前统一入口与素材闭环

- 页面只有一个“人机对战”按钮；`POST /api/create` 只接受 `{ name, mode: "ai" }` 作为客户端契约，调用方仍传旧的 `difficulty` 时服务端会忽略。
- 当前 `UNIFIED_AI_POLICY_ORDER = ['easy','normal','hard','research','counter','tactician','berserker-rule']`：前六项是实际存在的权重模型，最后一项是不依赖权重文件的内置狂战士规则模型，七者等概率抽取；重赛会重新抽签。`easy / normal / hard / research` 等文件名仅为内部池兼容编号，不再代表用户可见难度。
- `berserker-rule` 固定狂战士与 `沐浴神光`（圣光术），首回合同时购买巨斧与铁甲；技能就绪必放，冷却时按持久化的祈福概率在祈福/普攻间抽取。完全格挡使祈福概率 +20 个百分点，未被完全格挡的普攻使祈福概率 −15 个百分点并夹在 0–100%；祈福成功后下一回合购买一件布甲，被打断不买。该模型同时参与后台互搏，结束后历史显示型号“狂战士规则”。
- 对外 `state` 与 SSE 在对局进行中只显示 `difficulty:"unified"` / `AI·未知对手`；对局结束后历史记录保存 `aiModel` 并在历史列表与复盘显示真实型号。旧 `unified` 历史按对局 id 从真人素材回填，找不到时显示“未知”。
- 每场统一人机对局都走真人素材采集，完整结束后向 `data/human-decisions.jsonl` 追加 `herobattle-human-v1`。记录包含 96 维观测、合法掩码、行动/购买、AI 概率、规则版本、逐回合局面和终局，不包含玩家 token。
- 当前 `counter.json` 来自 `ppo-equipment-v27-counter-refine/ckpt_1120.pt`。它提高了对 980 的一般棋力，但没有保持“前期不买、后段祈福、装备收尾”的路线，因此只作为隐藏研究对手，不代表通过完整部署质量门，也没有替换 `hard.json`。

### 7.1 训练与评估链路

- **规则单一来源**：`sim/hb-env.mjs` 直接复用 `game.mjs`，观测为每个座位 96 维特征；learner 输出 5 个行动（`attack/skill/pray/heal/block`）与购买序列（最多 4 个 token：0=停止，1..9=装备；每个槽位用带 `self_buy_slot_norm` 的观测重新前向，并按剩余金币收紧掩码），分别应用 `actionMask` / `buyMask`。游戏规则购买装备不限次数，AI 层最多连续决定 4 件，不改变游戏规则。
- **模型**：`sim/ppo_model.py` 中 Actor-Critic 默认 `96 → 128 → 128 → tanh`（旧权重按特征名迁移，新增列初始化为 0），三个输出头分别为行动 5 维、购买 10 维、价值 1 维；checkpoint 保存权重、数据结构、特征顺序、`buy_mode`（`sequence`/旧 `single`）、`max_buys` 和训练元数据。旧 39/41 维单购买 checkpoint 仍可按名迁移后作为新环境续训起点/对手。
- **PPO 自博弈**：`sim/train_ppo.py` 默认 64 个并行环境、2048 步采样，另一座位由随机策略或历史 checkpoint 池控制。基础训练 `sim/runs/ppo-selfplay` 完成 400 次更新，约 1.9 万局。默认双方每次随机选英雄/技能；传入 `--combos sim/combos.json` 时，每个英雄等概率出场、再按权重选择适配技能，并以 `--combo-explore` 混入完全随机组合探索。
- **全 42 组合与自适应权重**：`sim/combos.py` 解析并校验组合池，`sim/combos.json` 覆盖 7 英雄 × 6 技能共 42 套构筑，不再限制单个英雄最多适配两个技能。传入 `--adaptive-combos` 后，训练器按当前模型在各组合上的平滑得分定期更新该英雄内部的技能权重（`--combo-update-every/--combo-decay/--combo-floor/--combo-min-games`），权重下限保证所有组合仍可探索；每次快照写入运行目录 `combo_weights.json`。`sim/eval.py --combos` 使用同一分布并在报告中输出 `combo_coverage`。
- **锚点联赛精修**：基础自博弈出现跨阶段循环克制，原始 400 次模型对 150 次模型胜率仅 12.4%。因此从 400 次 checkpoint 续训，永久保留 150/200/300/350 次模型为锚点，以 `--anchor-prob 0.65` 混入对手池，精修到 560 次，产物在 `sim/runs/ppo-league`。
- **固定种子评估**：`sim/eval.py` 默认 2000 局，支持随机或 checkpoint 对手、独立种子、Wilson 95% 置信区间与英雄覆盖统计。
- **代际基线评估**：`sim/baselines/` 固化保存百代或半百代检查点（来源见 `index.json`），`sim/generation_eval.py` 自动用同一随机种子让候选模型分别对战 n-100、n-200、n-300，并汇总胜负、平局、得分、区间与平均回合。单看 n-100 会受非传递循环误导，必须至少同时看三代基线。
- **导出**：`sim/export_weights.py` 将 checkpoint 转换为纯 JSON，导出前校验特征、动作和装备顺序；当前内部池为 `sim/weights/{easy,normal,hard,research,counter}.json`。
- 完整训练、评估、导出命令见 `README.md` 的“AI 训练与导出（离线）”；训练脚本默认 `--device cpu`，运行时不需要 Python。

### 7.2 原三档配置（历史内部权重来源）

| 原标签 | 来源 checkpoint | 温度 | 随机行动率 | 随机购买率 | 对随机 2000 局胜率 |
|---|---|---:|---:|---:|---:|
| 简单 | `ppo-selfplay/ckpt_0050.pt` | 2.0 | 0.80 | 0.85 | 65.65% |
| 一般 | `ppo-selfplay/ckpt_0150.pt` | 1.0 | 0.30 | 0.45 | 86.45% |
| 困难 | `ppo-robust-v16/ckpt_1125.pt` | 0.35 | 0 | 0 | 96.10% |

- 这些配置现只是隐藏随机池中不同内部策略的来源记录，页面不再显示“简单/一般/困难”，也不能由客户端选择。
- `sim/runs/` 与 checkpoint 是本地训练产物，已忽略；`sim/weights/*.json` **未忽略且必须随项目保留**，否则人机会退化为随机策略。

### 7.3 运行时推理（`ai.mjs`）

- `loadAiPolicy()` 加载并缓存 `sim/weights/<difficulty>.json`；`validateAiPolicy()` 检查格式版本、`feature_names`、`actions`、`items`、隐藏层维度以及三个输出头维度。
- `policyLogits()` 用零依赖纯 JS 实现 `Linear + tanh`；`chooseAiMove()` 对 logits 应用温度和掩码采样，再按 `random_action_rate` / `random_buy_rate` 混入随机选择，保证冷却中的技能、买不起的装备不会被选中。
- 权重缺失或损坏时，`chooseAiMove()` 仍会从合法掩码中随机选择，避免阻断人机开局；这属于降级路径，不代表正常 AI 已加载。
- `tests/ai.test.mjs` 用同一 96 维局面比对 Python checkpoint 与 JS 的 logits，误差约 `1e-6`，并用测试固化特征/动作/装备顺序；另有 `buy_mode="sequence"` 权重连续购买与按剩余金币收紧掩码的用例。旧 39/41 维权重由 `policyLogits` 按特征名投影继续可用。

### 7.4 服务端与前端接入

- `server.mjs` 的 `POST /api/create` 支持 `{ name, mode: "ai" }`；旧 `difficulty` 参数会被忽略。服务端从实际存在的内部权重均匀抽取模型，AI 占 1 号座位、玩家占 0 号座位，房间直接进入 `selecting`，双人不得再加入。
- 玩家确认英雄与技能后，AI 随机选择英雄与技能并立即开战。玩家提交行动后，服务端同步调用 AI 推理；动作与购买序列（最多 4 件装备，按剩余金币逐个判定）随后与玩家行动同回合结算；AI 的购买结果写入战报。
- 人机结算页的“再来一局”直接重新随机内部模型并回到选将阶段，不需要双方投票；玩家离开时人机房立即删除。双人房（`mode: "pvp"`）的建房、加入、投票重赛逻辑保持不变。
- 大厅 `public/index.html` 只保留一个 `#btn-ai-game`“人机对战”按钮；`public/app.js` 的 `createAiGame()` 不向服务端承诺任何档位。对局进行中的状态与 SSE 隐藏内部模型身份，历史记录和复盘显示真实型号。打开复盘会先关闭结算遮罩，避免固定定位的结算层遮挡复盘内容；复盘面板占满视口可用高度，战报区自适应伸展，AI 信息卡内突出显示本局模型编号。
- 战报双方统一使用 `玩家名（英雄）` 署名，避免同名英雄混淆；`game.mjs` 的 `resolveRoundDetailed` 可接收双方称呼并在穿隙触发时输出本次穿透率、叠层数、攻击力变化与后续穿透率。人类 `/api/buy` 购买与 AI 购买均进入 `roundLogNotes` / 回合战报，随即计入历史；旧记录读取时用结构化事件重排同名英雄文案，并从 `human-decisions.jsonl` 的 `human-buy` 按回合补齐人类购买，不改写原存档。

### 7.5 当前取舍

- AI 目前不决定选将，只由服务端随机选择英雄与技能；策略网络负责每回合行动与最多 4 件装备的购买序列。
- AI 观测中可以看到双方英雄特性 one-hot、血量/攻击/金币/技能伤害与治疗/冷却/使用次数/格挡/暴击/特性层数，并会据此改变行动，因此不是全局固定策略；但**没有**对手初始装备、购买历史、历史行动序列的显式输入，只能从当前总属性间接推断；同伤害同治疗的技能也没有独立技能名 one-hot（当前火球术与雷霆击从冷却等特征间接区分）。
- 训练与线上均为零和终局奖励（胜 +1、负 -1、平局/同归于尽 0），没有额外回合奖励，也没有改动已冻结的规则数值。
- 若后续继续提升，可再评估选将策略、更多历史特征或购买序列；这些属于后续增强，不是当前接入的阻塞项。

### 7.6 穿隙削弱与组合池平衡诊断（2026-12-17，历史规则）

- 游侠穿隙旧规则为“被完全格挡仍造成 30%、不触发格挡反击、不给铁壁叠层”；旧困难档 42 构筑自博弈中游侠综合得分约 90%。本节记录的 12-17 中间规则为 **15% 穿透、格挡者正常反击并叠铁壁、游侠自己不叠攻**；12-18 曾先后试验“完全格挡和势均力敌也穿透叠层但不加攻”“仅严格击穿时触发”，现已被最新的“任意格挡触发、初始穿透 20%、每层 +3 个百分点 / +3 攻、最多 6 层”取代，见 `HANDOFF_AI_TRAINING_LATEST.md` 与 3.2 节。
- 新规则下全 42 构筑循环赛受单一策略影响极大：同一训练谱系的检查点会因大量格挡/治疗而摆动，不能只用一组平均胜率下结论。随机策略基线在 14 套人类倾向构筑中英雄综合分为 42.5%–54.8%，说明基础数值本身较接近；模型训练后的差异更多来自策略利用与循环。
- `sim/runs/ppo-combo-v1/ckpt_0820.pt` 在 14 套组合池自博弈（3136 局）中：游侠 74.8%、法师 67.8%、刺客 57.6%、狂战士 45.3%、牧师 44.9%、圣骑士 33.0%、战士 26.6%，平局率 4.3%。随后继续训练到 `ppo-combo-v3/ckpt_1100.pt`（160 次更新，锚点 600/775/820/850/940），组合池自博弈变为：游侠 53.6%、法师 57.5%、刺客 55.5%、狂战士 53.4%、牧师 52.1%、圣骑士 43.0%、战士 35.0%；平局率 2.7%，KO 局 25.9%，攻击/技能/恢复/格挡约 44%/22%/10%/24%，行动分布不再塌缩。
- 跨模型对局显示继续训练确实提升了棋力：1100 对 975 约 78.2%、对 940 约 83.2%、对 850 约 85.0%、对 820 约 81.8%，全 42 构筑对随机 95.15%；对旧 600 为 65.25%（该类跨代循环对局仅作参考，不能只看单组）。1100 的 3136 局组合池循环赛先手得分 50.54%（Wilson 95% 大致覆盖 50%），没有明显先后手偏差。
- 本地真实对局 `data/history.json` 中的人类选将样本很少且异质（出现过法师+毁灭斩、圣骑士+雷霆击、牧师+旋风斩等），因此 `sim/combos.json` 是设计先验而非统计结论；接入更多真实对局后应按真实选将频率更新。

### 7.7 全 42 自适应续训与三代基线（2026-12-17）

- 旧 14 套人类倾向组合池仅是初始先验，不应限制后续探索；现已替换为 7×6 全 42 组合。训练可自适应调高当前模型表现较好组合的采样权重，同时保留概率下限；例如 `ppo-adaptive-v7` 末次快照中，法师权重偏高为沐浴神光、火球术、毁灭斩，刺客偏高旋风斩，战士偏高毁灭斩与沐浴神光，每个英雄的 6 个技能仍全部保留。
- 纯 1100 锚点自博弈（`ppo-self-v4`）到 1150 后出现大量格挡/自疗和平局上升，1200 循环赛平局 42%；这类防守策略不因“低 KO”本身被判为坏，但 42% 平局使奖励信号稀疏，且跨代/随机基准退化，故未采用。
- 即使使用多锚点，继续训练仍呈现非传递循环：1400 对 1300/1200/1100 分别 67.9%/59.2%/73.5%，但 1450 对 1350 为 44.9%、对 1400 约 50.3%，1500 对 1400 仅 34.9%，却又以 67.0% 胜过 1300、以 51.7% 追平 1200。因此“n+100 对 n 约 50%”只可作为收敛信号，不能单凭一对对局判断训练到头，更不能据此判断模型更平衡。
- 全 42 循环赛显示，1100 当时是最平衡的候选：英雄得分约 42.3%–60.8%，平局约 2.4%；1450/1500 虽然对随机基准可达 97.6%/94.5%，但循环赛中游侠约 75%–76%、战士约 14%–34%，英雄差距过大。该阶段“困难”继续保留 1100，不替换为后续实验检查点；后续若继续训练，必须同时跑 `sim/generation_eval.py`（三代基线）、全 42 循环赛、随机基准与英雄分布，再决定是否导出。

### 7.8 1500→1700 续训、密集矩阵与停训指标（2026-12-17）

- **续训**：`ppo-adaptive-v11` 从 `ppo-adaptive-v10/ckpt_1500.pt` 续训 100 次到 1600（锚点加入 1425、1500）；`ppo-adaptive-v12` 从 `v11/ckpt_1600.pt` 再续训 100 次到 1700（锚点加入 1575、1600）。其他参数保持 `lr=5e-5`、`entropy=0.025`、全 42 组合自适应权重、每 25 次保存。`sim/baselines/` 已补固化 1550/1600/1650/1700。
- **密集矩阵**：`sim/runs/stop-eval/matrix-1400-1700-v12/`（13 个检查点、78 对、每对 1600 局、固定种子 20261245、全 42 组合、平局 0.5 分；显著 = 得分率 95% CI 排除 50% 且胜负精确符号检验 p<0.05）：
  - 1400→1600 的每个 25 步相邻检查点都显著强于前一个。**1600 是当前矩阵的显著最强者（Condorcet winner）**：对 1575 得分 62.2%、对 1400 70.9%、对 1500 88.3%、对 1625 64.2%、对 1650 71.9%、对 1675 71.8%、对 1700 64.5%；maximin（最差对局得分）62.2%。
  - **1600 后立即回退**：1625/1650/1675/1700 对 1600 的得分率仅 35.8%/28.1%/28.2%/35.5%，全部显著落后。1700 是峰后分支的局部恢复（对 1500 76.3%、对 1100 68.0%），但仍显著输给 1600 和 1575（对 1575 45.8%），对 1400 为 52.3%（不显著）。
  - **非传递与峰值并存**：矩阵检出 8 个显著三循环，例如 `1400 > 1500 > 1425 > 1400`（65.3%/55.2%/55.9%）和 `1550 > 1675 > 1625 > 1550`（55.0%/57.4%/54.6%），强连通分量覆盖 1400–1550、1625–1675 等 11 个检查点；但 1600 对全部其他检查点显著获胜，没有顶层闭环。当前更准确的描述仍是“1600 峰值 → 明显回退 → 低层存在非传递循环”，而不是固定周期换策略。
  - **行动分布**：1600→1625 的相邻行动总变差距离 TV=0.239（格挡 37.1%→13.5%，攻击 28.4%→48.7%），其余相邻 0.026–0.149。存在一次明显策略切换，但不是每 100 轮固定切换；检查点只是连续更新的快照。
- **评估工具**：`sim/eval.py` 报告新增 `action_distribution` / `buy_distribution` 与英雄 `score`；新增 `sim/stop_eval.py`，其中 `matrix` 自动跑完整两两矩阵、检测显著三循环/强连通分量、顺序峰值/回退、maximin 与相邻行动 TV 距离，`gate` 自动跑质量门与三代/参考基线。
- **质量门校准**（`sim/stop_eval.py gate`；随机 2000 局，42 组合自对弈 2000 局，固定种子 20261246）：
  - 现行困难档 1100：对随机 95.3%、英雄得分极差 17.5pp、平局 2.9%、主导行动攻击 43.8%；
  - 1600：对随机 89.9%、英雄极差 34.2pp、平局 0.9%、主导行动格挡 36.0%（随机与英雄平衡均不通过）；
  - 1625/1650/1675/1700：对随机 96.0%/96.6%/96.3%/94.8% 均通过，但英雄极差 44.2/42.5/34.9/35.5pp 均不通过（平局 4.2%–8.5%）；
  - 因此该轮运行时“困难”继续保留 **1100**，不导出 1600/1700；1600 作为头对头峰值锚点，1575/1700 作为次强锚点保留在本地 runs；随后按 7.9 导出 1125。
- **停训指标（已写入 README，工具 `sim/stop_eval.py`）**：
  1. 每 25 次更新保存一个检查点；每 25 次跑一次 gate；每 100 次或出现新高时，对最近 6–8 个检查点跑一次完整两两矩阵（1600 局/对、固定种子、全 42 组合、平局 0.5 分）。
  2. “显著胜”统一为：得分率 95% CI 下限 > 50% 且胜负精确符号检验 p<0.05；“显著负”对称使用 CI 上限 < 50%。只有三个不同检查点同时满足 A>B、B>C、C>A 才记为三循环，同时报告强连通分量；不把单组 n+100 对 n 的 50% 当作循环或收敛证据。
  3. 导出质量门（全部满足才可替换运行时 hard）：对随机 ≥92%；42 组合自对弈英雄得分极差 ≤20pp；平局率 ≤15%；主导行动占比 ≤80%；且对替换前 hard 不显著落后。n-100/n-200/n-300 作为固定诊断基线保留，不单独决定停训。
  4. **回退停训**：连续 2 个 25 步 gate（至少间隔 50 次更新）显著输给当前峰值且未通过质量门 → 停止该分支并回滚，保留峰值与循环三方为锚点。
  5. **平台期停训**：连续 4 个 25 步 gate（100 次更新）没有新检查点显著超过当前峰值、且 maximin 最差对局得分没有提升 → 判为收敛/平台期并停止。出现三循环不自动停；若循环内 maximin 连续 4 门无提升，才按平台期停。
  6. 本轮按此规则：1625 与 1650 连续两个 25 步 gate 均显著输给 1600 且质量门失败，v12 分支在 1650 已触发回退停训；为确认轨迹补跑到 1700，结论不变。该轮当时保留 1100 为运行时 hard、1600 为头对头峰值锚点；后续导出更新见 7.9。

### 7.9 稳健续训与 1125 质量门候选（2026-12-17）

- **诊断**：1600 的头对头提升真实，但 42 组合自对弈英雄极差 34.2pp、对随机只有 89.9%，未过质量门；继续从 1600 出发用均匀 42 组合和 35% 随机对手训练到 1625/1650，英雄极差仍为 25.3/45.7pp，且对 1600 分别只得到 37.2%/29.3%。说明“只靠随机对手采样修英雄失衡”无法救回该策略盆地。
- **训练器改动**：`sim/train_ppo.py` 新增 `--random-prob`（默认 0.15，保持旧行为），可独立控制每局直接抽到随机策略对手的概率；均匀组合模式继续通过省略 `--adaptive-combos`、设置 `--combo-explore 0` 获得。
- **对照轨迹**：
  - `ppo-robust-v13`（1100 出发，lr=3e-5、random=0.35、seed=20261251）：1125 在种子 20261246 过门（对 1100 52.8%、随机 96.0%、英雄极差 10.5pp），但独立种子 20261288 的英雄极差为 21.3pp、未过门；1150 对 1100 升到 62.8% 却英雄极差 30.1pp。因此未导出。
  - `ppo-robust-v14`（1600 出发，lr=3e-5、random=0.35、seed=20261252）：1625/1650 均未过英雄极差门禁（25.3/45.7pp）且显著输给 1600，确认该起点不可取。
  - `ppo-robust-v15`（1125 出发，lr=1e-5、random=0.50、seed=20261301）：1140 英雄极差 21.3pp 未过门；1150 过门但对 1100 50.3% 无显著提升，未超过 v16。
  - `ppo-robust-v17`（1100 出发，lr=3e-5、random=0.50、seed=20261303）：1125 对 1100 55.6%、随机 97.2%，但英雄极差 20.6pp 略超门线，不导出。
  - **采用 `ppo-robust-v16/ckpt_1125.pt`**（1100 出发，lr=2e-5、entropy=0.02、random=0.50、均匀 42 组合、anchor-prob=0.4、seed=20261302、训练 25 次）：固定种子 20261246 的正式质量门（各基线 1600 局、随机 2000 局、自对弈 2000 局）对 1100 54.3%（p=0.00043）、随机 96.1%、英雄极差 13.5pp、平局 11.4%、主导攻击 53.3%；独立种子 20261288 对 1100 54.5%（p=0.00025）、随机 96.4%、英雄极差 16.3pp、平局 10.2%、主导攻击 52.8%，两个种子全部通过质量门。评估报告在 `sim/runs/stop-eval/gate-1125-v16/` 与 `validate-v16-1125/`。
- **导出与保留**：`sim/weights/hard.json` 已导出为 v16 1125（旧 1100 JSON 备份到 `sim/weights/archive/hard-1100.json`），checkpoint 固化到 `sim/baselines/ckpt_1125.pt` 并写入 `sim/baselines/index.json`；`tests/ai.test.mjs` 的 JS/Python 对拍基准已同步更新。1125 对 1600 仍明显落后（独立种子 17.8%），因此它应表述为“比 1100 更稳健、通过质量门的新 hard”，而不是头对头最强模型；1600 继续保留为峰值锚点。

### 7.10 反打教师、真人素材与统一入口（2026-12-18）

- **反打规则教师**：`sim/scripted_counter.py` 按用户观察模拟反打路线。前段不买装备，优先技能与格挡；第 10 回合后或对手较早残血时进入后段，祈福攒钱，950–1099 金优先等神装，800–949 金买板甲，再按残血对手选择巨斧/圣剑或泰坦/荆棘收尾，并遵守动作/购买掩码。
- **真人数据训练链**：`sim/human_data.py` 读取 `data/human-decisions.jsonl`，把旧记录中的购买掩码补到 10 维，并按每步 `state` 校正 220 治疗、穿隙（含每层攻击成长）和狂怒变更影响的 39 维特征。规则版本缺少最新穿隙 `20/3/3/6`、`triggersOnAnyBlock:true` 或狂怒 `multStep:0.04` 的旧样本权重 `0.35`，当前规则样本权重 `1.0`；行为克隆动作与购买辅助系数各 `0.35`，作为低权重人类偏好辅助，不把真人动作直接当作最优标签。
- **已有样本统计**：截至该轮训练，文件中有 11 场、198 个行动、31 个购买，全部是旧 240/旧特性规则下对 `research` 产生的记录；非法样本 0、跳过样本 0。
- **行为克隆**：`sim/runs/ppo-equipment-v25-counter-bc-from980/` 从 980 起步，规则教师示范行动占比为攻击 25.4%、技能 17.8%、祈福 12.2%、恢复 2.7%、格挡 41.8%。真人数据确实进入损失，但旧样本贪心行动命中率由 49.0% 降到 37.4%、购买命中率由 29.0% 降到 16.1%，购买 NLL 由 2.153 降到 0.747；不能宣称模型已学会真人打法。
- **PPO 结果**：`ppo-equipment-v26-counter-from-bc/ckpt_1080.pt` 对 980 的 1000 局得分 55.75%（95% CI 52.4%–58.6%），对随机 92.7%，对反打教师 82.2%，但已回退为开局买板甲、基本不再祈福买神装。随后 `ppo-equipment-v27-counter-refine/ckpt_1120.pt` 在独立留出种子 20263111 的 1600 局对 980 得分 **56.125%**（95% CI 53.62%–58.48%），对随机 92.6%，对反打教师 81.5%。
- **行为与结论**：1120 的行动占比是攻击 50.7%、技能 22.9%、祈福 4.1%、恢复 4.6%、格挡 17.8%；1600 局中未购买圣剑、巨斧、泰坦或荆棘，板甲约 0.994 件/局、布甲约 2.26 件/局。它提升了通用棋力，但没有保持用户设想的反打节奏，也没有通过英雄极差与装备多样性要求。因此仅导出为 `sim/weights/counter.json` 加入隐藏随机池，不替换 `hard.json`，不宣称反打训练成功。
- **统一入口**：页面删除简单/一般/困难/实验 980 按钮，只保留 `#btn-ai-game`“人机对战”；服务端忽略请求中的旧 `difficulty`，每次创建与重赛从实际权重池均匀抽取。对局进行中不公开型号，结束后历史记录保存 `aiModel` 并显示真实型号；所有统一人机对局都采集真人素材。打开复盘会先关闭结算遮罩，修复结算标识遮挡复盘页的问题；复盘面板与战报区使用视口剩余高度，AI 信息卡内突出显示模型编号；详细当前状态同步记录在 `HANDOFF_AI_TRAINING_LATEST.md`。

### 7.11 后台模型互搏与训练轨迹（2026-12-18）

- `selfplay.mjs` 在主服务内每 30 秒从 `easy/normal/hard/research/counter` 随机无放回抽两个不同模型，随机英雄与技能并用当前规则打一局；仅剩一个可用模型时才自对弈。推理直接复用 `ai.mjs`，规则与训练端共用 `game.mjs`，不创建房间、不写玩家历史。
- 每局向 `data/selfplay-decisions.jsonl.gz` 追加一个独立 gzip 成员，schema 为 `herobattle-selfplay-v1`。轨迹保留模型 id/update/权重指纹、逐回合 96 维观测、掩码、动作和购买、模型概率、随机探索混合后的行为概率、logits、价值、事件、最终状态和终局收益；没有玩家 token。
- `sim/selfplay_data.py` 读取拼接 gzip 成员并拆成标签、概率、胜负和模型统计张量。现有权重的动作判断产生于最新穿隙规则之前，因此这些是跨模型行为轨迹，适合行为克隆/离线辅助，不可直接把样本动作当作当前规则已验证的最优标签。
- 主服务默认开启，可用 `--no-selfplay` / `HEROBATTLE_SELFPLAY=0` 关闭，用 `--selfplay-interval` / `HEROBATTLE_SELFPLAY_INTERVAL_MS` 调整；`GET /api/selfplay` 返回运行状态与最近一局摘要。`createHeroServer()` 默认不启动计时器，测试不会后台落盘。

---

## 8. 踩坑与注意事项

- **不要在 PowerShell 里用中文 `node -e` 内联脚本**（引号/编码易炸）；复杂脚本用 write 工具写文件再跑。
- 文件 I/O 用 UTF-8；PowerShell 5.1 不支持 `&&`/`||`，用独立语句与 `$LASTEXITCODE` 检查。
- `game.mjs` 的冷却算法较特殊：使用技能时 `coolDown = 基础冷却 + num`（旧逻辑保留），之后回合末 -1；训练/评估若做数值核算按这个规则算，不要想当然按“固定冷却”。
- 特性边界语义（重构后已固定，勿随意改）：
  - 铁壁仅在**完全格挡普通普攻**（攻击威力严格低于格挡值）时 +1 层，格挡者正常反击；势均力敌和被击穿都不触发铁壁叠层或反击。
  - 圣骑士守护只在暴击**实际命中**（未完全格挡）后叠层；被完全格挡的暴击不叠层，但暴击减免在格挡判定前已生效。
  - 穿隙在对手选择格挡时触发（包括完全格挡与势均力敌，未格挡不触发），公式为 `溢出 + round(被格挡部分 × 触发前穿透率)`；初始穿透 20%，伤害结算后穿透 +3 个百分点且原始攻击力 +3，最多 6 层（穿透 38%，累计攻击 +18），满层后不再增长。格挡本身的完全格挡反击/势均力敌不反击/击穿不反击边界保持不变。
  - 奥术专注/圣疗的本次施法/治疗按**施法前已有层数**加成，之后再加层。
  - 狂怒按累计已损失生命叠永久层，每 10% 1 层、最多 20 层（每层暴击率 +2%、倍率 +0.08；20 层为 60% / 3.1×）；回血与加装不清层，血量为负/超量伤害仍按实际扣血量累计。
- 事件协议已变：不再有 `reflect` 字段；前端 `stage.js` 已适配 `counter` 与 `graze`，新客户端/工具按新事件字段解析。
- 通过 API 单边操作做测试时，对手 SSE 不在线会显示“断线…”，属正常现象（真实双人浏览器都有 SSE）。
- 训练环境 worker 的 `compact` 输出里 `obs` 是 `[2][39]`（不是 41）；如未来改特征维度，必须同步改 `FEATURE_NAMES`、Python 端和 JS 推理端。
- 小网络下训练瓶颈是 Node worker IPC，不是 PyTorch 前向；实测 CPU 明显快于 CUDA，脚本默认 `--device cpu`，不要因为 `torch.cuda.is_available()` 为真就切 GPU。
- 自博弈的历史快照会遗忘，曾出现跨阶段循环克制；新增训练阶段时保留永久锚点并做跨档/对旧模型评估，不能只看“对随机胜率”。
- 组合池能减少冷门构筑对胜率表的稀释，但单一策略自博弈仍可能出现格挡/治疗堆积、平局率飙升或非传递循环；评估至少同时看全 42 组合循环赛、对随机基准、以及 n-100/n-200/n-300 三代基线。低 KO 或高格挡本身不等于退化，但需要结合平局率、英雄分布和独立基准判断。
- 权重 JSON 是格式 `herobattle-policy-v1`：行动顺序、装备顺序、96 维特征顺序（兼容旧的 39/41 维按名投影）、网络层维度、`buy_mode`（sequence/single）与 `max_buys`、当前 5/10 输出头必须与规则一致。`export_weights.py` 与 `ai.mjs` 都会校验；`ai.mjs` 只会为“新增装备前”的旧权重按装备名补齐缺失行，并把新装备初始设为不购买；改了特征或旧装备顺序后，仍必须重新训练/导出。
- `sim/weights/*.json` 是运行时必需文件，不可加入忽略规则；被忽略的是 `sim/runs/`、`sim/weights/*.pt`、`__pycache__/` 和 `*.pyc`。权重文件缺失时服务端会告警并走合法随机降级，因此“能开局”不等于“AI 正常”，排障时先看启动日志和 `tests/ai.test.mjs`。
- 人机房的特殊流程：创建即 `selecting`、AI 占 1 号座位、玩家确认后 AI 随机选将并自动开战、玩家行动触发 AI 同步决策与购买、重赛免投票、离开即删房。修改房间逻辑时不要把这些行为套到双人房上。
- 不提交/推送 Git，除非用户明确要求；推送必须带 `-c http.proxy=http://127.0.0.1:7897 -c https.proxy=http://127.0.0.1:7897`。
- 游戏运行时的零第三方依赖约束不变：AI 推理只能用纯 JS/Canvas/内置模块，不能引入 npm 包或让浏览器依赖 Python。

---

## 9. 关键文件索引

- 规则与数据：`D:\HeroBattle\game.mjs`
- 服务与房间/存档：`D:\HeroBattle\server.mjs`、`D:\HeroBattle\store.mjs`
- 人机推理：`D:\HeroBattle\ai.mjs`
- 前端：`D:\HeroBattle\public\{index.html,app.js,stage.js,style.css,heroes.js}`
- 训练环境与脚本：`D:\HeroBattle\sim\{hb-env.mjs,bridge.py,ppo_model.py,train_ppo.py,eval.py,generation_eval.py,stop_eval.py,export_weights.py}`
- 运行时权重：`D:\HeroBattle\sim\weights\{easy,normal,hard}.json`
- 测试：`D:\HeroBattle\tests\{game,server,history,hb-env,ai,ai-server}.test.mjs`
- 文档：`D:\HeroBattle\README.md`、`D:\HeroBattle\HANDOFF.md`
- 训练产物：`D:\HeroBattle\sim\runs\`（本地 checkpoint，已被 Git 忽略，不随仓库分发）
