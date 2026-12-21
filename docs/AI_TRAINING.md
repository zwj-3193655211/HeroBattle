# HeroBattle AI 训练文档

本文档汇总离线训练 / 评估 / 权重池相关的全部知识：体系结构、当前随机池、纳池规则、常用命令、训练历程、复盘结论与未验证项。
运行时游戏不需要 Python，只有训练 / 评估才用到 `sim/` 工具链。

相关文档：

- [DEVELOPMENT.md](DEVELOPMENT.md)：环境、模块职责地图、已冻结规则数值、HTTP 接口、`hb-env` 协议。
- [QUICK_TRAIN.md](QUICK_TRAIN.md)：一键训练（`sim/quick_train.py`）面向新人的完整交互步骤、报告解读与 FAQ。
- 早期逐日实验记录与原始数据已从仓库移除，如需要可查 git 历史（旧 `HANDOFF*.md`、`RETRO_RL_PRACTICE.md`）。

> 权威来源：规则以 `game.mjs` 为准；当前池成员以 `sim/weights/pool/manifest.json` 为准。本文件中的数字是记录时的结论，改规则或换池后以 manifest 与最新评估为准。

---

## 1. 体系总览

| 环节 | 做法 | 代码 |
|---|---|---|
| 训练环境 | 直接 `import` `game.mjs`（规则单一来源）；双方同时选动作、同时结算；learner 固定 0 号座位；**无塑形奖励**：胜 +1 / 负 −1 / 平 0，零和 | `sim/hb-env.mjs` |
| 观测 | **96 维**（`96d-history-multibuy-v1`）：原 41 维 + 双方行动 / 购买 / 技能历史 54 维 + 购买序列槽位 1 维；5 动作掩码 + 10 购买掩码（9 件装备 + 停止） | `sim/hb-env.mjs`、`sim/observation_schema.py` |
| 动作 / 购买 | 5 个行动（攻击 / 技能 / 祈福 / 恢复 / 格挡）；购买头按序列最多生成 4 个 token（0=停止），每槽位按剩余金币收紧掩码后重新前向 | `sim/multibuy.py`、`sim/ppo_model.py` |
| 网络 | 普通 PPO：96→128→128（Actor-Critic，动作 5 / 购买 10 / 价值 1，约 2.4 万参数）；MoE：共享 256×256 主干 + 每英雄 32 宽专家头，按 `self_trait_<id>` one-hot 硬路由，合并成一份权重覆盖 7 英雄 | `sim/ppo_model.py`、`sim/moe_model.py`、`sim/merge_moe_experts.py` |
| 训练器 | PPO 自博弈 / 历史锚点联赛 / 42 组合池 / 专精（`--specialist-hero`）/ MoE（`--moe`、`--moe-freeze-trunk`）/ `--target-games` | `sim/train_ppo.py` |
| 正则 | `value_loss` 系数 0.5；熵奖励 `−0.01 × entropy`；可选锚点 KL 惩罚 `policy_kl`（用过 0.1 / 0.2 / 0.05）；梯度范数裁剪 0.5、PPO clip 0.2。这些是优化约束，**不是**环境奖励 | `sim/train_ppo.py` |
| 对手池 | 规则对手 25%～35%（防止对规则遗忘，缺失会出现灾难性遗忘）+ 随机 5%～10%（保持泛化）+ 其余专精 / 通用模型 | `sim/train_ppo.py --anchors/--anchor-prob/--random-prob/--berserker-rule-prob` |
| 训练期引导 | 动作奖励强化（动作成功时额外加训练奖励）与动作预期训练（PPO loss 追加 `coef × (平均动作概率 − 目标)²`）；**只改训练期信号，不改规则** | `sim/action_shaping.py` |
| 评估 | 固定种子 + Wilson 95% CI、行动 / 购买分布；`--combos` 全 42 组合；规则基线 `berserker-rule`；镜像对决与新旧自我对决 | `sim/eval.py`、`sim/quick_train.py` |
| 选型 / 导出 | checkpoint → 纯 JSON 权重 `herobattle-policy-v1`（校验特征 / 动作 / 装备顺序、`buy_mode`、`max_buys`）；写入 `manifest.json` | `sim/export_weights.py`、`sim/select_pool.py`、`sim/select_specialists.py` |
| 真人与互搏素材 | 每次人机对局写 `data/human-decisions.jsonl`（96 维、掩码、行动 / 购买、AI 概率、规则版本、逐回合、终局）；后台互搏每 30 秒一局写 `data/selfplay-decisions.jsonl.gz` | `store.mjs`、`selfplay.mjs`、`sim/human_data.py`、`sim/selfplay_data.py` |

**训练环境通信**：Python 通过 `sim/bridge.py` 拉起常驻 `node sim/hb-env.mjs --worker`，JSON 行协议（`meta/reset/step/vec_reset/vec_step/close`）。
小网络下瓶颈是 Node worker IPC：**CPU 明显快于 CUDA**（实测 256×256 一次更新 CPU ~1.0 秒、CUDA ~4.7 秒），脚本默认 `--device cpu`，不要因为 `torch.cuda.is_available()` 为真就切 GPU。

**权重格式与兼容**：旧 39 / 41 维单购买权重按特征名投影仍可加载（`adapt_checkpoint_to_features` / `ai.mjs`），旧 `sim/weights/{easy,normal,hard,research,counter,tactician}.json` 仅作兼容保留；当前池内权重全部是 96 维 + 序列多购买。

---

## 2. 当前随机池（以 `sim/weights/pool/manifest.json` 为准）

运行时统一入口（「人机对战」）与后台互搏共用同一随机池，每次开局 / 重赛等概率抽取，进行中隐藏身份，结束后历史与复盘显示真实型号：

- **通用模型**（`manifest.models`，4 个槽位 = 3 个系列各 1 个保底 + 1 个浮动 / 末位淘汰位；共 4 个）：

| 系列 | 模型 id | 说明 |
|---|---|---|
| `moe` | `moe-v14-u290` | MoE 全英雄：共享 256×256 主干 + 每英雄 32 宽专家头，一个权重覆盖 7 英雄 |
| `research` | `research-v3-u431` | 128×128 普通网络 |
| `tactician` | `tactician-v33-u1402` | 128×128 普通网络（浮动位） |
| `tactician` | `tactician-v33-u1447` | 128×128 普通网络（浮动位） |

- **英雄专精**（`manifest.specialists`，每位英雄 1 个专精槽，固定绑定英雄、技能随机；共 7 个）：

| 英雄 | 模型 id | `real_score`（旧口径，仅参考） |
|---|---|---|
| 游侠 | `specialist-ranger-v8-u1760` | 0.6065 |
| 法师 | `specialist-mage-v8-u2500` | 0.7623 |
| 狂战士 | `specialist-berserker-v8-u1840` | 0.8089 |
| 牧师 | `specialist-priest-v8-u2560` | 0.5825 |
| 刺客 | `specialist-assassin-v8-u2380` | 0.7263 |
| 战士 | `specialist-warrior-v8-u3680` | 0.8231 |
| 圣骑士 | `specialist-paladin-v8-u1634` | （一键训练新产物，无评分） |

- **内置规则模型**：`berserker-rule`（固定狂战士 + 沐浴神光，首回合买巨斧 + 铁甲，技能就绪必放，冷却时按持久化祈福概率在祈福 / 普攻间抽取；无权重文件，不进 `manifest`，由 `ai.mjs` 追加）。

当前共 **12 个策略（11 个训练模型 + 1 个规则模型）**，另有 61 条退役记录在 `manifest.retired`、旧权重文件在 `sim/weights/pool/_retired/`。

**规则版本提示**：`manifest.rule_version = 2026-12-20-final`。`rule_note` 记录了 2026-12-20 最终补强（暴击 30%、英雄补强、狂战士削弱、冷却上限 5、匕首 120 / 长剑 26）与 2026-12-21 微调（泰坦之心 +2400；铁壁叠层改为 3 层每层 +10 格挡值 / 每层格挡反击 +15%；圣骑士庇佑改为下一次行动必定「效果超群」×1.5）。
`manifest.models_note` 注明：2026-12-21 铁壁 / 庇佑规则微调后旧权重**未强制重训、按新规则直接结算**（观测维度与字段未变，仍可加载）；圣骑士专精 `v8-u1634` 是新规则下的一键训练产物。需要按新规则精确对位时用 `sim/quick_train.py` 续训 / 重训即可，训练环境自动跟随 `game.mjs`。

---

## 3. 纳池规则（`sim/quick_train.py`）

一键训练结束后询问是否纳入随机池；输入 `y` 后再问新模型名（默认沿用原基础名；输入基础名如 `tactician-v33` 生成 `tactician-v33-u<新update>`；输入带 `-u<数字>` 后缀的完整 id 按原样使用）。命令行为 `--rename <基础名>` / `--new-id <完整id>`。

- **专精模型**：只替换**同英雄**的旧专精（同英雄多余副本一并移入 `_retired/`，每位英雄只保留 1 个专精槽），不会挤掉其他英雄或通用模型。
- **通用模型**：共 `GENERAL_SLOT_LIMIT = 4` 个槽位 = 3 个系列（`moe` / `tactician` / `research`，缺省取 id 家族前缀）各 1 个保底 + 1 个浮动位。
  - 入池后通用 ≤ 4 个时不淘汰（直接 +1 占槽）。
  - 满 4 槽再纳新通用时先打**满槽资格赛**：守擂模型从「可被替换的旧通用模型」里选——不要求同系列（有多余副本的浮动位模型，或与新模型同系列的旧模型；系列唯一模型受保护）；按强度分 `pool_strength` 从弱到强、无评分排最后，默认取最弱末位，交互可自选或 `--qualifier-opponent <id>` 指定。
  - 资格赛：新模型先导出并校验权重，再与守擂模型对打 `--qualifier-games` 局（默认 1000，`0` 关闭，`--retire` 显式指定替换时跳过），温度 1.0、`--combos --combo-explore 0.2`，原始结果写 `run_dir/qualifier.json`。
  - 判定：新模型得分率（胜 1 平 0.5）**严格 > 0.5** 才胜出占槽；落败则新权重归档 `pool/_retired/`、manifest 不变（只追加一条落败记录 `promotion.promoted=False`），检查点与报告仍在 `sim/runs/quick-*/`。
  - 任何系列始终至少保留 1 个模型（通用按 family、专精按英雄）；各系列都只剩 1 个时不淘汰，池子可超过 4 通用 / 12 策略。
- **强度分 `pool_strength`**：专精取 manifest `real_score`；通用取 `sim/runs/pool-selection/multibuy-eval/summary.json` 的 `combined`。
- **落地流程**：导出权重到 `sim/weights/pool/<new_id>.json`（温度 1.0）→ 校验 `ai.mjs` 可加载 → 更新 `manifest.json` → 被替换的旧权重移入 `pool/_retired/`，manifest 备份保存在本次运行目录；**重启游戏服务后新池生效**。
- `--retire <id>` 显式指定替换对象时跳过资格赛，且必须合规：专精只能替换同英雄专精；通用只能替换通用模型且替换后其系列仍至少留 1 个。

---

## 4. 常用命令

以下 `python` 指本机训练环境 `D:\mycuda\envs\mycuda\python.exe`（换机器可用 `HEROBATTLE_PYTHON` 指定）。

```powershell
# 一键训练（交互；也可双击 quick-train.cmd）
python sim/quick_train.py

# 一键训练非交互示例：主角、全部陪练、不纳池
python sim/quick_train.py --protagonist tactician-v33-u1447 --sparring all --games 2000 --eval-games 200 --no-promote --yes

# 动作强化 / 动作预期（仅训练期，不改规则；写法「动作,数值」，多动作分号分隔）
python sim/quick_train.py --protagonist latest --sparring all --action-bonus "heal,0.04;pray,0.03" --action-target "3,5%;4,3%"

# 指定专精陪练（训练环境里按各自专精英雄出场）
python sim/quick_train.py --protagonist 2 --sparring specialist-warrior-v8-u3680,specialist-paladin-v8-u1634 --games 2000 --no-promote --yes

# 纳池并改名（建议先用 --dry-run 看训练计划）
python sim/quick_train.py --protagonist 2 --sparring all --games 2000 --promote --yes --rename tactician-v33

# 自博弈基础训练 / 带历史锚点的联赛精修
python sim/train_ppo.py --updates 400 --envs 64 --horizon 2048 --out sim/runs/ppo-selfplay
python sim/train_ppo.py --resume sim/runs/ppo-selfplay/ckpt_0400.pt --anchors sim/runs/ppo-selfplay/ckpt_0200.pt --anchor-prob 0.65 --updates 160 --out sim/runs/ppo-league

# 全 42 组合自适应续训（7 英雄 × 6 技能）
python sim/train_ppo.py --resume sim/runs/ppo-combo-v3/ckpt_1100.pt --anchors sim/runs/ppo-combo-v3/ckpt_1000.pt --anchor-prob 0.4 --updates 100 --combos sim/combos.json --combo-explore 0.1 --adaptive-combos --combo-update-every 10 --combo-floor 0.35 --out sim/runs/ppo-adaptive-v7

# 固定种子评估（Wilson 95% CI；--combos 按组合池选将）
python sim/eval.py --model sim/runs/ppo-combo-v3/ckpt_1100.pt --opponent random --games 2000 --combos sim/combos.json

# 代际基线评估（对 n-100 / n-200 / n-300 固定基线）
python sim/generation_eval.py --model sim/runs/ppo-adaptive-v10/ckpt_1500.pt --games 1600

# 密集检查点矩阵：显著三循环、峰谷回退、maximin、行动分布
python sim/stop_eval.py matrix --checkpoints <ckpt_a> <ckpt_b> <ckpt_c> --games 1600 --jobs 4 --out-dir sim/runs/stop-eval/matrix-demo

# 候选质量门：对随机、历史基线、参考峰值与 42 组合自对弈
python sim/stop_eval.py gate --candidate <ckpt> --baselines <ckpt1> <ckpt2> --reference <ckpt_ref> --games 1600 --random-games 2000 --self-games 2000 --jobs 5

# 导出内部对手权重（herobattle-policy-v1）
python sim/export_weights.py --checkpoint <ckpt> --out sim/weights/counter.json --id counter --label counter --temperature 1.0
```

**一键训练参数速查**：`--games` 训练局数（默认 2000，约 15 次 PPO 更新、CPU 约 30～45 秒）、`--eval-games` 每项评估局数（默认 200）、`--rule-eval-games` 狂战士规则基线局数（默认同 `--eval-games`，0 关闭）、`--retire <id>`、`--qualifier-games`（默认 1000，0 关闭）、`--qualifier-opponent <id>`、`--new-id` / `--rename`、`--device cpu|cuda|auto`、`--action-bonus` / `--action-target` / `--action-target-coef`、`--protagonist latest`（或 `latest2` / `latest#2`）、`--dry-run`、`--yes`。

**评估口径提醒**：

- `sim/eval.py` 报告均带 Wilson 95% CI：1000 局半宽约 ±3.1pp、3000 局约 ±0.5pp——**相邻名次差小于 CI 时不能当真实差距读**。
- 自博弈非传递：单看一条基线或单个对手容易被循环克制误导；选型至少同时看全 42 组合循环赛、对随机基准、对池联赛。
- 历史 `sim/stop_eval.py` 质量门门槛（对随机 ≥92%、自战英雄极差 ≤20pp、平局率 ≤15%、主导行动 ≤80%、对旧 hard 不显著落后）是历史训练阶段口径，**不是**当前统一入口的玩家档位规则；其中 `hero_spread` 取自自博弈，对专精 / MoE 系统性误判（见 §6.1）。
- 固定代际基线保存在 `sim/baselines/ckpt_*.pt`（来源见 `sim/baselines/index.json`）。
- `sim/combos.json` 覆盖 7 英雄 × 6 技能共 42 种组合，每个英雄等概率出场。

---

## 5. 一键训练要点（详见 [QUICK_TRAIN.md](QUICK_TRAIN.md)）

一句话流程：**选一个主角模型 → 选几个冻结陪练 → 训练 2000 局 → 看报告 → 决定是否纳池**。不修改游戏规则，不纳池不影响线上游戏。

1. **主角模型**：随机池编号 / 模型 id / 任意 checkpoint 路径 / `latest[N]`（自动识别 MoE、专精英雄与网络宽度）。非池内路径从同目录 `run_config.json` 的 `args.resume` 或 `report.json` 追溯原模型的 base_id / label / family。
2. **冻结陪练**：从随机池其他模型中多选（编号列表、范围、模型 id、`all`，直接回车=除主角外全部）；每局只在所选陪练中均匀抽取，陪练权重冻结、只有主角更新；专精陪练自动以对应英雄出场（`--anchor-heroes`）。
3. **动作强化（可选，仅训练期）**：
   - `1. 动作奖励强化`：`--action-bonus`，主角**成功**执行所选动作时额外加训练奖励（`attack`=非完全格挡/平手/反击且实际伤害 >0；`skill`=伤害或治疗 >0；`pray`/`heal`=`success=true`；`block`=选了格挡且对手普攻落在自己身上）。
   - `2. 动作预期训练`：`--action-target` + `--action-target-coef`，在 PPO loss 里追加 `coef × (可用回合平均动作概率 − 目标)²`，目标支持 `0.05` / `5%`。
   - 写法：`动作,数值` 成对、多动作分号分隔（`3,0.03;4,0.04`、`pray,5%;heal,3%`、`all,0.02`），动作可写编号 1-5 / 英文 / 中文；旧的 `--pray-bonus` / `--pray-target` 仅作兼容。
4. **报告**：`sim/runs/quick-<名称>-<时间>/` 下产出 `ckpt_<update>.pt` / `latest.pt` / `report.md` / `report.json` / `eval/*.json`，含：对阵每个陪练胜率（Wilson 95% CI、得分率）、固定 `berserker-rule` 基线胜率、镜像对决（新 vs 新，应接近 50%）、新旧自我对决（新 vs 训练前自己，应 > 50%）、汇总各出招概率与装备购买倾向（`件/总局数` 及每局约几件 / 约每几局 1 件）、动作强化配置。
5. **循环菜单**：训练与纳池询问结束后不退出，可选「以上次新检查点沿用设置再训一轮（默认）/ 重新选择 / 查看报告 / 退出」。未纳池的检查点始终保留在 `sim/runs/`，下次可用 `--protagonist latest` 或路径继续。
6. **注意**：训练报告应同时看对陪练胜率、镜像对决与新旧自我对决，不要只看单一动作概率；`--teacher-prob` 的祈福教师只是把陪练换成祈福规则脚本，不直接提高主角祈福概率（默认关闭）。

---

## 6. 训练历程（压缩时间线）

完整逐日记录见 git 历史；下面只保留形成当前格局的关键节点。

| 日期 | 发生了什么 |
|---|---|
| 12-15 ～ 12-16 | 游戏从 Python 终端版重构为 Node.js 局域网网页联机版；加入像素舞台、战绩、复盘、排行榜。 |
| 12-17 | 规则重做：穿隙重做（任意格挡触发、初始 20%、每层 +3pp 且 +3 攻、最多 6 层）；装备体系重做（命运圣剑 / 巨斧 / 板甲 / 两件 1100 神装）；建立 `stop_eval`（矩阵 / 质量门）、`generation_eval`（三代基线）、`sim/baselines/`；首次写下停训指标；密集矩阵检出 8 个显著三循环。 |
| 12-18 | 沐浴神光 240→220；狂怒每层暴击倍率 0.05→0.08（后又改）；守护改为 4 层每层 −0.25 并加「庇佑」；新增 `berserker-rule`、圣骑士反制规则、真人素材与反打教师；观测 39→41 维（追加双方技能是否可用）；首轮 7 英雄专精入池；精英模型池（0.5×对规则 + 0.5×对随机，未过门扣 0.05，取前 6）。 |
| 12-19 | 决胜回合 **22→30**，AI 第 29–30 回合禁祈福（训练 / 线上同掩码）；全池按 30 回合重训；MoE 四轮实验（v1 联合 → v2 续训 → v3/v4 逐专家冻主干 → 合并）并入池；256×256 tactician 定向续训；池式训练（对手是「一片随机池」）；7×7 英雄对位诊断（战士最弱、狂战士 / 刺客最强）；最终形成 12 个内部对手的池。 |
| 12-20 | 规则最终补强：基础暴击 20%→30%；战士攻击 70→80、铁壁每层反击 +5%；圣骑士攻击 80→85、完全格挡且对方触发暴击也叠守护；法师新增技能暴击；狂战士狂怒每层暴击倍率 →0.04；技能冷却上限 5；匕首 130→120、长剑 24→26；装备性价比改用「属性 ÷ 价格」主口径；7 专精按最终规则重训（v5）；观测升级 41→**96 维**（行动 / 购买 / 技能历史 + 购买序列槽位）；购买头改序列多购买（最多 4 件 / 回合）；4 个通用模型与 7 个专精全部按 96 维重新续训（MoE v14、tactician v31/v32、research v3；专精 v5→v8 各 +300 轮）；泰坦之心 +3000→+2400。 |
| 12-21 | 新增一键训练 `sim/quick_train.py`（主角 + 冻结陪练 → 动作强化 → 目标局数 → 评估报告 → 循环菜单）；纳池改为「同系列迭代」（专精同英雄 1 槽；通用 4 槽 = 3 系列保底 + 1 浮动位）；满 4 槽加**满槽资格赛**；评估固定加入 `berserker-rule` 基线；铁壁叠层重做（3 层 / 每层 +10 格挡值 / 每层格挡反击 +15%）与圣骑士庇佑改为下一次行动必定「效果超群」（`SUPER_EFFECTIVE_MULT = 1.5`）；多次一键训练 / 资格赛迭代后得到当前池（4 通用 + 7 专精 + `berserker-rule`）。 |

---

## 7. 复盘结论与经验（保留自实践复盘）

> 复盘定调（用户）：**这是一次方法论层面没有收敛的强化学习实践**。代码能跑、模型能训、服务能起、测试全绿，但投入了多轮训练、多个模型家族和多轮数值改动后，仍在同一个圈里换版本，没有建立「规则平衡 → 设指标 → 训练 → 停训」的稳定闭环。下面保留仍然有效的结论，避免重踩。

### 7.1 三条失败归因

1. **流程层：平衡性没定就启动多轮训练。** 规则数值在训练中改了 10+ 次（22→30 回合、暴击 20→30%、狂怒 0.08→0.04、冷却上限 5、匕首 130→120、长剑 24→26、英雄补强、铁壁 / 庇佑微调……）；每改一次，旧权重、评估缓存和「最强模型」结论作废一次，只能整池重训，训练一直在追移动的靶子。当前池里仍有按旧规则训练、仅按新规则直接结算的权重。
2. **指标层：停训标准太单一。** 最初用 `n` 打 `n-100 / n-200 / n-300` 约为 50% 当停训标准。它只是相对指标，不衡量绝对强度、英雄平衡与行为健康；自博弈又是非传递的，模型容易从一个极端摆到另一个极端：

   | 极端形态 | 数据 |
   |---|---|
   | 纯进攻（不祈福、不格挡） | `ppo-scratch-v2` u25：对随机 98.8%，攻击 72.2% / 技能 25.0% / 恢复 2.8% / 祈福 **0%** / 格挡 **0%**，只买布甲铁甲 |
   | 治疗拖回合 | `tactician v13/v14` 恢复占比升到 **78%**、攻击降到 5.8%，自博弈英雄极差 **87.9pp**（战士 6.5%、牧师 94.4%） |
   | 格挡拖回合 | `tactician v16 u600`：对规则 94.2% / 对随机 88.7% / 英雄极差 46.6pp / 格挡 **48.6%** |
   | 30 回合打满比血 | `balance_check` 3528 局里 **3521 局打满 30 回合**（KO 仅 6、平局 1）；heal 39.9% / attack 27.8% / skill 17.7% / block 13.1% / pray 1.5%；只买布甲 68% + 板甲 31%，**一件武器都不买** |
   | 高平局 | 纯 1100 锚点自博弈 1200 循环赛平局 **42%** |
   | 只克制单一对手 | `tactician v13/v14` 对规则 84.6%→91.9%，但打法退化成恢复流；`v21` 续训翻过 MoE v6 后变成只克制 v6 的专精 |

   另外「对规则 / 对随机 90%+」口径会饱和：池式训练第二轮普遍 0.95～0.97，却都没有超过各自起点；bot 口径 0.94～0.96 后相邻名次差小于 CI，**掉 1～2 个点多半是抽样噪声，不是退化**。980 一例更典型：三代基线 50.8% / 52.2% / 51.1%，但自博弈英雄极差 50.8%，并未通过质量门。

3. **认知层：这个游戏的内核是石头剪刀布变体。** 7 英雄特性 + 6 技能 + 9 装备构成非传递克制循环，没有单一策略能对所有对手保持碾压。**真实对打 60%～70% 就已是正常区间**（对随机 ~70% 已很好）；追「对随机 / 规则 90%+」并掉一点就调参，只会过拟合单一规则对手、让策略极端化。

### 7.2 各方向的实测结论

- **奖励**：终局 ±1/0 零和、无塑形是工程上正确的起点（不教模型钻漏洞），但 30 回合 + 血量比例判定下，「治疗 + 护甲拖满比血」是 ±1 下的局部最优；规则不限制它，模型就会稳定收敛过去。纯 PPO 也不会主动探索需要多回合兑现的祈福路线（祈福 0%），只能靠教师 / 行为克隆 / 对手池补，而低权重 BC 又会被主奖励覆盖。**要堵拖延用规则（回合上限、禁祈福、判定口径），不要用奖励塑形硬拽路线。**
- **MoE**：工程路线成功——一份约 1.4 MB 权重同时服务 7 英雄；共享 256×256 主干 + 每英雄 32 宽专家头（硬路由来自观测里的 `self_trait_<id>` one-hot，无额外输入）；逐专家冻结主干训练让专家质量追平独立专精（v4 逐英雄均值 0.968 vs 7 专精 0.976）；v11 合并后对规则 0.845 / 对随机 0.950 / 综合 0.8975，池联赛 0.8528。但同样受规则变动与停训指标摆布，且「自战英雄极差」门对它是口径误判（MoE v2：自战 0.508 vs 对规则逐英雄 0.061，同一道门对法师专精也给 0.4953 不过）。遗留取舍：战士专家略弱于独立专精；对位里 99%～100% 只放普攻的「笨」行为在真人对局中可观察到（JS 与 Python 重放一致，不是运行时 bug）。
- **专精**：固定英雄后每个英雄都能训出能打的策略；旧专精对通用均值 0.3966 偏弱 → weak3 补训后均值 0.7247（+32.8pp，7/7 变强）落在正常区间。但专精没让游戏变平衡：补强前 7×7 里狂战士 84%～97% 通吃、战士只赢法师；补强后 v5 的 `rr` 仍分层 0.18～0.79。训练量与最终强度反向相关（战士训 4200 次最弱、狂战士训 1200 次最强）、各专精对通用模型都在 0.85～0.95、差距只在英雄对位出现 → **英雄强弱来自机制本身，不是「没训到位」**。最终 v5 排名（弱→强，`real = 0.5×rr + 0.5×gen`）：战士 0.56 < 圣骑士 0.60 < 游侠 0.64 ≈ 牧师 0.64 < 法师 0.80 < 刺客 0.82 ≈ 狂战士 0.83。
- **规则 / 装备性价比**：主口径「属性 ÷ 价格」，换算 **1 点攻击 ≈ 8.23 点生命**（对手全格挡时只剩 0.48）；长剑 26 攻的性价比（0.0867 攻 / 金）已超过匕首（0.0833）成为攻击装第一，生命装因血量比例判定占优。改价格会改购买掩码（`gold >= price`）→ 必须重训；改攻击力不改掩码 → 理论可不重训（当时为口径一致仍随 v5 重训）。仿真「每千金币得分」量的是翻盘成功率，不能当性价比主表。
- **加参数（256×256 tactician）**：参数量不是瓶颈——128×128 的 research 与 256×256 的 tactician 对规则都能拉到 90%～95%；tactician 掉出池子是规则混训把策略带偏（恢复 50%～78% 或格挡流 48.6%）。v27（256×256，综合 0.8865，联赛 0.7408）仍低于 MoE v11（0.8975 / 0.8528）。在规则未冻结、指标单一的前提下，加参数只是多了一个「过拟合单一规则对手」的载体。

### 7.3 如果重来：建议顺序

1. **先冻结规则**：数值定稿并打 `rule_version`，训练期间不改；要改就整体作废重来，不混用两套口径的权重。
2. **先做机制平衡再训模型**：用规则对打 / 随机基线 / 7×7 纯规则或弱模型对位确认「石头剪刀布」成立，英雄差距在可接受范围（如不出现 90%+ 通吃）。
3. **停训指标至少四维**：相对进步（n vs n-100 / 矩阵）+ 绝对强度（对随机 / 对池）+ 平衡（英雄极差 / 7×7）+ 行为健康（行动分布、平局率、购买分布）；给足样本量与 CI，**小于 CI 的波动不叫掉胜率，不调参**。
4. **接受石头剪刀布的天花板**：对随机 70% 左右即良好；对某规则模型 90%+ 可能是过拟合反制，要用「对随机 / 对池不退化」交叉验证。
5. **对手用池不用单一强敌**：规则对手留 20%～35%、随机 5%～10%；每次选型看池联赛。
6. **奖励保持 ±1/0 零和**，用规则堵拖延；需要教师 / BC 时先确认主奖励不会覆盖它。
7. **MoE / 专精 / 大参数按需选**：要一份权重兼顾英雄用 MoE（逐专家冻主干再合并）；要固定英雄强度用专精；加参数只在规则与指标稳定后才有意义。

---

## 8. 未验证项 / 已知缺口

- **决斗盲局**（隐藏对手当前数值）没有训练环境与评估；当前权重都是全信息对局训练的。
- **质量门自战 `hero_spread` 口径未修改**：对专精 / MoE 是系统性误判，但未正式替换成「对规则 / 对池极差」。
- **纯规则 7×7 英雄平衡未重测**：7×7 对位是「专精模型 vs 专精模型」，不等于纯规则下的英雄平衡；最终补强后没有重新跑纯规则 7×7。
- **规则微调后的权重口径**：2026-12-21 铁壁 / 庇佑微调后未全池重训，池里混有按新规则直接结算的旧权重（`manifest.rule_note` / `models_note` 已注明）。
- **训练产物只在本地**：`sim/runs/` 被 `.gitignore` 忽略，checkpoint 与评估报告只在本机磁盘；仓库可复现的是 `game.mjs` 与 `sim/` 下的通用工具链与当前池权重 JSON。
- **旧训练脚本 / 实验配置**（`sim/runs/*.py`、`sim/coevolution-*.json` 等）为历史实验档，不属于当前主流程。
