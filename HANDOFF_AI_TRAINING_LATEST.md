# AI 训练交接

更新日期为 2026-12-21。完整实验轨迹和早期结果见 [HANDOFF_SCRATCH_TRAINING.md](D:/HeroBattle/HANDOFF_SCRATCH_TRAINING.md)；实践复盘（失败归因、停训指标、奖励设计、MoE / 专精 / 规则 / 256×256 探索）见 [RETRO_RL_PRACTICE.md](D:/HeroBattle/RETRO_RL_PRACTICE.md)。

## 2026-12-21 铁壁叠层重做 + 圣骑士「庇佑」改为必定「效果超群」

- **战士「铁壁」**（`TRAIT_PARAMS.ironwall`）：`stepBlock 5 → 10`、`counterDamageStep 0.05 → 0.15`、`maxStacks 11 → 3`（移除 `maxBlock`，上限由层数推导）。格挡值 245 起，每次完全格挡 +1 层、每层 +10（255 / 265 / 275），最多 3 层；每层使自己的格挡反击伤害 +15%（满层 +45%）。势均力敌 / 被击穿仍不叠层、不反击。
- **圣骑士「守护」庇佑**：由「下一次普攻/反击必定暴击」改为「**下一次行动必定「效果超群」**」。新增导出常量 `SUPER_EFFECTIVE_MULT = 1.5`；`TRAIT_PARAMS.guard.blessingGuaranteedCrit → blessingGuaranteedSuper`。`getCritProfile()` 不再因庇佑返回 `chance: 1`（庇佑与暴击判定解耦，庇佑者仍按自身 30% 暴击率掷骰）。
  - 生效范围：普攻 / 格挡反击、伤害技能、治疗技能、恢复、祈福；每次成功产生收益即消耗庇佑（`consumeBlessing`：回合开始启用 `guardBlessingActive`，沿用「同回合新获得的庇佑不强化本回合已选动作」机制）。
  - 数值：普攻/反击/伤害技能 ×1.5（**可与暴击叠加**：先结算暴击倍率（仍受守护减免），再 ×1.5，如 64 ×1.5×1.5 = 144）；治疗技能 220 → 330；恢复 250 → 375；祈福金币 100 → 150、攻击 +10 → +15、生命 +150 → +225。
  - 口径：被打断的祈福 / 恢复不消耗庇佑；选择格挡但没有触发反击（势均力敌 / 被击穿 / 对手没用普攻）也不消耗，庇佑跨回合保留。治疗技能无论来自法师暴击还是圣骑士庇佑都只按 ×1.5 结算一次，且不触发守护。
- **事件与播报**：`attack` 事件在触发效果超群时带 `superEffective: true`（`guardAttackEventFields` 统一附加，`guaranteedCrit` 字段删除）；`skill` 伤害事件的 `superEffective` 反映庇佑/暴击；`pray` / `heal` 成功事件在效果超群时带 `superEffective: true` 且 `gold/attack/health/value` 为实际强化后数值。`server.mjs` 复盘重绘、`public/stage.js`（普攻/反击/格挡/技能/恢复/祈福飘字「效果超群」）同步。
- **同步范围**：`game.mjs`（常量、`TRAIT_PARAMS`、`HERO_TRAITS` 文案、`traitView` note、`rollBasicAttack`/`rollSkillAttack`/`counterAttack`/技能/祈福/恢复结算、`RULES_TEXT`）、`public/index.html`、`public/stage.js`、`server.mjs`、`README.md`、`HANDOFF.md`、`tests/game.test.mjs`、`tests/hb-env.test.mjs`。
- **测试**：`node --test` **100 项通过**（改写铁壁与庇佑用例，新增：庇佑普攻 ×1.5 与暴击叠加 ×1.5×1.5、庇佑对伤害技能/治疗技能/恢复/祈福双分支生效并消耗、被打断恢复不消耗庇佑且未消耗的庇佑跨回合保留且无反击不消耗）。
- **权重提示**：`sim/weights/pool/` 内现有权重（4 个通用 + 7 个专精）里，`tactician-v33-u1315`、`specialist-paladin-v8-u1634` 是 2026-12-21 新规则下的一键训练产物，其余 9 份均是在旧铁壁/旧庇佑规则下训练的；观测维度与字段未变（`traitStacks` 归一按新的 `maxStacks=3`、`guardBlessed` 仍为布尔），可直接加载但行为可能不是新规则下的最优；需要精确对位表现时用 `sim/quick_train.py` 续训 / 重训。训练环境 `sim/hb-env.mjs` 直接复用 `game.mjs`，规则自动跟随，无需改特征维度。

## 2026-12-21 一键训练纳池改为「同系列迭代」+ 随机池恢复

- **问题**：此前纳池是「全池强度末位淘汰一名老模型」。连续把一键训练出的圣骑士专精纳入池子后，圣骑士副本越攒越多（一度 4 份），却把 `tactician-v32-u1273`、`specialist-priest-v8-u2560`、`research-v3-u360` 挤进 `_retired/`（用户反馈：「专精模型纳入训练池怎么把其他模型挤兑了，专精系列只迭代自己」）。
- **新规则**（`sim/quick_train.py`：`same_series_entries` / `pick_retire_entries` / `build_retire_hint`，`apply_manifest_update` 支持一次替换多个 id）：
  - 新模型是**专精**：只替换**同英雄**的旧专精（同英雄多余副本一并移入 `_retired/`，每位英雄只保留 1 个专精槽）；`specialist_hero` 或 `hero_slug` 相同即同系列。
  - 新模型是**通用**：共 `GENERAL_SLOT_LIMIT = 4` 个槽位 = 3 个系列（`general_series_key`：`moe` / `tactician` / `research`，缺省取 id 家族前缀）各 1 个保底 + 1 个浮动位。入池后通用 ≤4 个不淘汰；超过 4 个时先在「非系列唯一」（去掉它该系列仍 ≥1）的旧通用模型里按 `pool_strength` 选出末位守擂候选（无评分排最后），新模型需先打「满槽资格赛」（见下）；各系列都只剩 1 个时不淘汰、池子可超过 4 槽。
  - 任何系列始终至少保留 1 个模型（通用按 family、专精按英雄），不会因为被淘汰而失去继续训练的起点；只有池满且存在可淘汰的「非唯一副本」时才会淘汰。`--retire` 显式指定的 id 也必须同系列，否则直接报错。
  - 交互询问、报告「随机池纳新」与命令行输出改为展示「替换同系列旧模型：…（强度分 …）」，`promotion` 字段改为 `retired_ids` / `retired_scores` / `retired_policy_moved_to`（列表）。
- **随机池恢复与最终设计**：从 `_retired/` 取回 `tactician-v32-u1273`、`research-v3-u360`、`specialist-priest-v8-u2560`；圣骑士只保留最新 `specialist-paladin-v8-u1634`（`v8-u1620` / `v8-u1665` / `v9-u1680` 移入 `_retired/`）。通用模型最终定位为 **4 个槽位 = 3 个系列各 1 个保底 + 1 个浮动/末位淘汰位**：当前 3 个系列为 `moe` / `research` / `tactician`，第 4 槽放 `tactician-v33-u1315`（与保底的 `tactician-v31-u1170` 同系列竞争）；`tactician-v32-u1273` 移入 `_retired/`。最终池 = 4 通用（`moe-v14-u260`、`research-v3-u360`、`tactician-v31-u1170`、`tactician-v33-u1315`）+ 7 专精（各英雄 1 份）+ `berserker-rule` = **12 个策略（11 个训练模型 + 1 个规则模型）**。manifest 备份在 `sim/runs/pool-selection/manifest.before-restore-<时间>.json` / `manifest.before-tactician-slot-<时间>.json` / `manifest.before-general-slot-<时间>.json`（均不进入 git）。

### 满槽资格赛（通用池满 4 槽后的纳池保护，2026-12-21 追加）

- **背景**：新训练产物没有强度评分，旧逻辑按强度排序时「无评分排最后」反而让新模型绕开比较；且不实际对打无法判断无评分的 `tactician-v33-u1315` 与由 `tactician-v31-u1170` 续训出的 v34 谁更强。用户选择「满槽资格赛」方案。
- **规则**（`sim/quick_train.py`：`qualifier_candidates` / `qualifier_candidate` / `resolve_qualifier_choice` / `qualifier_passed` / `run_qualifier` / `archive_qualifier_loser` / `export_policy_file` / `promote_to_pool(..., qualifier_games, qualifier_seed, requested_opponent_id, device)`）：专精（同英雄槽位迭代）不参赛；通用池未满 4 槽或各系列均唯一时不打资格赛（直接 +1）；满 4 槽且未指定 `--retire` 时，守擂模型从可被替换的旧通用模型里选（**候选不要求与新模型同系列**：有多余副本的浮动位模型，或与新模型同系列的旧模型——新模型会补上该系列名额；系列唯一模型受保护；按 `pool_strength` 从弱到强、无评分排最后，默认取最弱末位）。新模型先导出并校验权重，再用 `evaluate_match`（温度 1.0、`--combos --combo-explore 0.2`）与守擂模型对打 `qualifier_games` 局（默认 1000；`--qualifier-games` 可调，`0` 关闭；`--retire` 显式指定替换时跳过资格赛直接替换）；**守擂模型可自选**：交互纳池列出候选列表输入编号/id（直接回车=默认末位），命令行 `--qualifier-opponent <id>`；原始评估写入 `run_dir/qualifier.json`。
- **判定**：新模型得分率（胜 1 平 0.5，即 `eval.py` 的 `score`）**严格 > 0.5** 才算胜出；平局守擂方留槽。胜：按原规则替换守擂模型占槽（`retired_reason` 标注「通用模型满槽资格赛胜出」）；负：新权重从 `pool/<new_id>.json` 移入 `pool/_retired/`，manifest `models` 不变、只往 `retired` 追加一条「满槽资格赛落败：N 局对守擂模型 X 得分率 …（守擂方留槽）」，`promotion.promoted=False`（附带 `qualifier` 与 `qualified_out_by`），新检查点与报告仍保留在 `sim/runs/quick-*/`。
- **输出与表述精确化**：交互列候选并询问守擂模型 + 局数（直接回车=默认 1000，输入 0=跳过资格赛直接替换所选守擂模型）；控制台与报告「随机池纳新」展示资格赛局数、胜负平、得分率与胜/负结论，并按结果分别写「资格赛胜出，已替换守擂旧模型（守擂模型被淘汰）」/「同英雄专精迭代」/「末位淘汰旧通用模型」。通用 4 槽是共享池、守擂模型可跨系列（例如新 moe 默认对打 tactician 末位），不再笼统写成「同系列旧模型」；`--retire` 校验文案也区分「专精必须同英雄专精；通用只能替换通用模型且替换后其系列仍至少留 1 个」。
- **测试**：`tests/test_quick_train.py` 新增 `test_qualifier_candidate_picks_weakest_non_unique_general_and_skips_others`、`test_qualifier_passed_requires_strict_majority`、`test_qualifier_candidates_include_same_series_and_allow_manual_choice`、`test_promote_full_slots_runs_qualifier_and_replaces_candidate_on_win`、`test_promote_full_slots_keeps_incumbent_when_new_model_loses_qualifier`、`test_promote_skips_qualifier_when_games_zero`、`test_promote_uses_manually_chosen_qualifier_opponent`（monkeypatch `export_policy_file` / `evaluate_match`）。

### 评估固定加入狂战士规则基线（2026-12-21 追加）

- **需求**：用户发现一键训练评估没有对狂战士规则模型 `berserker-rule`；原因是它不在 `manifest.json`（无 checkpoint，只在 `ai.mjs unifiedAiPolicyOrder()` 里追加到线上随机池）。用户选择评估阶段固定多打一项，只评估、不影响训练/纳池。
- **实现**：`evaluate_match` 支持规则对手（`opponent_is_rule` / `make_rule_opponent`）：传 `--opponent berserker-rule`、不传 `--opponent-hero`；`summarize_match` 兼容无 checkpoint 对手（`opponent_checkpoint=None`、`is_rule_opponent=True`）。`run_training_session` 在陪练评估后固定多打 `vs berserker-rule`，原始报告 `eval/vs_berserker_rule.json`，纳入 `eval_reports`（计入决策概率汇总）并写入 `report["rule_baseline"]`（含 `rule_id`/`label`/`games_configured`）。局数 `--rule-eval-games`：`-1`（默认）= 同 `--eval-games`、`0` 关闭、`>0` 指定；固定种子 `seed+1001`；控制台与 `report.md` 新增「规则模型基线（狂战士规则，非池内训练模型）」段与说明，训练计划行同步显示。
- **测试**：新增 `test_rule_eval_games_resolution_and_rule_opponent_eval_command`、`test_report_and_console_include_rule_baseline`；`pytest -q` **105 项**全过、`node --test` 100 项全过。

## 2026-12-21 一键训练脚本（sim/quick_train.py）

- **入口**：`python sim/quick_train.py`（或双击 `quick-train.cmd`）；交互列出 `sim/weights/pool/manifest.json` 的 11 个模型与检查点，让用户选择主角模型（也可输入任意 checkpoint 路径）与冻结陪练（随机池内其他模型，支持编号列表 / `all`）。
- **训练**：复用 `sim/train_ppo.py`，新增 `--target-games N` 在累计完成 N 局后停止训练（默认 2000 局，约 15 次 PPO 更新；`--envs 64 --horizon 4096 --lr 5e-5 --save-every 0 --snapshot-every 0`）。陪练全部通过 `--anchors` 传入，`--anchor-prob 1.0 --random-prob 0.0`，每局只在所选陪练中均匀抽取且权重冻结（不加入最近快照池），只训练主角模型；自动识别主角是 MoE / 专精（`--specialist-hero`）/ 普通网络并匹配隐藏层与 minibatch。
- **评估与报告**：训练完成后产出 `sim/runs/quick-<名称>-<时间>/ckpt_<update>.pt`、`latest.pt`、`report.md` / `report.json` 与 `eval/*.json`。报告包含：对阵每个陪练胜率（Wilson 95% CI、得分率）、固定狂战士规则基线 `vs berserker-rule` 胜率（`--rule-eval-games`，默认同 `--eval-games`、0 关闭；非池内训练模型，只评估不影响训练/纳池）、镜像对决（新模型 vs 新模型）胜率、新旧自我对决（新模型 vs 训练前自己）胜率、汇总全部评估对局的各出招概率与购买装备倾向（每件装备的实际购买次数「件/总局数」如 `3766 件/2400 局` + 括号内频次换算（每局约 X 件 / 约每 X 局 1 件），按购买次数从高到低排序；`format_purchase_count`/`format_purchase_item` 负责格式化，`aggregate_decisions` 以 `games` 为分母，旧的事件占比/每回合概率/BuysPerTurn 已删除）。
- **纳池与改名**：训练结束后询问是否纳入随机池；输入 `y` 后会再问新模型名（直接回车沿用原 base_id；输入基础名如 `tactician-v33` → 生成 `tactician-v33-u<新update>`；输入带 `-u<数字>` 后缀的完整 id 则按原样使用；提示行用 `suggest_next_base_name` 推荐下一版本名，如 `tactician-v32` → `tactician-v33`）。相关纯函数：`sanitize_model_base` / `resolve_renamed_model_id` / `derive_new_id(..., requested_base=...)`；命令行可用 `--rename <基础名>` 或 `--new-id <完整id>`。纳入时用 `sim/export_weights.py` 导出 `sim/weights/pool/<new_id>.json`（温度 1.0），校验 `ai.mjs` 可加载后更新 manifest（新条目 label 也按改名后的基础名生成），并按**专精同英雄迭代 / 通用 4 槽位**规则替换旧模型：专精只替换同英雄旧专精（每位英雄 1 个专精槽）；通用模型共 4 槽（3 系列保底 + 1 浮动位，可跨系列），满 4 槽再入池时先在可被替换的旧通用模型（非系列唯一；含新模型同系列旧模型）里按强度分选出守擂模型（专精取 manifest `real_score`，通用取 `sim/runs/pool-selection/multibuy-eval/summary.json` 的 `combined`，无评分排最后；默认取最弱末位，交互可选或 `--qualifier-opponent` 指定），再让新模型与它打满槽资格赛（默认 1000 局，得分率 > 0.5 才占槽；落败则新权重归档 `_retired/`、池不变；`--qualifier-games 0` 关闭、`--retire` 指定替换时跳过），各系列都只有 1 个时不淘汰，被替换的旧权重 JSON 移入 `pool/_retired/`，manifest 备份保存在本次运行目录。游戏服务需重启后加载新池。
- **续训**：未纳池时新检查点保留在本次 `sim/runs/quick-*/`，下次可用 `--protagonist latest`（或交互输入 `latest` / `latest2` / `latest#2` 选择最近第 N 次 / 直接给 `ckpt_*.pt` 或 `latest.pt` 路径）作为主角继续训练；非池内路径会从同目录 `run_config.json` 的 `args.resume` 或 `report.json` 追溯原池内模型，沿用 base_id / label / family（如 `tactician-v32-u1244` 续训后仍归 `tactician-v32`）。
- **交互循环菜单（不再训练完就退出）**：训练 + 纳池询问结束后进入下一步菜单：`1` 以上次新检查点为主角沿用同样陪练与动作强化设置再训一轮（直接回车默认；自动经 `report.json` 追溯 lineage 保持 base id）/ `2` 重新选择主角、陪练与动作强化设置 / `3` 查看上次报告 / `4` 退出。`--yes` / `--promote` / `--no-promote` / `--dry-run` 仍为一次性非交互模式；`quick-train.cmd` 去掉结尾无条件 `pause`，改为仅异常退出（errorlevel≥1）才暂停。
- **动作强化（两种手段，`train_ppo.py` / `action_shaping.py` / `quick_train.py`）**：交互主菜单为 `1. 动作奖励强化` / `2. 动作预期训练`（提示 `请选择（可多选，如 1,2；直接回车=跳过，直接普通训练）`），选 1 或 2 后进入对应子菜单（列出 5 个动作编号 1-5 与成功判定/预期说明，只给一行示例：`示例：3,0.04    3,0.03;4,0.04    恢复,0.03    all,0.02`，多个动作用分号隔开；② 只写一个动作再填统一值——一次只允许一个动作，多填或 `all` 会提示并要求重新输入，`_parse_single_action` 负责校验；提示行「要强化哪个动作 / 要给哪个动作设预期（直接回车=返回）」，回车返回主菜单）；主菜单直接回车=跳过动作强化并普通训练。交互内部仍支持 `1,2` 同时选；**部署偏置 `--pray-bias` 整套已删除**（`quick_train.py` / `eval.py` / `export_weights.py` 相关参数、偏置写入、`pray_bias_baked`、报告的 `pray_bias` 字段均已移除）。
  - **动作奖励强化**（`--action-bonus`，旧 `--pray-bonus` 保留为等效 `3,X` 简写）：learner 每次**成功**执行所选动作时额外加奖励（`events` 里只认 `actor == learner 座位`）；`attack`=outcome 非 `fullBlock`/`tie`/`counter` 且实际伤害 > 0；`skill`=伤害或治疗量 > 0；`pray`/`heal`=`success=true`；`block`=本回合选了格挡且对手 attack 事件落到自己座位（排除 `counter`）。规格统一采用「动作,数值」成对写法，**多个动作之间用分号隔开**（如 `3,0.03`、`3,0.03;4,0.04`、`pray,0.03`、`恢复,0.04;祈福,0.02`、`all,0.02`；全角逗号/分号与空格均可分隔），支持后写覆盖、`0` 移除；旧的 `pray=0.05,heal=0.03` 与逗号串联写法仅作兼容保留（`split_action_spec_entries` 含 `=` 走旧解析），新提示与 `format_action_bonus` 输出均为 `pray,0.05;heal,0.03` 形式。
  - **动作预期训练**（`--action-target` + `--action-target-coef`，旧 `--pray-target` / `--pray-target-coef` 兼容为 `3,X` / 系数）：对每个选中动作，PPO loss 追加 `coef × (可用回合里的平均动作概率 − 目标)²`；`masked_action_probability(probs, action_mask, action_index)` 按 `action_mask[:, index]` 掩码归一（该动作被掩码的回合不进分母）；目标值支持小数 `0.05` 与百分数 `5%`（`parse_probability_value` / `parse_action_target`，`all,0.05` 也可）。`train_ppo.py` 打印「动作预期训练=...（辅助损失系数 ...）」；动作奖励/预期仍只改训练期奖励与损失，不改游戏规则。
  - 训练指标新增 `pray_rate`（本批 learner 祈福动作占比）、`pray_prob`（可祈福局面策略平均祈福概率）、`action_target_probs`（各目标动作在可用回合里的平均概率）、`action_bonus_triggers`（各动作成功触发次数）；报告与 `report.json` 记录 `action_shaping`（enabled/summary/action_bonus/action_target/action_target_coef）。`--teacher-prob`/`--teacher-kind prayer` 只是让陪练走祈福规则，不直接提高主角祈福概率。
- **动作奖励强化泛化到任意动作（`sim/action_shaping.py`）**：规格 `--action-bonus` / `--action-target` 支持任意动作编号 1-5（`1. attack` … `5. block`）、英文名、中文名（攻击/技能/祈福/恢复/格挡）与 `all`，统一由 `resolve_action_targets` 解析；交互子菜单提供「① 一次写好：直接写 `动作,数值` 如 `3,0.03`、`3,5%`、`3,0.03;4,0.04`、`all,0.02`（多个动作用分号隔开）」与「② 只写一个动作（如 `3`/`pray`/`恢复`），下一步再填统一值（一次只能一个动作，`_parse_single_action` 对多动作列表与 `all` 报错并重新询问）」，`is_action_spec` 负责区分动作列表与规格（如 `3,0.03` 是规格）；数值必须有限。`quick_train.py` 配置写入 `report.action_shaping` / `hyperparams.action_bonus`，`build_resume_command` 自动带 `--action-bonus` / `--action-target`。
- **专精陪练英雄绑定（`--anchor-heroes`）**：此前训练环境里 anchors 只是冻结网络，对手英雄由 combo 采样随机决定，专精陪练并不一定用自己的英雄。`train_ppo.py` 新增 `--anchor-heroes`（与 `--anchors` 一一对应，`random` 表示不固定），`make_reset_kwargs` 按 learner 座位把锚点英雄写到对手座位（`1 - learner_seat`）；同时调整了重置顺序（先确定新一局 learner 座位，再构造 heroes/skills），纯函数 `parse_anchor_heroes` / `place_anchor_hero` 有单测。`quick_train.py` 为每个专精陪练自动传其 `specialist_hero`，报告新增 `sparring_heroes_fixed` 并在说明里标注；不内置陪练预设，由用户自行挑选（使用指南里略微提示可选战士/圣骑士专精练祈福/恢复）。实测日志出现 `陪练英雄固定=战士(ckpt_3680), 圣骑士(ckpt_1620)` 且训练指标记录 `{'pray': .., 'heal': ..}` 触发次数。
- **使用说明**：新增 `docs/QUICK_TRAIN.md`（面向新人的完整步骤：选主角/陪练、动作奖励强化与动作预期训练、进度行字段、报告解读、成功判定表、陪练挑选小提示、改名纳池、参数速查、FAQ、文件地图）；README 一键训练章节同步并链接。
- **测试**：`tests/test_action_shaping.py`（规格解析/格式化/5 种动作事件判定/多动作奖励与计数/兼容接口 + 动作预期的小数/百分数解析与格式化）、`tests/test_quick_train.py`（动作奖励与预期命令透传、专精陪练 `--anchor-heroes` 对齐、动作配置与旧参数合并、交互菜单与子菜单解析（含编号/百分数/多动作/旧选项 3 被忽略）、改名纳池纯函数、续训命令、循环菜单、纳池等）与 `tests/test_train_ppo.py`（祈福奖励/掩码动作概率、锚点英雄解析与落位）；`pytest -q` **105 项**全过、`node --test` 100 项全过（首跑偶发 1 项 SSE 失败、复跑全过）。冒烟实测：普通/专精/MoE 三类主角均可完成训练+评估+报告；交互「主角 2 → 陪练 5,11 → 动作预期 2 → 输入 `3,5%;4,3%`（或 `pray,5%;heal,3%`）→ 系数 1.5 → y → n → 4」训练/评估/报告正常，指标 `action_target_probs={'pray': .., 'heal': ..}`、报告 `action_shaping.action_target={'pray': 0.05, 'heal': 0.03}`、续训命令带 `--action-target pray,0.05;heal,0.03 --action-target-coef 1.5`；临时目录中 `promote_to_pool(..., requested_new_base='tactician-v33')` 生成 `tactician-v33-u1176`、label「tactician-v33 快训 u1176」且真实随机池未被改动。CPU 1 次更新约 1.0 秒、CUDA 约 4.7 秒（小网络下 CPU 更快，默认保持 `--device cpu`）。

## 2026-12-20 泰坦之心 +3000 → +2400 生命（模型未重训）+ 播报/复盘显示修复

- **规则改动**：`game.mjs EQUIPMENT_POOL` 泰坦之心 `health_bonus` 3000 → **2400**（价格仍 1100）。调整后每金币生命 2.182，仍高于板甲 1.500 / 铁甲 1.364，但不再过度碾压其他生命装。
- **同步**：`public/index.html`（规则弹窗与新手提示）、`README.md`、`HANDOFF.md`（装备表与设计说明）、`tests/game.test.mjs`（数值断言与狂怒购买测试期望 `1150→3550→3390`）。
- **模型未重训**（用户决定）：池内 11 个权重仍是在泰坦 +3000 时训练的；泰坦价格不变所以购买掩码不变，模型照常可用，仅战斗数值按新规则结算。manifest 的 `rule_note` / `models_note` 已注明这一点。
- **同名英雄播报去歧义**：`judgeRound(a, b, round, labels)` 新增可选座位称呼参数，`server.mjs` 传入 `battleLogActor(p0/p1)`（「玩家名（英雄）」）。双方同为狂战士时，结算播报为「jevon（狂战士） 以血量比例优势获胜」或「A（狂战士） 击败了 B（狂战士）」，不再出现「狂战士 击败了 狂战士」。未传 `labels` 时保持旧文案，训练环境调用不受影响。
- **复盘页显示真实型号**：`store.mjs` 在历史列表/复盘读取时（展示层，不改磁盘存档）把 AI 对手（1 号座位）的显示名、胜负原因与逐回合战报文本中的「AI·未知对手」统一替换为模型型号（新记录用 `aiModel.id`，旧记录用人类素材回填的型号，取不到时退回 `AI`）；`public/app.js` 复盘头直接显示型号，且不再重复渲染模型徽章（`side()` 只在 `index===1 && mode==='ai'` 时取模型信息，避免 AI 模型徽章错标到人类一侧；已补前端渲染回归测试）。对局进行中的实时状态仍保持「AI·未知对手」，不提前泄露型号。
- **测试**：`node --test` **97 项通过**、`pytest -q` **65 项通过**（新增：`judgeRound` 传 `labels` 的同名英雄播报断言；历史/复盘接口断言 AI 名称与日志替换为型号、旧版同名英雄胜负原因重写；`frontend-history.test.mjs` 新增复盘页渲染断言——AI 一侧显示型号且人类一侧不出现 AI 模型徽章；顺带把一条依赖 20% 技能不暴击的决斗测试改成允许 160/240 两种伤害）。

## 2026-12-20 96 维观测（对手历史 + 购买）+ 序列多购买改造与整轮重训

- **起因**：旧 AI 层每回合只做 1 次购买决策，观测只有 41 维当前属性，看不到对手的行动序列、购买历史、初始装备与技能释放习惯，无法从“对手一直没买装备 → 可能在攒钱祈福/等泰坦”或“对手圣光治疗有技能就放”这类行为中推断意图。本次补齐 AI/训练层的历史观测与多购买序列（**游戏规则数值不变**，仍是 `2026-12-20-final`），并在新环境重训 7 个专精 + 4 个通用模型。
- **规则层只加观测统计（不改结算）**：`game.mjs` 的 `Fighter` 新增 `skillIndex`、`actionHistory`、`actionCounts`、`skillReadyRounds`、`purchases`；`buy()` 成功时累加 `purchases[index]`；`resolveRoundDetailed` 第 1 步按回合记录双方行动（若该行动时 `coolDown <= 0` 则 `skillReadyRounds += 1`）；`createFighter` 写入 `skillIndex`。这些字段不参与任何数值结算。
- **观测 41 → 96 维**（`sim/hb-env.mjs` `FEATURE_NAMES`、`sim/observation_schema.py` `FEATURE_SIZE=96`、`BUY_SLOT_FEATURE_INDEX=95`）：前 41 维完全不变；每侧追加 27 维（共 54 维）历史特征：
  - `last_action_<attack|skill|pray|heal|block>`（最近一回合行动 one-hot，5）
  - `action_rate_<attack|skill|pray|heal|block>`（累计行动占比，5）
  - `skill_cast_rate = 释放技能次数 / 技能可释放回合数`（1，捕捉“有技能就放”）
  - `equip_0..8 = 累计购买件数 / 5`（9）、`buy_count_norm = 累计购买总数 / 5`（1）
  - 6 个技能的 one-hot（6）
  - 末尾追加 `self_buy_slot_norm`（索引 95，仅购买序列逐槽位前向时写入 `slot/(max_buys-1)`）。`meta.max_buys_per_round = 4`，compact 结果附带精确 `gold: [g0, g1]`。
- **多购买序列（AI 层最多 4 token，游戏规则本身不限次数）**：新增 `sim/multibuy.py`（`unpack_gold` / `sequence_slot_masks` / `sample_buy_sequences` / `sample_actions_and_buys`）。槽位 0 使用 `buyMask`，之后每个槽位从剩余金币重算掩码（0=停止始终可选，1..9=装备）；槽位 > 0 时复制观测、把 `self_buy_slot_norm` 改成当前槽位比例再前向，使购买头能区分“第一件”和“买过之后的下一件”。三处推理/训练统一走该规则：
  - 训练 `sim/train_ppo.py`：rollout 缓冲新增 `buy_token`（形状 `(n, 4)`，-1=未决策）与 `gold`；损失按槽位掩码求 logp/熵（`sequence_buy_logprob_entropy`），anchor KL 也在槽位维度比对（`anchor_policy_kl_sequence`）；随机/规则/硬对手/快照按各自 `max_buys` 采样。指标 `buy_rate` 改为“有购买的决策步占比”，新增 `buys_per_round`（平均件数）。
  - 评估 `sim/eval.py`：`choose_model_buys` 支持序列购买，随机购买率逐件随机，报告 `config.model_max_buys/opponent_max_buys`，购买分布按件数统计。
  - 服务端 `ai.mjs` / `server.mjs`：`chooseAiMove` 对 `buy_mode="sequence"` 权重逐槽位前向并返回 `buyChoices/buyIndices`（保留 `buyIndex/buyChoice/buyProbabilities` 兼容字段），`server.mjs` 逐个 `hero.buy(index)`。
- **兼容**：`validateAiPolicy` 接受当前 96 维、旧 41 维与更旧 39 维（`policyLogits` 按特征名投影并零填新列，`inference.max_buys` 同步）；旧 checkpoint 无 `buy_mode` 视为 `single`（`max_buys=1`），新存档写 `buy_mode="sequence", max_buys=4`；`adapt_checkpoint_to_features` 扩输入列支持 MoE（修复同特征名时 MoE 被误建为 dense 的问题）；`upgrade_observation` 把 39/41 维记录补零到 96 维；`export_weights.py` 要求 checkpoint 特征名与当前环境完全一致并导出 `buy_mode/max_buys`。
- **测试**：`node --test` **95 项通过**、`pytest -q` **65 项通过**。新增 `tests/test_multibuy.py`（槽位掩码随金币收紧、预算/上限/logp 一致、槽位特征区分“第一件/后续”、checkpoint 默认 single、MoE 特征迁移）；JS 新增历史特征断言（买两把匕首/技能/祈福/铁甲后的全部历史特征）、`self_buy_slot_norm` 槽位值、`ai.test.mjs` 连续购买与剩余金币收紧用例。
- **重训 1：7 个专精**（`sim/runs/specialist_multi_round.py --rounds 1 --updates-per-round 300 --run-prefix specialist-v8 --eval-dir .../eval-multibuy --policy-kl 0.0`；从 v5 权重热启动，锚点为其余 6 个 v5 专精 + 4 个旧通用模型 + 规则 25% + 随机 5%）：
  - 7 个英雄候选全部 `ACCEPT`（对旧 v5 对手的 real 分）：圣骑士 `0.595→0.813`、游侠 `0.635→0.771`、法师 `0.805→0.932`、狂战士 `0.826→0.957`、牧师 `0.642→0.729`、刺客 `0.824→0.944`、战士 `0.560→0.836`。
  - 7 个 v8 专精内部重排（7×7 对位 + 对旧 4 通用各 1000 局）mean real **0.712**（v5 基线 0.698）：战士 0.8231（rr 0.7208 / gen 0.9254）、狂战士 0.8089（0.6495 / 0.9683）、法师 0.7623（0.5675 / 0.9571）、刺客 0.7263（0.4777 / 0.9749）、圣骑士 0.6741（0.5223 / 0.8259）、游侠 0.6065（0.3247 / 0.8884）、牧师 0.5825（0.2376 / 0.9275）。英雄对位更均衡（v5 rr 最高 0.79 / 最低 0.18 → v8 最高 0.72 / 最低 0.24），对旧通用模型平均 gen 从 0.896 升到 0.924。报告 `sim/runs/pool-selection/specialist-multibuy/round1-final-20261220-213745.json`。
- **重训 2：4 个通用模型**（`sim/runs/multibuy_generalists.py`，锚点 = 7 个 v8 专精 + 除自身外的 3 个旧通用模型，anchor-prob 1.0、random 0.05；旧 41 维权重按名迁移热启动）：
  - `tactician-v31`（从 v27 u870 续 300 轮 → u1170，256×256，lr 3e-5，rule 25%）、`tactician-v32`（从 v24 u930 续 300 轮 → u1230，rule 35%，combo-explore 0.3）、`research-v3`（从 r30-research u60 续 300 轮 → u360，128×128，lr 5e-5）、`moe-v14`（从 MoE v11 合并权重续 260 轮 → u260，256×256 + 32 专家头）。
  - 训练中多购买已实际学出：以训练日志 `buys_per_round / buy_rate` 估计，4 个通用模型最终约 1.24–1.92 件/有购买决策步（`tactician-v32` 1.92、`v31` 1.41、`moe-v14` 1.35、`research-v3` 1.24）；7 个 v8 专精全程均值约 1.14–1.21 件/次（多数单买，偶尔连买）。
- **通用模型评估**（`sim/runs/multibuy_eval.py`，每项 1000 局、温度 1.0、组合池相同；`vs_old` = 与旧 4 通用模型双向对打平均分，`vs_new` = 与另外 3 个新通用模型双向平均分；摘要 `sim/runs/pool-selection/multibuy-eval/summary.json`）：
  | 模型 | update | 对规则 | 对随机 | vs_old | vs_new | 综合（0.5 old + 0.5 new） |
  |---|---:|---:|---:|---:|---:|---:|
  | `moe-v14` | 260 | 0.9770 | 0.9610 | 0.7969 | 0.5658 | **0.6814** |
  | `tactician-v31` | 1170 | 0.9580 | 0.9690 | 0.6561 | 0.5972 | 0.6266 |
  | `research-v3` | 360 | 0.9490 | 0.9560 | 0.7992 | 0.3899 | 0.5946 |
  | `tactician-v32` | 1230 | 0.9820 | 0.9725 | 0.5308 | 0.4471 | 0.4889 |
  对照旧池通用模型（上一轮记录）：对规则 0.741–0.845、对随机 0.888–0.955；新 4 个全部明显更高，且与旧池模型双向对打均 >0.5。
- **换池与线上验证**：用 `sim/runs/apply_multibuy_pool.py` 导出 7 个 v8 专精 + 4 个新通用到 `sim/weights/pool/*.json`（11 份），备份 manifest 为 `manifest.json.bak-20261220-215407`，旧 41 维权重移入 `sim/weights/pool/_retired/`。manifest 写入 `observation_version="96d-history-multibuy-v1"` 与观测/购买说明，`rule_version` 保持 `2026-12-20-final`，模型 id：`moe-v14-u260`、`tactician-v31-u1170`、`tactician-v32-u1230`、`research-v3-u360`、`specialist-<slug>-v8-u<update>`（7 个）。8010 重启后 `/api/selfplay` 返回 12 个 `policyIds`（11 个权重 + `berserker-rule`）、`policyErrors=[]`、`failures=0`；JS `chooseAiMove` 实测 1000 金首回合 `tactician-v31/v32` 返回 `buyIndices=[8,1,1]`（板甲 800 + 布甲 100 + 布甲 100），确认服务端序列连购生效。换池后 `node --test` 95 项、`pytest -q` 65 项仍全绿。

## 2026-12-20 英雄补强规则落地（用户拍板的数值方案，已实施）

- **规则改动**（`game.mjs` 为权威，服务端判定；前端只展示）：
  - 全局**基础暴击率 20% → 30%**（`CRIT_CHANCE`），用更高的暴击频率体现守护的价值。
  - **战士**：攻击 70 → 80；铁壁每层使自己的**格挡反击伤害 +5%**（`TRAIT_PARAMS.ironwall.counterDamageStep = 0.05`，在 `counterAttack` 里乘在暴击后的伤害上）。
  - **圣骑士**：攻击 80 → 85；**完全格挡成功且对方攻击触发暴击判定时同样叠加守护并获得庇佑**（此前只有"受到命中暴击"才叠）。
  - **法师**：新增**技能暴击**——基础 20%，每层「奥术专注」再 +4%（最高 44%）；伤害技能暴击 ×1.5（会被圣骑士守护削弱，并可触发圣骑士守护与庇佑）；治疗技能「沐浴神光」的暴击称「**效果超群**」，治疗量 ×1.5，且**不触发**圣骑士被动。
  - **狂战士**：狂怒每层暴击倍率 +0.08 → **+0.04**（满层 60% / 3.1× → 70% / 2.3×）。先按 +0.06 起了第一轮专精训练，用户随后要求再削一档（+0.04），该轮训练作废、按新规则重跑。
- **三个用户没写死、我按最小改动定下的口径**（已写进 `game.mjs` `RULES_TEXT` 与前端规则弹窗）：
  1. 「格挡成功」= **完全格挡**（伤害低于格挡值）；**势均力敌**（伤害恰好等于格挡值）不触发守护叠加。
  2. 守护叠层的统一条件：**攻击打到自己身上并触发了暴击判定**（含法师技能暴击）**或** 完全格挡成功且对方触发暴击判定。原来的穿隙分支（伤害落在身上）维持原行为。
  3. 技能暴击倍率沿用 `CRIT_MULT = 1.5`；伤害技能的暴击走圣骑士守护减免（`max(1, 1.5 − 减免)`），治疗技能的「效果超群」按 1.5 倍治疗且不触发任何被动。
- **同步范围**：`game.mjs`（常量、`TRAIT_PARAMS`、特性文案、英雄基础值、回合结算、`RULES_TEXT`）、`public/index.html`（规则弹窗 + 新手提示）、`public/stage.js`（技能暴击 / 「效果超群」飘字）、`server.mjs` 与 `store.mjs`（战报重绘）、`sim/human_data.py`（真人素材特征校正：基础暴击率 0.3、狂怒倍率 0.04）、`game_data.py` 与 `hero_battle.py`（旧 Python 原型镜像）、`README.md`、`HANDOFF.md`。
- **测试**：`node --test` **93 项通过**（新增 6 个新规则用例：基础暴击率 30% 判定边界、铁壁反击加成、完全格挡也触发守护、法师技能暴击、治疗「效果超群」、技能冷却上限 5 回合）；`pytest -q` **58 项通过**（真人素材规则版本判定同步到 multStep 0.04）。
- **JS/Python 对拍基准重算**：规则变了之后第 9 / 28 维（自身与对手暴击率）从 0.2 变 0.3，`tests/ai.test.mjs` 的基准值用 `sim/runs/regen_ai_baseline.py`（配合 `sim/runs/dump_ai_baseline_features.mjs`）重新生成：action[1] 2.9138951301574707、action[2] −2.2325332164764404、buy[4] 2.6431572437286377、value 0.40307697653770447（旧规则基准 2.919363258334239 / −2.2252783736926234 / 2.6898242983663483 / 0.4118949630298922，脚本已验证旧口径能复现原值）。
- **权重作废范围（最终按用户收尾决定收敛）**：规则变了，旧权重是在旧规则下学的，不能直接用。最终**只重训 7 个专精**（产物目录 `specialist-v3-<slug>-r1`，权重 `specialist-<slug>-v3-u<update>.json`），**4 个通用模型（MoE v11 / tactician v27 / tactician v24 / research r30）本轮不重训**，仍是补强规则之前那批权重，manifest 里用 `models_note` 显式注明规则差异；换用通用模型时需要注意这一点。评估缓存按规则版本分目录（`eval-converge` / `-v2` / `-v3`），规则一改必须换目录，否则会读到旧口径结果。
- **流水线脚本**：`sim/runs/newrule_pipeline.py`（等收敛循环 → 等量补训 → MoE v13 → 通用大模型 → 换池 + 重启 8010）、`sim/runs/run_moe_v13.py`、`sim/runs/run_generalists_v2.py`、`sim/runs/apply_newrule_pool.py`；`sim/runs/specialist_equalize.py` 增加了 `--state-path` / `--report-dir`（默认值仍是旧路径，旧流程可复现）。
- **线上服务**：8010 已重启加载最终规则与新池（PID 23960），`/api/selfplay` 12 个 `policyIds`（4 通用 + 7 个 `specialist-*-v5-*` 专精 + `berserker-rule`）、`policyErrors` 为空、`failures=0`；池内 4 个通用模型仍是补强规则前的权重（`models_note` 已注明）。
- **新规则下的强度基线**（用上一波的旧权重直接跑新规则，专精 7×7 对位 + 对 4 通用，各 1000 局；`sim/runs/specialist-converge-v2.log`）：法师 real=0.6086 / rr=0.3023、圣骑士 0.6311 / 0.3659、战士 0.6477 / 0.3818、游侠 0.6684 / 0.4957、牧师 0.7010 / 0.4492、刺客 0.7619 / 0.6255、狂战士 0.8670 / 0.8797。对比旧规则 rr：战士 0.2630→0.3818、圣骑士 0.2702→0.3659（补强生效），狂战士 0.9173→0.8797（+0.04 后再降），法师 0.3244→0.3023（技能暴击需要模型重新学着用技能，短期反而更弱）。最弱 3 仍是法师 / 圣骑士 / 战士，与补强方向一致。

## 2026-12-20 技能冷却上限改为 5 回合（用户拍板，已实施）

- **改动**：`game.mjs` 新增导出常量 `SKILL_COOLDOWN_CAP = 5`；施放技能处由 `me.coolDown = me.skill.cool_down + me.num` 改为 `me.coolDown = Math.min(SKILL_COOLDOWN_CAP, me.skill.cool_down + me.num)`。即「基础冷却 + 已使用次数」，但**最多 5 回合**，达到上限后再施放也不再增长。
- **同步范围**：`public/index.html`（规则弹窗 3 处）、`README.md`、`HANDOFF.md`（`SKILL_COOLDOWN_CAP=5`）、`hero_battle.py`（`min(5, ...)` + 帮助文案）；`sim/hb-env.mjs` 走 `game.mjs` 真实结算，规则自动跟随，不需要单独改训练环境。
- **为什么选 5**（`sim/runs/calc_skill_casts.mjs`，30 回合「刚好冷却好就释放」口径，模型已用真实结算路径校验：毁灭斩 + 无上限 → 第 1/6/12/19/26 回合施放）：

  | 冷却上限 | 30 回合内施放次数 |
  |---|---|
  | 3 | 10~11 次 |
  | 4 | 8~9 次 |
  | **5** | **6~8 次** |
  | 7 | 5~8 次 |
  | 8 | 5~8 次 |
  | 无上限 | 5~8 次 |

  真正的瓶颈不是上限值本身，而是「每多用一次 +1」的递增规则：上限 7 / 8 / 无上限的施放次数几乎一样（5~8 次），把上限压到 5 才有实质变化（6~8 次，技能总伤害 +20%）。
- **上限 5 会不会让毁灭斩过于强势**（`sim/runs/calc_skill_value.mjs`，上限 5 vs 7 各技能 30 回合总伤害，每格 300 局）：毁灭斩相对「纯普攻」基线 战士 +15.3%、圣骑士 +12.8%、狂战士 +10.7%、法师 +9.5%、牧师 +8.6%、游侠 +6.6%、刺客 −1.6%；与另一个伤害技能「旋风斩」的差距被抹平到 **0.4%~1.9%**，不构成过于强势。
- **普攻期望值基准**（`sim/runs/calc_attack_ev.mjs`，走 `game.mjs` 真实结算路径 20000 局）：普攻 EV = **1.035×攻击力**（0.9 期望伤害 × 1.15 暴击倍率）；狂战士满层 20 层 = **1.722×**（90 攻 → 154.9），10 层 1.308×；「沐浴神光」除法师外恒比通用「恢复」少 30 点。
- **测试**：`node --test` 新增用例「技能冷却上限 5 回合：达到上限后不再增加」——毁灭斩 cd=5 时连续 8 次施放的冷却序列恒为 `[4,4,4,4,4,4,4,4]`（施放时置 `min(5, 5+num)`，回合末统一 −1），技能使用次数照常累计。

## 2026-12-20 装备调整两连（匕首 130→120、长剑 24→26）+ 全部装备性价比实测

- **规则改动 1：匕首价格 130 → 120 金**（`game.mjs` `EQUIPMENT_POOL`），属性不变（+10 攻）。
- **规则改动 2：长剑攻击力 24 → 26**（价格仍是 300 金）。这一条**只改属性、不改价格**，所以「买得起」掩码（`hb-env.mjs` `buyMask` 用 `gold >= price` 判定）完全不变，模型学到的购买时机依然成立，不需要为它单独重训；但它会改变带长剑的构筑的战斗结果，所以最后一轮训练仍然在「含长剑 26 攻」的最终规则下重跑了一遍（产物 `specialist-v5-*`）。
- **同步**：`public/index.html`（规则弹窗装备阶梯）、`README.md`、`HANDOFF.md`、测试（`tests/game.test.mjs` 方案 B 数值核对 `[24,300]→[26,300]`、`tests/server.test.mjs` 买匕首后金币 870→880、`tests/hb-env.test.mjs` 买两把匕首后金币 `1000-130*2`→`1000-120*2`）。
- **为什么匕首降价必须重训而长剑不需要**：匕首改的是价格 → 改变「什么时候买得起」→ 改变模型的购买时机（第一轮匕首还是 130 时的训练因此作废）；长剑改的是属性 → 购买掩码不变，只有战斗数值变。
- **为什么必须重训**：装备价格虽然不进 41 维特征，但会改「买得起」掩码（`hb-env.mjs` `buyMask`），所以 7 个专精按新价格重跑了一轮（产物 `specialist-v4-<slug>-r1`，权重 `specialist-<slug>-v4-u*`），评估缓存换新目录 `eval-converge-v4`。第一轮（匕首还是 130 的那轮）已作废并删除。
- **性价比主口径：属性 ÷ 价格**（脚本 `sim/runs/calc_equipment_unit_value.mjs`）。用户明确要求按「属性/价格」算每金币收益，本节以此为主表；后面「仿真补充」里的对战仿真只作参考。
  1. **表 1（纯除法）**：每金币攻击 = 攻击点数 ÷ 价格；每金币生命 = 生命点数 ÷ 价格。
  2. **表 2（统一排名）**：要把攻击装和生命装放进同一张榜，需要换算「1 点攻击 = 多少点生命」。
     - 生命侧：**1 点生命 = 1 点伤害的承受力**（血量就是伤害缓冲，且 30 回合按血量比例判定，+1 血直接 +1/初始生命 的比例分）。
     - 攻击侧：实测——给英雄 +20 攻击，测整局（最多 30 回合）多打多少伤害。**坑**：`resolveRoundDetailed` 的事件里 `damage` 是**攻击威力**不是实际伤害，完全格挡/势均力敌实际伤害是 0，真实值在 `effective` 字段，必须按 `effective` 取值。
     - 结果：**对手普攻时 1 点攻击 ≈ 8.23 点生命**（7 英雄均值：圣骑士 10.31、战士 11.80、牧师 8.17、狂战士 8.08、游侠 7.44、刺客 6.07、法师 5.72）；**对手全格挡时只剩 0.48**（攻击几乎白给，见下）。

### 表 1：每金币属性收益（纯除法）

| 装备 | 价格 | 攻击 | 生命 | 每金币攻击 | 每金币生命 |
|---|---:|---:|---:|---:|---:|
| 匕首 | 120 | 10 | 0 | 0.0833 | — |
| 布甲 | 100 | 0 | 120 | — | 1.200 |
| 长剑 | 300 | 26 | 0 | **0.0867** | — |
| 铁甲 | 440 | 0 | 600 | — | 1.364 |
| 命运圣剑 | 700 | 75 | 0 | **0.1071** | — |
| 巨斧 | 560 | 58 | 0 | 0.1036 | — |
| 泰坦之心 | 1100 | 0 | 3000 | — | **2.727** |
| 荆棘护盾 | 1100 | 80 | 1600 | 0.0727 | 1.455 |
| 板甲 | 800 | 0 | 1200 | — | 1.500 |

### 表 2：统一成「伤害点数」后的每金币收益（1 点攻击 = 8.23 点生命）

| 排名 | 装备 | 价格 | 属性 | 等效收益点数 | **每金币收益** |
|---|---|---:|---|---:|---:|
| 1 | 泰坦之心 | 1100 | +3000 生命 | 3000.0 | **2.7273** |
| 2 | 荆棘护盾 | 1100 | +80 攻/+1600 生命 | 2258.2 | **2.0529** |
| 3 | 板甲 | 800 | +1200 生命 | 1200.0 | 1.5000 |
| 4 | 铁甲 | 440 | +600 生命 | 600.0 | 1.3636 |
| 5 | 布甲 | 100 | +120 生命 | 120.0 | 1.2000 |
| 6 | 命运圣剑 | 700 | +75 攻 | 617.1 | 0.8815 |
| 7 | 巨斧 | 560 | +58 攻 | 477.2 | 0.8521 |
| 8 | 长剑 | 300 | +26 攻 | 213.9 | **0.7131** |
| 9 | 匕首 | 120 | +10 攻 | 82.3 | **0.6856** |

- **生命装整体碾压攻击装**：泰坦之心、板甲、铁甲、布甲这 4 件纯血装占前 5 名里的 4 席。原因是这个游戏按「当前生命 / 初始生命」判定，**血量直接换算成比分**，而攻击只有在对手不格挡时才转化成伤害。
- **攻击装里长剑 26 攻（0.7131）已经超过匕首 120 金（0.6856）**：用户这两个调整合起来，把攻击装的第一名从匕首换成了长剑。匕首若维持 130 金则只有 0.63，长剑优势更大。
- **但攻击装有一个致命前提**：对手全格挡时 1 点攻击只值 **0.48** 点生命（对手普攻时是 8.23），也就是攻击装的收益会**缩水到原来的 6%**。225 的普通格挡阈值下没有任何攻击装备能破格，只有游侠的「穿隙」还能打出一点（游侠每点攻击 2.76，其余英雄基本 0）。
- **1100 金神装还有「攒钱门槛」问题**（`game.mjs` 规则：对手选普攻或伤害技能就会打断祈福）：

  | 对手行为 | 攒到 1100 金所需回合 | 成功率 | 期间掉血（战士 1300 血） |
  |---|---:|---:|---:|
  | 全程普攻 | **30 回合都攒不够** | **0%** | 2492（直接被打死） |
  | 攻挡交替 | 14 回合 | 100% | 57 |
  | 不进攻（只格挡） | 7 回合 | 100% | −523（祈福回血 > 掉血） |

  也就是说：**对手持续进攻时你根本攒不到 1100 金**，神装只有在对手不进攻或攻挡交替时才能到手。

### 匕首降价的实测收益（130 → 120）

- **每金币属性**：攻击/金 0.0769 → **0.0833**（+8.3%）；统一口径的每金币收益 0.63 → **0.6856**（+8.3%）。
- **经济实测**（开局把 1000 金全买成匕首）：130 金时买 **7** 把（+171.3 攻），120 金时买 **8** 把（+181.4 攻），直接多 10 点攻击。
- **结论**：降价 10 金换的是「开局多一把匕首」，单位金币效率 +8.3%；但长剑改成 26 攻后（每金币 0.7131），攻击装的第一名已经是长剑。

### 长剑改 26 攻的实测收益（24 → 26）

- **每金币属性**：攻击/金 0.0800 → **0.0867**（+8.3%）；统一口径的每金币收益 0.63 → **0.7131**（+12.9%），**超过匕首成为攻击装里性价比最高的一件**。

### 仿真补充：为什么对战仿真的「每千金币得分」和属性/价格会反序

`sim/runs/calc_equipment_value.mjs` 走真实结算路径做镜像对战仿真（主指标 = `min(1, 我方终局血量比例) − min(1, 对手终局血量比例)`，7 英雄 × 9 装备 × 3 场景，每格 20000 局）。它给出的排名和属性/价格**是反的**（仿真里匕首 1.2834 > 长剑 0.8207，属性/价格里长剑 0.7131 > 匕首 0.6856）。原因是**翻盘效应**：

| 攻击加成 | 平均Δ | 胜率Δ | 每点攻击Δ |
|---:|---:|---:|---:|
| 5 | 0.1497 | 0.2310 | 0.02993 |
| 10 | 0.2314 | 0.3378 | 0.02314 |
| 26 | 0.3648 | 0.4739 | 0.01403 |
| 40 | 0.4189 | 0.4972 | 0.01047 |
| 75 | 0.5227 | 0.5084 | 0.00697 |

镜像对局里胜负由「谁先打死对方」决定，+10 攻击刚好把对局从输翻成赢（胜率Δ 0.2310 → 0.3378），而 +26 攻击多出来的部分落在"已经稳赢"的区间，边际收益接近 0（胜率Δ 到 +40 攻就饱和在 0.4972）。**仿真口径衡量的是"翻盘成功率"，不是"性价比"**，所以只作参考，不作为结论。脚本：`sim/runs/calc_attack_marginal.mjs`（曲线）、`sim/runs/calc_equipment_value.mjs`（对战仿真）。

## 2026-12-20 最终一轮训练结果（长剑 26 攻后重跑，产物 v5）

- **训练**：7 个英雄各从 v4 权重热启动 +200 更新（3 并发，128×128，lr 5e-5，policy_kl 0.05，对手池 = 池内 4 通用 + 其余 6 专精 + 狂战士规则 25% + 随机 5%），训练用时 **339 s**；随后 bot 筛选（70 个新检查点 × 2 对手 × 300 局）→ 真实对打复评（14 个候选 × (6 专精对位 + 4 通用) × 1000/1000 局）→ 全体最终排名。脚本 `sim/runs/specialist_round_all.py`，报告 `sim/runs/pool-selection/specialist-converge-v5/round1-final-*.json`。
- **最终排名（7×7 固定英雄对位 rr + 对 4 通用 gen，real = 0.5×rr + 0.5×gen，各 1000 局）**：

  | 名次（弱→强） | 英雄 | 选中检查点 | rr | gen | real |
  |---|---|---|---:|---:|---:|
  | 1 | 战士 | `specialist-v5-warrior-r1/ckpt_3380.pt` | 0.1802 | 0.9394 | 0.5598 |
  | 2 | 圣骑士 | `specialist-v5-paladin-r1/ckpt_1400.pt` | 0.3572 | 0.8331 | 0.5951 |
  | 3 | 游侠 | `specialist-v5-ranger-r1/ckpt_1520.pt` | 0.3769 | 0.8934 | 0.6351 |
  | 4 | 牧师 | `specialist-v5-priest-r1/ckpt_2260.pt` | 0.3494 | 0.9337 | 0.6416 |
  | 5 | 法师 | `specialist-v5-mage-r1/ckpt_2280.pt` | 0.6983 | 0.9114 | 0.8049 |
  | 6 | 刺客 | `specialist-v5-assassin-r1/ckpt_2100.pt` | 0.7472 | 0.9006 | 0.8239 |
  | 7 | 狂战士 | `specialist-v5-berserker-r1/ckpt_1540.pt` | 0.7907 | 0.8602 | 0.8255 |

- **与 v4 那一轮（匕首 120、长剑 24）的对比**：法师 rr 0.5822 → **0.6983**、刺客 0.7234 → **0.7472** 继续变强；狂战士 0.8535 → **0.7907**、战士 0.2412 → **0.1802** 下降。rr 是相对排名口径（对手换成了本轮新选出的最佳检查点），不能直接当绝对退步读；狂战士依然是全池最强，战士依然最弱。
- **入池**（`sim/runs/apply_final_pool.py --skip-server` + 手动重启服务）：导出 7 份 `specialist-<slug>-v5-u<update>.json`，v4 权重移入 `_retired/`，manifest 备份 `manifest.json.bak-20261220-121636`，`rule_version` = `2026-12-20-final`，`rule_note` 含「匕首 130→120；长剑攻击力 24→26」。8010 重启 **PID 23960**，`/api/selfplay` 12 个 `policyIds`（4 通用 + 7 个 `specialist-*-v5-*` + `berserker-rule`）、`policyErrors` 为空、`failures=0`。
- **测试**：`node --test` **93 项通过**；`pytest -q` **58 项通过**。
- **注意**：池内 4 个通用模型（MoE v11 / tactician v27 / tactician v24 / research r30）**始终没有重训**，仍是英雄补强规则之前训练的权重；7 个专精已按最终规则（暴击率 30%、英雄补强、技能冷却上限 5、匕首 120 金、长剑 26 攻）重训。`manifest.models_note` 已注明。

- **脚本位置说明**：本轮用到的训练、筛选、换池、性价比计算脚本都在 `sim/runs/` 下（`specialist_round_all.py`、`apply_final_pool.py`、`calc_equipment_value.mjs`、`calc_attack_marginal.mjs`、`calc_attack_ev.mjs`、`calc_skill_casts.mjs`、`calc_skill_value.mjs`、`regen_ai_baseline.py`、`dump_ai_baseline_features.mjs`），而 `sim/runs/` 被 `.gitignore` 忽略，**只在本机磁盘保留、不进仓库**；仓库里可复现的是 `game.mjs` 规则本体与 `sim/train_ppo.py`、`sim/eval.py`、`sim/export_weights.py`、`sim/merge_moe_experts.py` 等通用工具。

## 2026-12-20 专精三阶段收敛训练 + 英雄补强结论（最终报告）

- **新增能力**：`sim/eval.py` 加 `--opponent-hero`（固定对手模型英雄），用于“专精对专精”的固定英雄对位；`tests` 未受影响（pytest 58 项、node 87 项通过）。
- **三阶段专精训练**（对手池 = manifest 4 通用 + 其余 6 专精（不含自己，均匀 anchor-prob 1.0）+ 狂战士规则 25% + 随机 5%；128×128、lr 5e-5、policy_kl 0.05、每轮 200 更新）：
  1. **弱 3 循环**（`sim/runs/weak3_specialist_loop.py`，6 轮）：按 bot 口径（0.5×对规则 + 0.5×对随机，各 3000 局）选最弱 3 丢回随机池续训；6 轮里最弱 3 每轮都换（连 0/2），因为 bot 口径已饱和到 0.94–0.96、区分度不足。
  2. **真实对打收敛循环**（`sim/runs/specialist_converge_loop.py`，16 轮）：改用真实指标 **rr = 专精 7×7 固定英雄循环赛**（每对 1000 局）+ **gen = 对池内 4 个通用模型**（各 1000 局），real = 0.5×rr + 0.5×gen；每轮训练最弱 3，新检查点先 bot 口径筛前 2、再用真实对打复评决定是否刷新。
  3. **等量补训**（`sim/runs/specialist_equalize.py`，2 轮）：7 个英雄每人追加 +400 更新，排除“训练量不均”干扰。
- **最终英雄强弱（专精固定英雄对位，各 2000 局，种子 20263021）**：

  | 英雄 | 累计训练更新 | 对位 rr | 对 4 通用 gen | 血量/攻击/特性 |
  |---|---:|---:|---:|---|
  | 狂战士 | 1200 | **0.9173** | 0.9024 | 1100/90/狂怒 |
  | 刺客 | 1800 | 0.6422 | 0.9071 | 950/120/致命 |
  | 游侠 | 2000 | 0.6038 | 0.8746 | 1000/100/穿隙 |
  | 牧师 | 2600 | 0.4791 | 0.9514 | 1050/95/圣疗 |
  | 法师 | 2400 | 0.3244 | 0.9098 | 900/120/奥术专注 |
  | 圣骑士 | 1800 | 0.2702 | 0.8911 | 1200/80/守护 |
  | 战士 | 4200 | **0.2630** | 0.8467 | 1300/70/铁壁 |

  7×7 对位矩阵（行方胜率 %，存档 `sim/runs/pool-selection/specialist-converge/HERO_BALANCE_REPORT.md`）：狂战士对所有对手 84%–97%（对圣骑士 94.2、游侠 96.9、法师 85.2、牧师 97.6、刺客 84.2、战士 92.2）；战士对刺客 10.2、狂战士 7.8、游侠 12.2、牧师 22.5，只对法师 65.0。
- **结论：需要补强的是 战士、圣骑士、法师；狂战士过强需要削弱。**
  - 战士（0.2630）：攻击 70 全场最低 + 铁壁只涨格挡值；对位时 46.5% 格挡、仅 4.7% 恢复，在 30 回合「血量比例」判定下高血低输出赢不了。**建议：攻击 70→85；铁壁完全格挡时改为回血或给护甲加成。**
  - 圣骑士（0.2702）：守护只减暴击倍率，而基础暴击仅 20%，被动几乎不触发；对位 36% 格挡、12% 恢复，攻击 80 偏低。**建议：攻击 80→95；或让守护受普攻也叠层。**
  - 法师（0.3244）：生命 900 最低，比例判定容错最小；奥术专注只增技能而技能仅占 15.5%。**建议：生命 900→1000。**
  - 狂战士（0.9173）：狂怒 20 层（暴击率 +40%、倍率 +1.6）过强。**建议：上限 20→12 层或每层倍率 +0.08→+0.06。**
  - 牧师 0.4791 居中、游侠 0.6038 / 刺客 0.6422 略强：暂不动。
- **“不是模型没训到位”的三条证据**：① 训练量与最终强度反向相关（战士训 4200 次最弱、狂战士训 1200 次最强）；② 每个英雄追加等量 +400 更新后排序不变；③ 对 4 个通用模型所有专精都在 0.85–0.95（差距很小），差距只在英雄对位时出现 → 来自英雄机制本身。另与旧口径互相印证：22 回合自战对位（战士 0.102、圣骑士 0.288 最弱）、对 bots 口径（战士 0.846 最低）。
- **入池**（`sim/runs/apply_eq_to_pool.py`）：7 个新专精（`specialist-<slug>-eq-u*`）替换上一轮 weak3 专精，旧权重移入 `_retired/`，manifest 备份 `manifest.json.bak-20261220-001223`；8010 重启 PID 26792，`/api/selfplay` 12 个 `policyIds`、`policyErrors` 为空、`failures=0`。
- 产物：`sim/runs/specialist_converge_loop.py`、`specialist_equalize.py`、`specialist_final_report.py`、`apply_eq_to_pool.py`、`sim/runs/pool-selection/specialist-converge/`（HERO_BALANCE_REPORT.md + equalize-final-*.json + latest.json）、评估缓存 `sim/runs/specialist-pilot/eval-converge/`。

## 2026-12-19 最弱 3 专精循环训练（用户方案：每轮最弱 3 丢随机池重训，多轮看是否固定）

- 新脚本 `sim/runs/weak3_specialist_loop.py`：每轮按专精选型口径（**0.5×对规则 + 0.5×对随机，各 3000 局**）给 7 个英雄当前最佳专精排名取最弱 3；把这 3 个放回随机池续训 200 轮（`--specialist-hero` 固定、128×128、lr 5e-5、`policy_kl 0.05`；锚点 = manifest 4 个通用模型 + 其余 6 个专精、**不含自己**、`anchor-prob 1.0`；狂战士规则 25% + 随机 5%，无 hard opponent、无自弈）；每 20 轮保存的检查点（每英雄 10 个）先用 1000 局筛候选、前 2 名再用 3000 局复评决定是否刷新最佳；直到最弱 3 连续 2 次复排不变。设 `--max-rounds 6`。
- **6 轮明细**（综合分；括号为刷新后的最佳检查点）：

  | 轮次 | 训练前最弱 3 | 训练结果 | 复排后最弱 3 |
  |---|---|---|---|
  | 初始 | 战士 0.8140 / 狂战士 0.8601 / 牧师 0.8827 | — | — |
  | 1 | 战士 / 狂战士 / 牧师 | 战士 0.8692（u420）/ 狂战士 0.9353（u460）/ 牧师 0.9459（u420） | 战士 0.8692 / 游侠 0.8830 / 法师 0.8842 |
  | 2 | 战士 / 游侠 / 法师 | 战士 0.9043（u600）/ 游侠 0.9503（u300）/ 法师 0.9557（u440） | 刺客 0.8957 / 战士 0.9043 / 圣骑士 0.9270 |
  | 3 | 刺客 / 战士 / 圣骑士 | 刺客 0.9555（u480）/ 战士 0.9241（u720）/ 圣骑士 0.9430（u420） | 战士 0.9241 / 狂战士 0.9353 / 圣骑士 0.9430 |
  | 4 | 战士 / 狂战士 / 圣骑士 | 战士 0.9297（u900）/ 狂战士 0.9473（u620）/ 圣骑士无提升 | 战士 0.9297 / 圣骑士 0.9430 / 牧师 0.9459 |
  | 5 | 战士 / 圣骑士 / 牧师 | 战士 0.9464（u1080）/ 圣骑士无提升 / 牧师 0.9618（u580） | 圣骑士 0.9430 / 战士 0.9464 / 狂战士 0.9473 |
  | 6 | 圣骑士 / 战士 / 狂战士 | 圣骑士无提升 / 战士无提升 / 狂战士 0.9583（u760） | **圣骑士 0.9430 / 战士 0.9464 / 游侠 0.9503** |

  最终排名（3000 局/对手，±为 95% CI 半宽）：圣骑士 0.9430±0.0058 ｜ 战士 0.9464±0.0057 ｜ 游侠 0.9503±0.0055 ｜ 刺客 0.9555±0.0052 ｜ 法师 0.9557±0.0052 ｜ 狂战士 0.9583±0.0050 ｜ 牧师 0.9618±0.0048。6 轮里最弱 3 集合每轮都变（连续不变 0/2，触发 6 轮上限停止）。
- **对「是不是英雄弱」的交叉验证**（最终 7 个专精固定各自英雄，对池内 4 个通用模型各 2000 局、温度 1.0、seed 20263011，见 `sim/runs/pool-selection/weak3/pool-crosscheck.json`）：游侠 **0.5433** ｜ 牧师 0.6666 ｜ 法师 0.7209 ｜ 圣骑士 0.7328 ｜ 刺客 0.7513 ｜ 战士 0.7765 ｜ 狂战士 **0.8815**。与 bot 口径的最弱 3（圣骑士/战士/游侠）只有游侠重合。
- **入池前池联赛对比**（`sim/runs/weak3_league_compare.py`：旧 r30 vs 新 weak3 都固定各自英雄，对池内 4 个通用模型各 2000 局，种子 20263011；存档 `sim/runs/pool-selection/weak3/league-compare.json`）：

  | 英雄 | 旧对通用 | 新对通用 | 联赛Δ | 旧 bot 综合 | 新 bot 综合 |
  |---|---|---|---|---|---|
  | 狂战士 | 0.3625 | **0.8815** | +0.5190 | 0.8601 | 0.9583 |
  | 战士 | 0.3446 | **0.7765** | +0.4319 | 0.8140 | 0.9464 |
  | 刺客 | 0.4405 | **0.7513** | +0.3108 | 0.8957 | 0.9555 |
  | 圣骑士 | 0.4278 | **0.7328** | +0.3050 | 0.9270 | 0.9430 |
  | 法师 | 0.4434 | **0.7209** | +0.2774 | 0.8842 | 0.9557 |
  | 牧师 | 0.4113 | **0.6666** | +0.2554 | 0.8827 | 0.9618 |
  | 游侠 | 0.3460 | **0.5433** | +0.1973 | 0.8830 | 0.9503 |

  7 英雄平均 **旧 0.3966 → 新 0.7247（+32.8pp）**，7/7 全部变强。用户口径：真实对打 60–70% 才是正常区间（旧版 ~40% 偏弱，新版均值 72.5%、区间 54–88% 基本落在正常范围，不追求更高的 bot 饱和分）。
- **结论**：① 最初的最弱 3 是**没训到位**而非英雄弱——被训到的专精普遍涨 1.6–7.5pp（战士 6 轮累计 0.8140→0.9464、狂战士 0.8601→0.9583、牧师 0.8827→0.9618、游侠 0.8830→0.9503、法师 0.8842→0.9557、刺客 0.8957→0.9555、圣骑士 0.9270→0.9430）；② 7 个专精全部至少重训一次后，综合分极差从 11.3pp 缩到 **1.9pp**，前 5 名差距 1.3pp、相邻名次差距 0.3–0.5pp（小于 3000 局评估的 95% CI 半宽 ≈0.5pp），排名已被噪声和 bot 口径饱和主导；③ 饱和信号：圣骑士 0.9430 在第 4/5/6 轮连续 3 次续训都无提升，战士 0.9464 第 6 轮无提升，游侠/法师/刺客各只重训过 1 次；④ 换真实对打口径（对 4 个通用模型）排序完全不同，但**7 个英雄新旧对比全部大幅变强（平均 +32.8pp）**，说明旧专精确实训得不够，而不是不能用 bot 口径断言英雄本身弱；⑤ 待用户确认是否把 7 个新专精全部换入随机池（截至本记录 manifest/线上未改）。
- 产物：`sim/runs/weak3_specialist_loop.py`、`sim/runs/weak3_pool_crosscheck.py`、`sim/runs/weak3_league_compare.py`、`sim/runs/pool-selection/weak3/weak3-latest.json`（含逐轮明细与全部候选评分）、`weak3-round-1..6.json`、`pool-crosscheck.json`、`league-compare.json`、评估缓存 `sim/runs/specialist-pilot/eval-weak3/`、`eval-weak3-pool/`。

## 2026-12-19 英雄强弱诊断（balance_check.py 适配 10 维购买头 + 30 回合，跑 7×7 英雄对位循环赛）

- `sim/runs/balance_check.py` 适配：items 加「板甲」（9 件）、item_prices 改当前值、buy_counts 9→10、item_counts 8→9、endings 的 22 回合文案改 30。
- 运行：`--model sim/runs/moe-v11-merged/ckpt_merged.pt --combos sim/combos.json --reps 2 --temperature 1.0`，共 3528 局（42 构筑 × 42 构筑 × 2 轮，座位对称）。存档 `sim/runs/pool-selection/balance-r30-v11.json`。
- **自博弈英雄得分（双方都用 v11，温度 1.0；总和=3.5，均值 0.5）**：狂战士 **0.835** ｜ 刺客 0.745 ｜ 法师 0.533 ｜ 游侠 0.532 ｜ 牧师 0.465 ｜ 圣骑士 0.288 ｜ 战士 **0.102**。极差 73.3pp。
  - 战士对所有英雄 0.00–0.15（几乎全输）；狂战士对所有英雄 0.78–1.00（全胜）；刺客只输狂战士（0.22）；圣骑士只赢战士（0.85）。
  - 技能得分：毁灭斩 0.579 > 旋风斩 0.546 ≈ 雷霆击 0.540 ≈ 火球术 0.522 > 冰爆 0.408 ≈ 沐浴神光 0.404。
- **环境特征**：3528 局里 3521 局打满 30 回合按血量比例判定（KO 仅 6、平局 1）；行动占比 heal 39.9% / attack 27.8% / skill 17.7% / block 13.1% / pray 1.5%；购买只有布甲 68%、板甲 31%，**一件武器都不买**。也就是说当前版本自博弈的均衡是“治疗+护甲拖满 30 回合比血”——狂怒（掉血叠暴击）、致命（攻击 ×1.1）类收益高；守护（只减暴击）与铁壁（只加格挡）在这个均衡里几乎没收益。
- **与“对 bots”口径的差别**：对随机（4 通用模型平均）战士 0.846 最低、其余 0.94–0.96；对狂战士规则圣骑士 0.933 最高、战士 0.662 最低（对手固定狂战士，圣骑士守护减免暴击天然克制它，不能当通用英雄强度）。三套口径一致的是：**战士最弱**；自博弈里 **狂战士/刺客最强，圣骑士只赢战士**。

## 2026-12-19 按“模型池 + 专精训练 MoE”重做：7 专精重训入库、MoE v11 合并入池（12 内部对手）

- **背景（用户反馈）**：30 回合重训后的 `v10-moe-u3400` 在真人对局里显得“笨”：对牧师时刺客专家 99–100% 只选普攻（JS 概率与 Python 重放一致，非运行时 bug；22 回合时代的 MoE v4/v6 在同一局面也是 96–99% 普攻，而 tactician 系会放火球术），而且被连续格挡也不改；另一局圣骑士第 19–30 回合连续格挡等血量比例判定。用户重申训练路线：**模型池对打（多个风格）、MoE 由多个专精模型训练来掌握各英雄、大参数模型（256×256 tactician）靠参数量提性能**。
- **7 个专精按 30 回合规则重训**（`sim/runs/specialist-<slug>-r30`，从 `round30-research-new/ckpt_0060.pt` 128×128 续训 240 轮；对手池=6 个 30 回合通用模型（均匀）+ 狂战士规则 25% + 随机 5%；policy_kl 0.05；保存间隔 20 → 候选 u080…u300）。`sim/select_specialists.py` 已切到新目录/参考（REF=v10-moe-u3400，eval 缓存 `sim/runs/specialist-pilot/eval-r30`，默认 updates 80…300）。入选 7 个：

  | 英雄 | 检查点 | 对规则 | 对随机 | 综合 |
  |---|---|---|---|---|
  | 圣骑士 | specialist-paladin-r30-u260 | 0.967 | 0.879 | 0.923 |
  | 游侠 | specialist-ranger-r30-u240 | 0.899 | 0.889 | 0.894 |
  | 法师 | specialist-mage-r30-u280 | 0.883 | 0.9025 | 0.8927 |
  | 狂战士 | specialist-berserker-r30-u300 | 0.9155 | 0.8065 | 0.861 |
  | 牧师 | specialist-priest-r30-u220 | 0.868 | 0.921 | 0.8945 |
  | 刺客 | specialist-assassin-r30-u280 | 0.901 | 0.891 | 0.896 |
  | 战士 | specialist-warrior-r30-u220 | 0.784 | 0.865 | 0.8245 |

  已 `select_specialists.py --apply`：7 个权重导出到 `sim/weights/pool/specialist-*-r30-u*.json`，写入 `manifest.specialists`。
- **MoE v11（逐英雄用专精池训练专家头后合并）**：驱动 `sim/runs/run_moe_experts_r30.py`。基线 `round30-v10-moe/ckpt_3400.pt`；每个英雄单独 `--moe --moe-freeze-trunk --specialist-hero <英雄>`，对手池 = **7 个新专精 + v10-u3360 / v26-u660 / v24-u930 / r30-research-u060**（均匀，anchor-prob 1.0）+ 狂战士规则 25% + 随机 5%，260 轮，lr 5e-5，policy_kl 0.05；7 个都完成（约 275 s/个，训练 win 0.87–0.96，显著高于联合训练的 0.70–0.80）。用 `merge_moe_experts.py` 合并成 `sim/runs/moe-v11-merged/ckpt_merged.pt`；Python/JS 对拍通过（误差 5e-7）。
  - 整模型评估：**对规则 0.845 / 对随机 0.950 / 综合 0.8975**（v10 是 0.802 / 0.919 / 0.8605）；质量门仍只有自战 hero_spread 未过，口径未改。
  - 池联赛（8 个对手双向各 1000 局）：**平均 0.8528**（vs v26-u660 0.974、vs 圣骑士/法师/刺客专精 0.933/0.921/0.899、vs v24-u930 0.774、vs v10-u3400 0.677、vs v10-u3360 0.654）；正面对战 v11 vs v10-u3400 = **0.677**、vs v26-u660 = **0.974**。
- **入池**（`sim/runs/apply_moe_v11_to_pool.py`）：`v11-moe-u3660` 取代 `v10-moe-u3400`（其权重移入 `_retired/`）；manifest 备份 `manifest.json.bak-20261219-193927`。随机池现为 **12 个内部对手**：4 通用（v11-moe-u3660、v26-tactician-u660、v24-tactician-u930、r30-research-u060）+ 7 专精 + berserker-rule。
- **线上验证**：8010 重启（新 PID 43600，错误日志为空）；`/api/selfplay` 的 12 个 `policyIds` 无 `policyErrors`，`failures=0`。
- **大参数 tactician v27**：`sim/runs/round30-v27-tactician`（256×256，从 v26-u660 续训 300 轮到 u960；对手池 = v11-moe-u3660 / v24-u930 / r30-research-u060 / 7 专精 / v10-u3360，均匀 + 狂战士规则 25% + 随机 5%）。最佳 **v27-tactician-u870 = 对规则 0.833 / 对随机 0.940 / 综合 0.8865**（v26 是 0.820 / 0.858 / 0.839）；池联赛 0.7408（8 对手：vs v26 0.9235、vs 三专精 0.92 左右、vs v11-moe 0.5465、vs v10 系列 0.54–0.60）；正面对战 vs v26 = **0.9235**。该局面（刺客+火球术 vs 牧师+沐浴神光）放技能 0.85，不再只会普攻。已用 `sim/runs/apply_v27_to_pool.py` 入池替换 `v26-tactician-u660`（manifest 备份 `manifest.json.bak-20261219-195011`），8010 重启 PID 39204，12 个 `policyIds`、`policyErrors` 为空。
- **结论**：按“专精 → MoE 专家头 → 合并”路线重训的 **MoE v11 是当前池内最强（联赛 0.8528）**，大参数 tactician v27（0.8865 标准分、联赛 0.7408）紧随其后且与 v11 正面五五开（0.5465 vs 0.4535）。
- **测试**：`node --test` 87 项通过；`pytest -q` 58 项通过。
- 产物：`sim/runs/specialist-*-r30`、`sim/runs/moe-v11-expert-*`、`sim/runs/moe-v11-merged`、`sim/runs/pool-selection/specialists-20261219-192556.json`、`sim/runs/pool-selection/moe-v11-merged/latest.json`、`sim/runs/pool-selection/league/r30-v11-merged-summary.json`、`sim/runs/pool-selection/head-to-head/v11merged-vs-*.json`。

## 2026-12-19 决胜回合 22 → 30 + AI 最后两轮禁祈福 + 全池重训

- **规则改动**：`game.mjs` 的 `MAX_ROUNDS` 由 22 改为 **30**（血量比例判定文案同步）；`README.md` / `public/index.html` / `HANDOFF.md` / `main.py` / `hero_battle.py` 同步。
- **AI 行动掩码**：用户确认落地为「上限 30 回合，AI 从第 29 回合起禁祈福（最后两轮）」。`sim/hb-env.mjs` 的 `buildActionMask` 改为 `round >= MAX_ROUNDS - 1`（即第 29、30 回合禁祈福），服务端与训练环境共用。测试同步（`tests/hb-env.test.mjs`、`tests/ai.test.mjs`：第 28 回合可祈福、第 29/30 回合不可）。
- **模型必须重训**：观测的 `round_norm = round / MAX_ROUNDS` 从 `round/22` 变为 `round/30`，旧权重尺度失配且对局长度变了。实测旧池权重在 30 回合规则下：`v23-tactician-u900` 对规则 0.951 → **0.643**、对随机 0.958 → 0.9415；`v8-moe-u2640` 对规则 0.947 → **0.669**、对随机 0.859 → 0.824。规则教师脚本（`scripted_berserker`、`scripted_paladin`、`scripted_counter`、`scripted_prayer`）的 `max_rounds` 默认值与 `round_norm` 反推除数同步改为 30。
- **重训（全部沿用池式训练口径：10 个模型随机池、无固定强对手、无自弈；规则对手 15–25% + 随机 5%）**：
  | 训练目录 | 起点 | 轮数 | 最佳检查点（规则/随机/综合） |
  |---|---|---:|---|
  | `round30-v9-moe` | v8 u2640 | 400 | v9-moe-u3040 = 0.799 / 0.893 / 0.846 |
  | `round30-v24-tactician` | v23 u900 | 300 | v24-tactician-u930 = 0.741 / 0.955 / 0.848 |
  | `round30-v25-tactician` | v19 u390 | 300 | v25-tactician-u420 = 0.786 / 0.959 / 0.872 |
  | `round30-research-new` | research u050（128×128 结构） | 250 | r30-research-u060 = 0.796 / 0.888 / 0.842 |
  | `round30-v10-moe` | v9 u3040（规则 25%） | 400 | **v10-moe-u3400 = 0.802 / 0.919 / 0.8605**（联赛 0.7192） |
  | `round30-v26-tactician` | v25 u420（规则 25%） | 300 | **v26-tactician-u660 = 0.820 / 0.858 / 0.839**（联赛 0.6074） |
- **30 回合下的新常态**：对 `berserker-rule` 几乎全部打满 30 回合（`mean_rounds ≈ 29.997`），由血量比例判定；对随机 `mean_rounds ≈ 24.5`。因此对规则分数从 22 回合时代的 ~0.95 落到 0.74–0.84 区间。
- **池联赛（30 回合，8 个对手双向各 1000 局取均值）**：v10-u3400 0.7192、v10-u3360 0.7095、v26-u660 0.6074、v24-u930 0.4370、v25-u420 0.2391、research-u060 0.2056。存档 `sim/runs/pool-selection/league/r30-*.json`。
- **新池**（脚本 `sim/runs/apply_rule30_pool.py`）：随机池仍是 5 个内部对手——`v10-moe-u3400`（MoE）、`v26-tactician-u660`、`v24-tactician-u930`、`r30-research-u060`、`berserker-rule`。旧 22 回合规则的四份权重（`v8-moe-u2640`、`v23-tactician-u900`、`v19-tactician-u390`、`v12-research-u050`）移入 `sim/weights/pool/_retired/`；manifest 备份 `manifest.json.bak-20261219-190431`，新增 `rule_rounds: 30` 与 `rule_note`。
- **线上验证**：8010 服务重启（新 PID 37660，错误日志为空）；`/api/selfplay` 的 `policyIds` = 5 个新对手、`policyErrors` 为空；真实互搏抽到 `v24-tactician-u930 vs berserker-rule`，v24 获胜且 `rounds=30`、`failures=0`。建房 `/api/state` 返回 `meta.maxRounds=30`、规则文案含「30 回合」。
- **测试**：`node --test` 87 项通过；`pytest -q` 58 项通过。

## 2026-12-19 池式训练第二轮（v23 tactician / v8 MoE）+ 强化模型入池（最终状态）

- **第二轮池式训练**（对手池同样不含固定强对手、不含自弈）：
  - `sim/runs/pool-v23-tactician-pool2`：v22 u750 起 300 轮（到 u1050），对手池 11 个模型（含 moe-v7 u1880/u2240、moe-v6 u1840、v19/v20/v21/v21b、research u050/u110、moe-v4/v5），规则 15% + 随机 5%。
  - `sim/runs/pool-v8-moe-pool2`：v7 u2240 起 400 轮（到 u2640），对手池 11 个模型（moe-v4/v5/v6 u1800·u1840、v19/v20/v21、v22 u690/u750、v21b、research u050），规则 15% + 随机 5%。
- **标准分**（对规则/对随机各 1000 局）：v23 最佳 u870 = 0.966/0.960/0.963、u1020 = 0.905/0.957/0.931；v8 最佳 u2320 = 0.968/0.889/0.928。**依旧没有超过各自起点**，印证“对规则/对随机”已饱和。
- **池联赛最终排名**（同一 8 对手集合，双向各 1000 局取均值，可跨轮对比）：
  | 候选 | 池平均分 | vs v19 | vs v20 | vs v21 u480 | vs moe-v4 | vs moe-v5 | vs moe-v6 u1840 | vs research u050 |
  |---|---|---|---|---|---|---|---|---|
  | **MoE v8 u2640** | **0.7677** | 0.920 | 0.917 | 0.893 | 0.659 | 0.704 | 0.481 | 0.964 |
  | MoE v8 u2480 | 0.7527 | 0.903 | 0.899 | 0.867 | 0.664 | 0.694 | 0.433 | 0.964 |
  | MoE v7 u2240 | 0.7366 | 0.896 | 0.895 | 0.867 | 0.659 | 0.694 | 0.323 | 0.961 |
  | tactician v23 u1020 | 0.6906 | 0.862 | 0.859 | 0.796 | 0.583 | 0.498 | 0.303 | 0.966 |
  | tactician v23 u900 | 0.6783 | 0.835 | 0.833 | 0.737 | 0.626 | 0.520 | 0.226 | 0.966 |
  | tactician v22 u750 | 0.6665 | 0.809 | 0.820 | 0.683 | 0.651 | 0.570 | 0.120 | 0.965 |
  | v21 u480（上一版线上） | 0.6115 | 0.656 | 0.648 | 0.500 | 0.680 | 0.605 | 0.114 | 0.942 |
  | moe-v4（上一版线上） | 0.5015 | 0.223 | 0.216 | 0.320 | 0.500 | 0.450 | 0.710 | 0.981 |
- **直接对决**：v8 u2640 vs v23 u900 = **0.654**；v8 u2640 vs v22 u750 = **0.910**。**池式训练出来的 MoE v8 目前是池内最强（联赛 0.7677），并且首次压过 tactician 系。**
- **最终入池**（脚本 `sim/runs/apply_pool_final.py`）：`v8-moe-u2640` 取代 `moe-v4-allheroes`，`v23-tactician-u900` 取代 `v21-tactician-u480`；随机池仍为 **5 个内部对手**：`v8-moe-u2640`、`v23-tactician-u900`、`v19-tactician-u390`、`v12-research-u050`、`berserker-rule`。manifest 备份 `manifest.json.bak-20261219-180843`，两份退役权重移到 `sim/weights/pool/_retired/`；manifest 新增 `league_selection` 说明主指标改为池联赛。
- **线上验证**：8010 服务重启（旧 PID 34032 → 新 PID **41656**，错误日志为空）；`/api/selfplay` 返回 5 个 `policyIds`（v8-moe-u2640、v23-tactician-u900、v19-tactician-u390、v12-research-u050、berserker-rule）、`policyErrors` 为空；真实互搏已抽到 `v12-research-u050 vs v23-tactician-u900`，v23 获胜，`failures=0`。
- **已知取舍**：v8 对随机只有 0.859（低于 0.92 门槛），因为它是在“打败一群模型”的目标下训出来的；真人若感觉 MoE 席位变简单，可把 `v8-moe-u2640` 换回 `moe-v4-allheroes`（在 `_retired/` 里，恢复只需改 manifest + 搬回文件）。
- **回归**：`node --test` 87 项通过；`pytest -q` 58 项通过。
- **提交与推送**：commit `f35b08d`（119 个文件）已推到 GitHub `main`（远端 sha f35b08dd7e82ecc9398e9e612b4ab744eb25f6be）。**本机 git 的坑**：全局曾设 `http.sslBackend=openssl`，而这版 Git 只支持 schannel，表现为 `fatal: Unsupported SSL backend 'openssl'` 或连接重置；已改为 `schannel`（`git config --global http.sslBackend schannel`）。若 HTTPS 仍不通，改走 SSH 443：
  ```powershell
  git -c core.sshCommand="ssh -p 443 -o Hostname=ssh.github.com -o IdentitiesOnly=yes -o BatchMode=yes -i C:/Users/31936/.ssh/id_temp" push git@ssh.github.com:zwj-3193655211/HeroBattle.git main:main
  ```
  （密钥 `id_temp` 已注册在本机 GitHub 账号，`~/.ssh/config` 里的 `github.com` 主机名同样指向它。）
- 产物：`sim/runs/pool_league.py`（池联赛工具）、联赛存档 `sim/runs/pool-selection/league/*-summary.json`、评估存档 `sim/runs/pool-selection/pool-v22-tactician-pool-latest.json`、`pool-v7-moe-pool-latest.json`、`pool-v23-tactician-pool2-latest.json`、`pool-v8-moe-pool2-latest.json`；日志 `sim/runs/pool-v2*-train.log`、`eval-v2*.log`。

## 2026-12-19 池式训练（用户纠正口径：对手必须是"一片随机池"，不是单个强对手/自弈）+ 池联赛指标

- **用户纠正**：模型训练不应专门和某一个模型对打，也不该只和自己打，而应和**一片随机池的模型**对打。按此重做训练配方。
- **训练配方（池式）**：`--anchors` 给 10 个模型（线上池模型 + 近期最强历史模型，剔除 learner 自己的起点），`--anchor-prob 1.0`（均匀抽取，**自弈快照出场率为 0**），`--hard-opponent` 完全不用；狂战士规则 15% + 随机 5%；combos 探索 0.2；开 `--adaptive-heroes`（floor 0.5）。tactician 侧 learner 固定 0 号座位（线上人机对战里 AI 就在对面座位，与线上一致）。
  - Track A `sim/runs/pool-v22-tactician-pool`：v21 u480 起 300 轮，对手池 = moe-v4 / moe-v5 u1280 / moe-v6 u1840 / v19 u390 / v20 u450 / v21b u1050 / research u050·u070·u110·u140，lr 3e-5。
  - Track B `sim/runs/pool-v7-moe-pool`：moe-v6 u1840 起 400 轮，对手池同上但不含自己的起点 v6 u1840，lr 5e-5。
- **标准分（对规则/对随机各 1000 局）两边都没突破起点**：v22 最佳仍是 u480 的 0.976/0.978/0.977（u690 0.964、u750 0.962）；v7 最佳仍是 u1840 的 0.980/0.914/0.947，之后一路下滑到 u2080 的 0.896。**说明"对规则/对随机"这个指标已经饱和，不能用来比真实强度。**
- **新增池联赛指标** `sim/runs/pool_league.py`：候选对 8 个池内模型各双向 1000 局取均值，结果存 `sim/runs/pool-selection/league/<tag>-summary.json`。
  | 候选 | 池平均分 | vs v19 | vs v20 | vs v21 u480 | vs moe-v4 | vs moe-v5 | vs moe-v6 u1840 | vs research u050 |
  |---|---|---|---|---|---|---|---|---|
  | **MoE v7 u2240** | **0.7366** | 0.896 | 0.895 | 0.867 | 0.659 | 0.694 | 0.323 | 0.961 |
  | tactician v22 u750 | 0.6665 | 0.809 | 0.820 | 0.683 | 0.651 | 0.570 | 0.121 | 0.965 |
  | tactician v22 u690 | 0.6618 | 0.806 | 0.810 | 0.695 | 0.647 | 0.561 | 0.098 | 0.970 |
  | MoE v7 u1880 | 0.6383 | 0.924 | 0.915 | 0.899 | 0.379 | 0.408 | 0.403 | 0.966 |
  | v21 u480（线上 tactician） | 0.6115 | 0.656 | 0.648 | 0.500 | 0.680 | 0.605 | 0.114 | 0.942 |
  | moe-v4（线上 MoE） | 0.5015 | 0.223 | 0.216 | 0.320 | 0.500 | 0.450 | 0.710 | 0.981 |
- **结论**：① 池式训练确实把两边都推高了——tactician 从 0.6115 → 0.6665，MoE v7 达到 0.7366（池内最强），而且 v7 把对 v19/v20/v21 的胜率从 0.66/0.65/0.50 拉到 0.90/0.90/0.87；② 线上现有的 `moe-v4` 在联赛里只有 0.5015（对 v19/v20 仅 0.22），是池里最弱的一环；③ 代价：对规则/对随机的标准分下降（v7 u2240 随机 0.894、v22 u750 0.962），"打败一群模型"与"打败规则/随机"不是同一件事，以后应以池联赛为主指标；④ 池联赛同样有非传递性：v6 u1840 只输给 v7 u2240（0.323）却能压制 v19/v20/v21（0.89–0.91）。
- 第二轮池式训练（把 v7/v22 放进对手池）已在跑：`sim/runs/pool-v23-tactician-pool2`（v22 u750 起 300 轮）、`sim/runs/pool-v8-moe-pool2`（v7 u2240 起 400 轮）。
- 产物：`sim/runs/pool_league.py`、联赛存档 `sim/runs/pool-selection/league/`、评估存档 `sim/runs/pool-selection/pool-v22-tactician-pool-latest.json`、`pool-v7-moe-pool-latest.json`；日志 `sim/runs/pool-v22-train.log`、`pool-v7-train.log`、`eval-v22.log`、`eval-v7.log`。

## 2026-12-19 v21 续训 b 段（u750→u1050）：确实翻过 MoE v6，但又变成只克制 v6 的专精模型

- 用户说“继续训练”：从 v21 u750 起对 MoE v6 u1840 再训 300 轮（`sim/runs/coevolution-v21b-tactician-vs-moe-v6`，ckpt_0750…1050，seed 20262927，其余配方不变）。
- **对 v6 u1840 的胜率轨迹**（双向各 1000 局，温度 1.0）：u750 0.481 → **u780 0.511（首次翻过）** → u810 0.499 → u840 0.568 → u870 0.739 → u900 0.803 → u930 0.812 → u960 0.837 → u990 0.855 → **u1020 0.861（峰值）** → u1050 0.859。训练指标 win 也从 ~0.65 升到 0.86–0.90。
- **标准分**：u1050 = 对规则 0.966 / 对随机 0.965 / 综合 0.965（spread 0.321）；u960 0.949/0.972/0.960（跨过门随机 0.972）。均低于 v21 u480 的 0.97675，但都远未崩。
- **但 u1050 是只克制 v6 的专精模型**（正面对战 A=v21b u1050）：
  | 对局 | v21b u1050 | 对方 |
  |---|---|---|
  | vs v6 u1840 | **0.859** | 0.141 |
  | vs v6 u1400 | **0.794** | 0.206 |
  | vs v19 u390 | 0.142 | **0.858** |
  | vs v20 u450 | 0.158 | **0.842** |
  | vs v21 u480（池内版） | 0.253 | **0.747** |
  | vs moe-v5 u1280 | 0.305 | **0.695** |
  | vs moe-v4 | 0.387 | **0.613** |
- **结论**：① 继续对 v6 训练确实能翻过 v6（u780 起 51%，u900 起 80%+），且标准分仍能维持 0.965；② 但翻过之后模型变成“专打 v6”，反而被 v19/v20/v21 u480 与旧 MoE v4/v5 反过来压制（14%–39%）；③ 再次证明这是**循环克制**而不是单调变强——**标准分与正面综合最稳的仍是池内的 v21-tactician-u480（0.97675）**，随机池不需要为 u1050 改动。
- 产物：`sim/runs/coevolution-v21b-tactician-vs-moe-v6`（ckpt_0780…1050.pt）、评估存档 `sim/runs/pool-selection/coevolution-v21b-tactician-vs-moe-v6-latest.json`、对战 `sim/runs/pool-selection/head-to-head/v21bu*-vs-*.json`；日志 `sim/runs/coevolution-v21b-train.log`、`sim/runs/eval-v21b.log`。

## 2026-12-19 v21-tactician-u480 入池（替换 v12-research-u110，仍 5 个内部对手）

- 用户决定：更新随机池。按卡片方案用 **v21-tactician-u480**（综合 0.97675，全部模型最高）替换 `v12-research-u110`（综合 0.96、未过质量门）。
- 执行：`sim/runs/apply_v21_to_pool.py` 导出 `sim/weights/pool/v21-tactician-u480.json`（821 KB），改写 manifest：`models` 按综合分排序为 v21-tactician-u480（0.9768）、moe-v4-allheroes（0.9715）、v19-tactician-u390（0.967）、v12-research-u050（0.9595）；`v12-research-u110.json` 移入 `_retired/`；manifest 备份 `manifest.json.bak-20261219-162026`。
- 线上验证：8010 服务已重启（旧 PID 32248 → 新 PID **34032**，日志 `sim/runs/server-8010-pool.log/.err.log`，错误日志为空）；`/api/selfplay` 返回 5 个 `policyIds`（v21-tactician-u480、moe-v4-allheroes、v19-tactician-u390、v12-research-u050、berserker-rule）、`policyErrors` 为空；后台互搏首局抽到 `berserker-rule vs v21-tactician-u480`，v21 获胜（22 回合），`failures=0`。
- 说明：v21 在 manifest 里 `gate_passed: false` 仍只是自战口径 `hero_spread` 未过（0.640），口径未改；v6 u1840 未入池（标准分 0.947，随机 0.914 跌破 0.92 门）。README 随机池描述同步为 MoE 全英雄 + 2 战术家 + 1 通用研究 + 规则。

## 2026-12-19 第三轮（v6 训 v21 tactician）：标准分新高 0.977，但仍打不过 v6；训练能逼近五五开

- 用户选择：开第三轮，用 MoE v6 训 tactician v21。
- **v21 训练**（`sim/runs/coevolution-v21-tactician-vs-moe-v6`，从 v20 u450 续训 300 轮至 750，配方同 v19/v20 但 `--hard-opponent` = MoE v6 u1840、45%，规则 25%、research 锚点 0.4、随机 0.1，lr 3e-5，seed 20262926）：训练指标 win 从 ~0.75 掉到 ~0.65。
- **标准分**：**最佳 v21-tactician-u480 = 对规则 0.976 / 对随机 0.978 / 综合 0.977**（全部模型新高，超过 moe-v4 的 0.9715 与 v20 u450 的 0.970）；u450 0.970、u540 0.958、u570 0.951，之后单调下滑到 u750 的 0.922（随机 0.919）。质量门仍只挂自战口径 `hero_spread`（u480 = 0.640）。
- **正面对战（双向各 1000 局，温度 1.0）**：
  | 对局 | A 综合 | B 综合 |
  |---|---|---|
  | v21 u480 vs v6 u1840 | 0.114 | **0.886** |
  | v21 u480 vs v6 u1400 | 0.108 | **0.892** |
  | v21 u480 vs v20 u450 | **0.648** | 0.352 |
  | v21 u480 vs v19 u390 | **0.656** | 0.344 |
  | v21 u480 vs moe-v4 | **0.680** | 0.320 |
  | v21 u480 vs moe-v5 u1280 | **0.605** | 0.395 |
- **v21 对 v6 u1840 的训练轨迹**（越训越能打，但标准分越掉）：u450 0.089 → u480 0.114 → u510 0.153 → u540 0.224 → u570 0.295 → u600 0.335 → u630 0.364 → u660 0.391 → u690 0.393 → u720 0.433 → **u750 0.481**（仍未翻过，已接近五五开；此时综合 0.922）。
- **结论**：① v21 u480 是当前**标准分最强**的模型（0.977），并且正面压制 v19/v20/v4/v5（60%–68%）；② 但它仍然被 v6 u1840 以 88.6% 压制——在 v6 当 45% 对手训练了 300 轮也没能反制，只是把差距从 8.9% 磨到 48.1%（u750），代价是标准分掉到 0.922；③ 循环克制进一步扩大：v6 > v21 ≈ v20/v19 > v5/v4 > v6。
- 随机池未改动（仍是 moe-v4-allheroes + v19-tactician-u390 + v12-research-u050/u110 + berserker-rule）；v21 u480 是否入池（可替换 u110 或 u050）、是否继续把 v21 训到能翻过 v6，待用户决定。
- 产物：`sim/runs/coevolution-v21-tactician-vs-moe-v6`（ckpt_0450…0750.pt）、评估存档 `sim/runs/pool-selection/coevolution-v21-tactician-vs-moe-v6-latest.json`、对战 `sim/runs/pool-selection/head-to-head/v21u*-vs-*.json`；训练日志 `sim/runs/coevolution-v21-train.log`、评估日志 `sim/runs/eval-v21.log`。

## 2026-12-19 第二轮共生训练（v20 tactician / MoE v6）：MoE 正面反超，形成石头剪刀布

- 用户问：继续训练，MoE 会不会再次超过 tactician？
- **Track A：tactician v20**（`sim/runs/coevolution-v20-tactician-vs-moe-v5`，从 v19 u390 续训 300 轮，配方同 v19 但 `--hard-opponent` 换成 MoE v5 u1280、45%）：**最佳 v20-tactician-u450 = 对规则 0.966 / 对随机 0.973 / 综合 0.970**（v19 u390 是 0.967，**+0.3pp，基本到顶**）。正面对战：v20 vs v19 = 0.495 : 0.505（无差异）；v20 vs moe-v5 = 0.705（v19 是 0.685）；v20 vs moe-v4 = 0.785（v19 是 0.777）。
- **Track B：MoE v6**（`sim/runs/moe-v6-vs-tactician-v19`，从 v5 u1280 续训 600 轮，配方同 v5 但 `--hard-opponent` 换成 v19 u390、35%）：**标准分没有任何检查点超过起点 u1280（0.970/0.966/0.968）**；训练越久随机分越低，最佳剩余检查点 u1840 = 对规则 0.980 / 对随机 0.914 / 综合 0.947（随机跌破 0.92 门、自战 spread 0.735）。随机分下滑轨迹：u1280 0.966 → u1360 0.945 → u1840 0.914。
- **正面对战（双向各 1000 局，温度 1.0，同 v19 评估口径）**：
  | 对局 | A 综合 | B 综合 |
  |---|---|---|
  | v19 vs v6 u1360（训练 80 轮） | 0.140 | **0.860** |
  | v19 vs v6 u1400 | 0.081 | **0.919** |
  | v19 vs v6 u1840（规则分峰值） | 0.095 | **0.905** |
  | v19 vs v6 u1880（末检查点） | 0.090 | **0.911** |
  | v20 u450 vs v6 u1840 | 0.089 | **0.911** |
  | v6 u1840 vs moe-v4 | 0.290 | **0.710** |
  | v6 u1840 vs moe-v5 u1280 | 0.304 | **0.696** |
  | v6 u1400 vs moe-v4 / v5 | 0.323 / 0.369 | **0.677 / 0.631** |
- **结论**：① **正面对打：MoE 确实再次超过 tactician，而且很彻底**——从第 80 轮（u1360）起就 86% 压制 v19，最终稳定在 ~90%，连新训的 v20 也 91% 打不过它。② **标准分：没有超过**——v6 为专打 v19 牺牲了对随机（0.966→0.914），综合最高仍是起点 u1280 的 0.968，低于 v4 0.9715 和 v19/v20 的 0.967/0.970。③ **形成石头剪刀布循环**：tactician（v19/v20）> 旧 MoE（v5/v4）约 70–78%，MoE v6 > tactician 约 90%，MoE v4/v5 > v6 约 60–71%——不存在单一"最强"。④ tactician 侧 v20 已经到平台（标准分 +0.3pp、对 v19 五五开）。
- 质量门仍然只挂自战口径 `hero_spread`（v20 u450 = 0.670、v6 u1840 = 0.735），口径未改；v6 u1840 另外随机 0.914 < 0.92 门。
- 随机池未改动（仍是 moe-v4-allheroes + v19-tactician-u390 + v12-research-u050/u110 + berserker-rule）；v6 u1840 是否入池、是否开第三轮（用 v6 训 v21 tactician）待用户决定。
- 产物：`sim/runs/coevolution-v20-tactician-vs-moe-v5`（ckpt_0450.pt）、`sim/runs/moe-v6-vs-tactician-v19`（ckpt_1280…1880.pt）、评估存档 `sim/runs/pool-selection/coevolution-v20-tactician-vs-moe-v5-latest.json`、`moe-v6-vs-tactician-v19-latest.json`、对战 `sim/runs/pool-selection/head-to-head/v19-vs-v6u*.json`、`v20u450-vs-*.json`、`v6u*.json`；训练日志 `sim/runs/coevolution-v20-train.log`、`moe-v6-train.log`。

## 2026-12-19 用 MoE 训 tactician + MoE 继续训练：谁更强

- 用户要求：用入池的 `moe-v4-allheroes` 来训练 tactician，同时继续训练 MoE，探索最终谁更强。
- **代码改动（train_ppo.py）**：① 新增 `_opponent_compatible()`，对手只校验 `obs_dim/action_dim/buy_dim`，允许普通模型与 MoE 互相当对手（`--hard-opponent` / `--anchors` 不再要求同构）；② 放开 `--berserker-rule-prob` 给普通 learner（之前只允许 `--specialist-hero` 或 `--moe`），此时 `learner_seats` 固定为 0 号座位（狂战士规则对手需要固定座位）。
- **Track A 第一版 v18（没配规则对手，是错的配方）**：`coevolution-v18-tactician-vs-moe`，从 v14 u110 续训 300 轮，对手 = MoE 50% + 3 个 research 锚点 + random 10%。结果：对随机一路升到 0.978，但**对规则从 0.919 崩到 0.192**（u300）——对手池里没有规则模型，模型迅速忘记了怎么打狂战士规则。最佳仍是起点 u110（0.941）。**教训：规则对手必须留在池子里。**
- **Track A 修正版 v19（最终采用）**：`coevolution-v19-tactician-vs-moe-rule`，同一 v14 u110 起点、300 轮，对手 = **MoE 45% + 狂战士规则 25% + 3 个 research 锚点（anchor-prob 0.4）+ random 10%**。结果（池内口径，对规则/对随机各 1000 局）：
  - 最佳 **v19-tactician-u390：对规则 0.960 / 对随机 0.974 / 综合 0.967**（原最佳 v14 u110 是 0.919 / 0.963 / 0.941，**+2.6pp**）；u300 0.9645、u410 0.9625 也都不错。
  - 超过池内最强通用模型 `v12-research-u050`（0.9595），逼近 `moe-v4-allheroes`（0.9715）。
- **Track B（MoE 继续训练）v5**：`moe-v5-vs-tactician`，从 moe-v2 u680 续训 600 轮，对手 = tactician v14 u110 35% + 狂战士规则 25% + 6 个 research 锚点 + random 10% + adaptive-heroes。结果：最佳 **v5-moe-u1280：对规则 0.970 / 对随机 0.966 / 综合 0.968**，略低于 v4 合并版（0.9715）；u1000 也是 0.967。**继续联合训练没有超过 v4 逐专家合并版。**
- **正面对战**（`sim/runs/head_to_head.py`，双向各 1000 局、温度 1.0、组合池一致，座位按对局 id 奇偶交替）：
  | 对局 | A 综合 | B 综合 |
  |---|---|---|
  | v19-tactician-u390 vs moe-v4-allheroes | **0.777** | 0.223 |
  | v19-tactician-u390 vs v5-moe-u1280 | **0.685** | 0.316 |
  | v14-tactician-u110（旧版） vs moe-v4-allheroes | 0.054 | **0.946** |
  | v5-moe-u1280 vs moe-v4-allheroes | **0.551** | 0.450 |
- **结论**：按池内标准分，MoE v4（0.9715）≈ MoE v5（0.968）≈ v19 tactician（0.967），在 1000 局的置信区间内基本打平；**但正面对打 v19 tactician 以 77.7% 明显压制 MoE v4**——而训练前的旧 tactician 对 MoE v4 只有 5.4%。"用 MoE 训 tactician"确实让 tactician 学会了反制 MoE，同时还把它的标准分提高了 2.6pp。MoE 这边继续训（v5）对 v4 只是互有胜负（正面 55%），标准分还略降。
- 所有候选的质量门仍然只挂 `hero_spread`（自战口径，v19 u390 = 0.652、v5 u1280 = 0.599），口径未改（用户此前决定不动）。
- **随机池未改动**（仍是 5 个内部对手：moe-v4-allheroes + 3 个 research + berserker-rule）。是否把 v19 tactician 或 v5 MoE 换进池，待用户决定。
- 产物：`sim/runs/coevolution-v18-tactician-vs-moe`、`sim/runs/coevolution-v19-tactician-vs-moe-rule`、`sim/runs/moe-v5-vs-tactician`；评估存档 `sim/runs/pool-selection/coevolution-v18-tactician-vs-moe-latest.json`、`coevolution-v19-tactician-vs-moe-rule-latest.json`、`moe-v5-vs-tactician-latest.json`、`sim/runs/pool-selection/head-to-head/`。辅助脚本：`sim/runs/eval_run.py`（一轮训练全量评估+存档）、`sim/runs/head_to_head.py`（双向正面对战）、`sim/runs/show_rank.py`。

## 2026-12-19 随机池改为 MoE 全英雄 + 3 通用 + 1 规则（11 → 5 个内部对手）

- 用户拍板：MoE 入池并退役 7 个英雄专精；**质量门的英雄极差口径暂不改**（仍按自战口径，MoE 在该项被记为未通过，manifest 里用 `gate_note` 写明原因，不影响入池）。
- 随机池现状：`models` 4 项（`moe-v4-allheroes` 综合 0.9715 居首，`v12-research-u050` 0.9595、`v12-research-u110` 0.96、`v12-research-u100` 0.9515）+ `berserker-rule` = **5 个内部对手**。`specialists` 已清空，7 个专精权重 JSON 移到 `sim/weights/pool/_retired/`，manifest 备份在 `sim/weights/pool/manifest.json.bak-20261219-143447`；专精的原始检查点仍在 `sim/runs/specialist-*`，需要时可恢复。
- 权重体积：pool 目录 4 个权重文件共约 2.14 MB（MoE 1.4 MB + 3 × 245 KB），比入池前的 10 个文件 2.4 MB 更小。
- 入池方式：**没有用 `select_pool.py --apply`**（它按"扣质量门罚分后的综合分"重排 models，MoE 会被自战口径的 `hero_spread` 扣 0.05 而落选）。改用手工登记脚本 `sim/runs/apply_moe_to_pool.py`（先备份 manifest，再写 `models` 条目并搬走专精文件）。
- 运行时验证：`sim/runs/verify_pool_moe.mjs` 用池内真实权重为 7 个英雄各跑一次决策，路由专家 #0–#6 一一对应、无回退；`sim/runs/e2e_pool_moe.mjs` 对线上 8010 服务真实打 14 局，5 个对手全部被抽到，MoE 被抽到 3 次并全部正常结束。
- 8010 服务已重启（新 PID 16480，日志 `sim/runs/server-8010-pool.*.log`）。
- 已知取舍：MoE 的战士专家略弱于原专精（对规则 94.2% vs 98.2%），其余 6 个英雄持平或更强。

## 2026-12-19 MoE 三轮实验：联合训练 → 逐专家专精 → 合并成一份权重（结论：可用，已入池）

- **一句话结论**：MoE 能同时做到"对规则强"和"英雄均衡"。合并后的整模型对规则 98.0%、对随机 96.3%、综合 0.9715，超过池内最强通用模型 `v12-research-u050`（0.9595）；逐英雄对规则胜率 93.9%–98.8%（极差 4.9pp）。它没通过的是现行**质量门**，而那道门量的是错的东西（见下）。**已按用户决定入池：随机池由 11 个内部对手精简为 5 个（MoE 全英雄 + 3 通用 + 1 规则），7 个英雄专精已退役。**
- **质量门口径问题（本轮最重要的发现）**：`sim/stop_eval.py` 门里的 `hero_spread` 取自**自战**（候选自己打自己），量的是"这几个英雄互打谁强"，不是"这个英雄对外强不强"。同一批模型的"对规则逐英雄胜率极差"要小得多：MoE v2 u680 自战极差 0.508 但对规则逐英雄极差只有 **0.061**（90.1%–96.2%）；tactician v16 u600 是自战 0.466 / 对规则 0.176，v17 u120 是 0.461 / 0.167。**用池内现成的法师专精跑同一道门，`hero_spread` = 0.4953 同样不通过**——说明这道检查对"专精型模型"是系统性误判，池内 7 个专精从未被这道门测过。结论：MoE 不是"英雄不均衡"，是**被一把专精模型本来也过不了的尺子量了**。该改口径还是改门，留给用户决定（本轮未改任何门参数）。
- **v2 联合续训**（`sim/runs/moe-v2-tactician-rule`，从 moe-v1 u0120 续训 600 轮；配方 rule 0.35 + 6 个 v12 research 锚点 0.5 + random 0.1 + combos 0.2 + lr 5e-5 + entropy 0.01 + adaptive-heroes，CPU，489s）：16 个候选全量评估（每候选对规则/对随机各 1000 局 + 质量门），最佳 u680 = 对规则 94.6% / 对随机 95.0% / 综合 0.948，u720 = 93.5% / 96.1% / 0.948；质量门 8 个候选全挂。报告副本 `sim/runs/pool-selection/moe-v2-joint-latest.json`。
- **v3 / v4 逐专家专精训练**：新增 `sim/train_ppo.py --moe-freeze-trunk`（冻结共享主干，只训练被路由到的专家头；实测只有目标专家的 5 个张量 + value 头变化，主干与其它专家零变化）与 `sim/merge_moe_experts.py`（主干/value 取基线、7 个专家头各取各的合并成一份 checkpoint）。每个英雄单独跑一次专精配方：learner 固定该英雄、规则对手 35%、6 个 v12 research 锚点 0.5、random 0.1、policy_kl 0.05、lr 5e-5、entropy 0.01、combos 0.2、260 轮、CPU、并行度 2–3、每英雄约 6–8 分钟。
  - v3（基线 = moe-v1 u0120，对规则仅 55.5% 的**弱基线**）：逐英雄综合 圣骑士 0.943 / 游侠 0.949 / 法师 0.971 / 狂战士 0.948 / 牧师 0.966 / 刺客 0.963 / 战士 0.826，均值 0.938。
  - v4（基线 = moe-v2 u680，对规则 94.6% 的**强基线**）：逐英雄综合 圣骑士 0.977 / 游侠 0.978 / 法师 0.983 / 狂战士 0.963 / 牧师 0.977 / 刺客 0.989 / 战士 0.910，均值 0.968。**基线强弱直接决定专家上限**：弱基线出来的专家比强基线差 3pp。
  - 对照池内 7 个专精（同一口径：每英雄 1000 局、`--model-hero` 锁定英雄、种子 20262811/20262812）：专精均值 0.976、极差 5.9pp；**MoE v4 均值 0.968、极差 7.9pp，基本追平**。唯一明显短板是战士（MoE 0.910 vs 专精 0.931）。
- **v4 合并后整模型**（池内通用口径：对规则/对随机各 1000 局 + 质量门）：**对规则 0.980 / 对随机 0.963 / 综合 0.9715**；质量门 4 项里只挂 `hero_spread`（自战极差 0.611），对随机 95.7% ≥ 92%、平局率 0.19% ≤ 15%、主导行动 attack 51.3% ≤ 80% 都达标。
- **对拍与体积**：导出 `sim/runs/moe-v4-expert-merged/policy-moe-merged.json` 后 Python↔JS 前向误差 7.8e-7（仅受导出 7 位小数限制）。单文件 **1.4 MB** 覆盖 7 个英雄；池内 7 个专精权重合计 1.72 MB、10 个权重文件合计 2.4 MB。
- **新增文件**：`sim/moe_model.py`、`sim/merge_moe_experts.py`、`tests/test_moe_model.py`、`tests/test_moe_merge.py`、`tests/moe.test.mjs`、`sim/runs/moe_parity.py`、`sim/runs/moe_parity.mjs`；训练目录 `sim/runs/moe-v1-tactician-rule`、`sim/runs/moe-v2-tactician-rule`、`sim/runs/moe-v3-expert-*`、`sim/runs/moe-v4-expert-*`、`sim/runs/moe-v4-expert-merged`。实验驱动脚本 `sim/runs/run_moe_experts.py`（逐英雄专精训练）、`sim/runs/eval_moe_heroes.py`（逐英雄评估）、`sim/runs/merge_and_eval.py`（合并+导出+对拍+评估一条龙）、`sim/runs/compare_spread_metrics.py`（两个口径对比）、`sim/runs/verify_pool_moe.mjs`（池内权重路由验证）、`sim/runs/e2e_pool_moe.mjs`（线上真实打局）。`node --test` 87 项、`pytest` 58 项全通过。
- **明确没做**：① 没有把池内 7 个专精权重直接当对手/锚点来训练大模型（锚点始终是 6 个 v12 research ckpt，"接受专精模型的训练"目前是"按专精配方训练"，不是"以专精模型为师"）；② 没有改质量门口径；③ 没有动随机池与 manifest。

## 2026-12-19 MoE 架构实验：大主干 + 每英雄一个专家

- 动机：普通策略一套头服务 7 个英雄导致英雄极差 46–88pp；7 份英雄专精权重又太重。用户提出让大模型按专精方式训练、效仿 MoE。方案：**共享 256×256 主干 + 7 个英雄专家头**，路由直接来自观测里本来就有的 `self_trait_<id>` one-hot（英雄与特性一一对应），推理不需要额外输入、也没有路由随机性。
- 实现（新增/改动）：`sim/moe_model.py` 新增 `MoEActorCritic`（主干 + 每专家 `hidden→action/buy` 头，路由矩阵由 one-hot 乘出）；`sim/ppo_model.py` 的 `load_checkpoint` 按 `config.arch === "moe"` 构造对应网络；`sim/train_ppo.py` 新增 `--moe / --moe-expert-hidden / --moe-trunk-init`（learner 固定 0 号座位、英雄随机、规则对手可用、主干可从同尺寸普通 checkpoint 预热、对手允许异构）；`sim/export_weights.py` 导出 `architecture.arch="moe"` + `experts[]`；`ai.mjs` 的 `validateAiPolicy` 与 `policyLogits` 支持 MoE（按 `self_trait_<id>` one-hot 选专家），`adaptPolicyToEquipment` 也支持按专家迁移购买头；`sim/hb-env.mjs` 的 meta 补充 `hero_traits`。
- 测试：`tests/test_moe_model.py`（路由正确性、梯度只落在被选专家、checkpoint 往返、导出结构）与 `tests/moe.test.mjs`（JS 路由推理、权重校验报错）；`node --test` 87 项、`pytest` 56 项全部通过。对拍脚本 `sim/runs/moe_parity.mjs` + `sim/runs/moe_parity.py`：导出权重后 Python 与 JS 前向误差约 2e-7（仅受导出 7 位小数精度限制）。
- 第一轮训练 `sim/runs/moe-v1-tactician-rule`（120 轮，主干预热自 tactician v16 u600，专家头随机初始化；配方照搬专精线：规则对手 35%、6 个 v12 research 锚点 anchor_prob 0.5、random_prob 0.1、combos 0.2、lr 5e-5、entropy 0.01、adaptive-heroes、CPU）：专家头从零学起，对规则胜率 2.7%→55.5%、对随机 55.9%→91.3%，曲线远未到头；权重 1.4 MB（约为普通模型的 5.7 倍）。
- 续训与评估结果见下条。

## 2026-12-19 tactician（256×256 大模型）定向续训实验

- 起因：`tactician`（41 维输入、隐藏层 256×256、80,656 参数，v9 共演化 update 120）自 v12 起就没进随机池。用户判断是"参数量更大但没训练到位"，于是按规则对手定向续训。**本轮只做训练与评估，随机池与 manifest 未改动**。
- **结论先行**：`tactician` 掉出池子的主因不是参数量：数据显示 v10–v12 的规则混训把策略带偏成了"恢复拖时间"打法（v12 u040 起恢复占比 50%+、攻击降到 5.8%），自博弈英雄极差因此高达 87.9pp（战士 6.5%、牧师 94.4%），质量门 hero_spread ≤20% 必然不通过。
- 实验一（沿 v12 血脉续训，规则比例逐轮加大）：v13（60 轮，rule 0.5、lr 5e-5、无真人行为克隆）最佳 u060：对规则 84.6%、对随机 95.6%、综合 0.9010/调整后 0.8510；v14（120 轮，rule 0.65）最佳 u110：对规则 91.9%、对随机 96.3%、综合 0.9410/调整后 0.8910。对规则胜率确实一路上升（基线 v12 u090 为 80.7%），但恢复占比升到 78%、英雄极差 87.9pp，仍过不了门。
- 实验二（换祖先，救打法）：从动作分布仍均衡的 v9 u120（攻击 49.7%/技能 23%/恢复 11.9%）重启，用 research 的成功配方（rule 0.4、lr 3e-5、entropy 0.01、不加真人行为克隆，锚定自身冻结起点 0.2）：v15（160 轮）对规则 9.1%→30.4% 单调爬升且保持攻击 60%+格挡 20% 的均衡打法；v16（再续 600 轮）训练中对规则胜率升到 78.1%，打法仍是攻击 57%/格挡 20%/恢复 13%，没有坍缩。
- 实验三（v16 评估与 v17 多对手修复）：v16 最佳 u600 对规则 **94.2%**、对随机 88.7%、综合 0.9145/调整后 0.8645、英雄极差 46.6pp、主导行动格挡 48.6%——规则胜率追上了 research 家族，但对手只有 research+规则导致通用强度下滑。v17（从 v16 u600 起，联赛加入 easy/normal/hard/research/counter 五个冻结模型、rule 降到 0.3、300 轮）最佳 u120：对规则 **95.5%**、对随机 88.7%（1000 局选型口径；质量门 2000 局口径为 86.45%）、综合 0.9210/调整后 0.8710、英雄极差 46.2pp（战士 0.224、刺客 0.686），质量门对随机底线 92% 未过。选型报告副本已另存为 `sim/runs/pool-selection/tactician-v17-diverse-latest.json`（`latest.json` 会被下一次评估覆盖）。
- **最终判断**：参数量不是瓶颈——续训能把 tactician 的对规则胜率从 80.7% 拉到 95.5%（同为 41 维的 `research` 家族是 93.6%–97.0%）。真正的瓶颈显示为"对单一规则脚本的过拟合式反制"：无论走恢复流（v13/v14）还是格挡流（v16/v17），自博弈英雄极差都在 46–88pp，远超 20% 门槛，且对随机强度掉到 86%–89%（选型评估 1000 局口径 87%–95%，质量门 2000 局口径 86.45%）。最好的调整后综合分 0.891（v14 u110，打法已废）与 0.871（v17 u120，打法均衡），都低于池内第三名 `v12-research-u110` 的 0.910，按现行口径仍进不了池。
- 后续可选路径（未执行）：① 走英雄专精路线，把 tactician 拆成 7 个固定英雄版本（现有 7 个专精对规则 96.2%–99.7%）；② 在 `sim/train_ppo.py` 里为通用模型补"规则对手"支持并启用 `--adaptive-heroes` 弱势英雄采样，压英雄极差到 20% 内；③ 维持现状，`sim/weights/tactician.json` 只作为研究件保留。
- 新增配置：`sim/coevolution-v13-tactician-rule.json`、`sim/coevolution-v14-tactician-rule.json`、`sim/coevolution-v15-tactician-balanced.json`、`sim/coevolution-v16-tactician-balanced.json`、`sim/coevolution-v17-tactician-diverse.json`；训练目录 `sim/runs/coevolution-v1{3,4,5,6,7}-tactician-*`。均为 CPU 训练（64 envs、horizon 4096、epochs 4、minibatch 512），单轮约 0.3 秒。随机池未改动，仍为 11 个内部对手。

## 2026-12-19 人机对战加入决斗模式（无需重新训练）

- 入口：大厅「人机对战」下方新增「人机决斗」按钮（`#btn-ai-duel`），调用 `POST /api/create { mode:'ai', duel:true }`；房间仍为 `mode:'ai'`，新增房间字段 `duel:true`（PvP 决斗仍为 `mode:'duel'`，同样归一为 `duel:true`）。
- 决斗规则（按用户确认）：**公开双方所选英雄与所用技能**，只隐藏对手的当前生命、攻击、金币、血条与购买记录。人类客户端在 `playing` 阶段收到 `opponent.hero: null`（不含当前数值）与 `opponent.heroIdentity: { name, skill }`，开局战报保留双方阵容，`duelPublicLog()` 在行动栏与技能事件中写出真实技能名（如「火球术」「沐浴神光」），回合战报仍按“你/对手”署名，AI 购买不公开；购买广播仅发给购买者。结算后（`finished`）恢复完整 `opponent.hero` 与战报，历史记录 `mode:'ai'` + `duel:true` + `aiModel`，前端列表/复盘同时显示“决斗”和“AI 模型”徽标。PvP 决斗同步遵循此规则。
- AI 侧不做任何裁剪：`selectAiFighter()`、`prepareAiMove()`（仍传入完整 `opp: human.hero`）、规则 AI 状态更新、`sampleAiDecision()` 与真人训练素材 `herobattle-human-v1` 均未改动；`room.mode === 'ai'` 的训练记录、重赛随机换模型逻辑照常工作，所以**不需要重新训练**。
- 涉及文件：`server.mjs`、`store.mjs`（历史摘要补 `duel`）、`public/app.js`（`isDuelMode()` 统一判断 + AI 决斗入口与文案）、`public/index.html`、`public/style.css`、`tests/ai-server.test.mjs`、`tests/server.test.mjs`（人机与 PvP 决斗测试）。`node --test` 84 项全部通过。
- 8010 服务已重启并验证，`/api/create` 返回 `mode:'ai', duel:true`，选将阶段状态 `duel:true`、`opponent.isAI:true`；随机池仍为 11 个内部对手。

## 2026-12-19 随机池精简为 3 通用 + 7 专精 + 1 规则（11 个内部对手）

> **已被上一条取代**：2026-12-19 晚，7 个专精被 MoE 全英雄 v4 取代，池子现为 5 个内部对手。以下保留为历史记录。

- 按用户要求把随机池从 14 个精简到 11 个内部对手：保留 7 个英雄专精（全部为 r2 最优模型）、1 个 `berserker-rule`、3 个通用模型。通用模型按原综合分取前三：`v12-research-u050`（对规则 97.0% / 对随机 94.9%，质量门通过）、`v12-research-u100`（93.6% / 96.7%，通过）、`v12-research-u110`（94.5% / 97.5%，质量门未通过但综合分排第三）。
- 移出随机池的通用模型为 `v12-research-u070`、`v12-research-u060`、`v12-research-u140`，对应 `sim/weights/pool/*.json` 已删除（历史检查点仍保留在 `sim/runs/coevolution-v12-mixed-refine/`，需要时可用 `select_pool.py` 重新导出）。
- `sim/weights/pool/manifest.json` 的 `models` 更新为 3 项、`selection.top=3`，`specialists` 保持 7 个 r2 模型不变；`sim/select_pool.py` 的 `--top` 默认值从 6 改为 3。README 中随机池相关描述同步更新为「3 通用 + 7 专精 + 1 规则 = 11 个内部对手」。
- 开销实测（14 模型时）：pool 目录 3.12 MB（每个模型约 246 KB），全部加载约 35.9 ms、JS 堆 +2.9 MB、单次 `chooseAiMove` 0.029 ms（约 3.5 万次/秒）、服务常驻 RSS 59.7 MB；精简后模型文件约 2.4 MB。
- 8010 服务已重启加载新 manifest，`/api/selfplay` 返回 11 个 `policyIds`。

## 2026-12-19 英雄专精第二轮续训（7 英雄全部刷新最佳并更新随机池）

- 从首轮各英雄最佳检查点续训 80 轮：圣骑士/游侠/牧师/刺客/战士从 u180，法师从 u140，狂战士从 u160；配方同首轮（`--specialist-hero`、`--berserker-rule-prob 0.35`、lr 5e-5、entropy 0.01、`--policy-kl 0.05` 锚定续训起点、6 个 v12 research 锚点 anchor_prob 0.5、random_prob 0.1、combos 0.2），种子 20262861–20262867，输出目录 `sim/runs/specialist-<slug>-v12u100-rule-r2/`（各 9 个 ckpt，最高到 u220–u260）。
- 筛选评估口径同首轮（固定英雄、技能随机、每个 1000 局、温度 1.0、组合探索 0.2；随机种子 20262811 / 规则 20262812 / 参考 u050 20262813）。`sim/select_specialists.py` 已升级为同时扫描每个英雄的 `-rule` 与 `-rule-r2` 目录（首轮评估缓存文件名保持 `*-rule-u*`，二轮为 `*-rule-r2-u*`；跳过续训目录里的初始权重副本）。第二轮入选与首轮对比：

| 英雄 | 首轮入选 | 首轮 随机/规则/参考 | 第二轮入选 | 第二轮 随机/规则/参考 | 综合分（首轮→二轮） |
|---|---|---|---|---|---:|
| 圣骑士 | u180 | 97.6% / 97.4% / 85.0% | r2-u260 | 96.8% / 99.4% / 92.1% | 0.9750 → 0.9810 |
| 游侠 | u180 | 99.0% / 96.0% / 93.0% | r2-u240 | 98.6% / 97.3% / 97.8% | 0.9750 → 0.9795 |
| 法师 | u140 | 97.8% / 96.3% / 92.9% | r2-u220 | 99.45% / 97.1% / 97.8% | 0.9705 → 0.9828 |
| 狂战士 | u160 | 96.5% / 97.8% / 90.05% | r2-u240 | 98.0% / 98.2% / 96.1% | 0.9715 → 0.9810 |
| 牧师 | u180 | 97.5% / 96.2% / 96.4% | r2-u260 | 98.75% / 98.2% / 98.8% | 0.9685 → 0.9848 |
| 刺客 | u180 | 98.5% / 97.5% / 97.25% | r2-u260 | 98.35% / 99.7% / 98.6% | 0.9800 → 0.9903 |
| 战士 | u180 | 87.65% / 97.0% / 80.3% | r2-u240 | 88.0% / 98.2% / 90.5% | 0.9232 → 0.9310 |

- 7 个英雄的第二轮模型在综合分上全部高于首轮；对参考 u050 提升最大的是战士（80.3% → 90.5%）与狂战士（90.05% → 96.1%）。其余未入选的二轮检查点也普遍优于首轮（如刺客 r2-u220 0.9885、圣骑士 r2-u220 0.9805），报告在 `sim/runs/pool-selection/specialists-latest.json`。
- 已执行 `--apply`：随机池 `sim/weights/pool/manifest.json` 的 `specialists` 更新为 7 个第二轮 id（`specialist-<slug>-r2-u<update>`，显示名如“圣骑士专精 r2-u260”），旧首轮专精导出文件已自动清理；`models` 仍为 6 个 v12 research 模型，加 `berserker-rule` 共 14 个内部对手。`node --test` 82 项通过，`pytest` 51 项通过（本轮未改动运行时代码）。
- 8010 后台服务按用户先前要求保持关闭（端口空闲），未在训练/导出的过程中重新启动。下次启动服务时会自动加载新 manifest。

## 2026-12-18 英雄专精模型（7 英雄全部接入随机池）

- 训练器 `sim/train_ppo.py` 的 `--specialist-hero <英雄>` 让 learner 固定 0 号座位与指定英雄、技能随机；`--berserker-rule-prob 0.35` 混入内置 `berserker-rule` 对手，防止反规则能力退化。`sim/eval.py` 的 `--model-hero` 固定被评估方英雄、技能随机，对手覆盖全组合。首轮无规则对手的战士/游侠试点曾出现对规则崩塌（36%–61%），加上规则对手后恢复（见下表），并据此推广到全部 7 个英雄。
- 7 个专精训练目录（均从 `sim/runs/coevolution-v12-mixed-refine/policies/research/ckpt_0100.pt` 续训 80 轮，lr 5e-5、entropy 0.01、policy_kl 0.05、6 个 v12 research 锚点 anchor_prob 0.5、random_prob 0.1、combos 0.2、CPU）：
  `specialist-warrior-v12u100-rule`（seed 20262841）、`specialist-ranger-v12u100-rule`（20262842）、`specialist-paladin-v12u100-rule`（20262851）、`specialist-mage-v12u100-rule`（20262852）、`specialist-berserker-v12u100-rule`（20262853）、`specialist-priest-v12u100-rule`（20262854）、`specialist-assassin-v12u100-rule`（20262855），均在 `sim/runs/` 下。
- 筛选与基线（每个 1000 局，温度 1.0，组合探索 0.2；种子：随机 20262811、规则 20262812、参考 `research u050` 20262813）：

| 英雄 | 基线固定英雄 v12 u100 随机/规则/参考 | 入选专精 | 专精 随机/规则/参考 | 综合分 |
|---|---|---:|---|---:|
| 圣骑士 | 94.0% / 98.2% / 55.15% | u180 | 97.6% / 97.4% / 85.0% | 0.9750 |
| 游侠 | 97.75% / 92.3% / 65.15% | u180 | 99.0% / 96.0% / 93.0% | 0.9750 |
| 法师 | 98.2% / 95.0% / 64.8% | u140 | 97.8% / 96.3% / 92.9% | 0.9705 |
| 狂战士 | 97.85% / 92.4% / 67.3% | u160 | 96.5% / 97.8% / 90.05% | 0.9715 |
| 牧师 | 96.25% / 93.8% / 68.3% | u180 | 97.5% / 96.2% / 96.4% | 0.9685 |
| 刺客 | 97.6% / 91.5% / 66.4% | u180 | 98.5% / 97.5% / 97.25% | 0.9800 |
| 战士 | 92.8% / 92.7% / 51.05% | u180 | 87.65% / 97.0% / 80.3% | 0.9232 |

- 选型口径：每个英雄的检查点在 u120/140/160/180 中按 0.5×对规则 + 0.5×对随机选最高（同分看参考 u050 得分）。法师 u140（0.9705）略高于 u180（0.9695），狂战士 u160（0.9715）高于 u180（0.9692）。
- 随机池接入：
  - `sim/export_weights.py` 新增 `--specialist-hero`，导出 JSON 写入 `specialist_hero` 字段（英雄名，技能仍随机）。
  - `sim/select_specialists.py` 评估全部专精检查点、导出到 `sim/weights/pool/specialist-<slug>-u<update>.json`，写入 `manifest.json` 的 `specialists` 列表；报告在 `sim/runs/pool-selection/specialists-latest.json`。
  - `manifest.json` 现在包含 `models`（6 个通用 v12 research 检查点）与 `specialists`（7 个英雄专精），`ai.mjs` 的 `unifiedAiPolicyOrder` 按 models + specialists + `berserker-rule` 合并，共 **14 个内部对手**；`select_pool.py --apply` 更新通用模型时会保留已有 `specialists`。
  - `ai.mjs` 新增 `specialistHeroIndex(policy)` 与 `chooseAiLoadout(difficulty, rng, weightsDir)`：抽到专精模型固定其绑定英雄、技能随机；普通模型随机英雄与技能；`berserker-rule` 固定狂战士/沐浴神光。`server.mjs` 的 `selectAiFighter` 与 `selfplay.mjs` 互搏均使用该绑定。
  - 验证：`node --test` 82 项、`pytest -q` 51 项全部通过（新增专精 manifest/绑定/互搏测试）；8010 服务已重启（新 PID 27316，日志 `sim/runs/server-8010-pool.*.log`），`GET /api/selfplay` 的 `policyIds` 含 6 通用 + 7 专精 + `berserker-rule` 共 14 个，首局互搏 `specialist-mage-u140` 对 `berserker-rule` 22 回合获胜。
- 评估原件位于 `sim/runs/specialist-pilot/eval/`（首轮 `warrior-*`/`ranger-*`，规则对手重训 `*-rule-u*` 与 `baseline-*`）。
- 运行状态：本轮结束时按用户要求停掉 8010 后台服务（原 PID 27316 已结束，端口 8010 空闲），线上随机池与 manifest 已落盘，下次启动服务即可生效。
- `berserker-rule` 与狂战士专精的机制差异：两者都用狂战士，但规则模型是纯脚本（固定技能「沐浴神光」、确定性决策、开局 1000 金买巨斧+铁甲、技能就绪必放、否则按跨回合祈福概率 20/-15 百分点在普攻/祈福间抽、祈福成功下一回合买布甲、温度 0），狂战士专精 u160 是 41 维观测的 PPO 神经网络（温度 1.0 采样、策略随机、训练时技能随机覆盖 6 种、开局第 2.7 回合买泰坦之心、第 9.3 回合买布甲）。二者对局 1000 局的行为分布对比：规则为普攻 72.0%、技能 22.7%、祈福 5.3%、恢复 0%、格挡 0%；狂战士专精为格挡 26.8%、恢复 24.3%、技能 20.8%、祈福 18.7%、普攻 9.3%。也就是说规则不是被数值削弱，而是被"格挡 + 坦克 + 恢复"这套打法针对掉了。
- 狂战士专精 u160 对池内其他 13 个模型（`sim/runs/berserker_specialist_vs_pool.mjs`，每个对手 120 局、交替座位，专精各打自己的英雄、通用模型随机英雄、规则模型固定阵容）：对 6 个 v12 通用模型 76.7%–90.8%（u060 90.8%、u050 89.2%、u140 81.7%、u070 79.6%、u100 79.2%、u110 76.7%），对 `berserker-rule` 97.5%；对其他 6 个专精为战士 52.5%、法师 50.0%、圣骑士 46.7%、游侠 36.7%、牧师 33.3%、刺客 15.8%。120 局口径的 95% 区间约 ±7–9 个百分点，52.5%/50.0%/46.7% 三组应视为接近五五开，刺客/牧师/游侠的劣势是明确的。结论：专精池内部强度并不均匀，狂战士专精对通用模型很强，但被刺客/牧师/游侠专精压制；后续选"最强专精"要看完整互搏矩阵而不是对规则/随机的单项分数。
- `berserker-rule` 的定位变化：规则模型本身与其对局逻辑、`game.mjs` 数值均未改动（狂怒每层暴击倍率仍为 0.08）。它最初几乎全胜旧六模型（模型胜率 3.3%–26.8%），v10 混入 25% 规则席位后仍只有 tactician 到 35.2%；v11 全量对规则训练让 `research` 升到 93.1%，v12（40% 规则）稳定在 92.8%–97%，本次专精（35% 规则 + 固定英雄）达到 96.2%–97.8%，规则对专精的总胜率仅 3.11%（7000 局）。也就是说规则模型现在是池里最弱的对手，主要作用是作为选型指标之一（0.5×对规则 + 0.5×对随机）与确定性陪练。

## 2026-12-18 精英模型池（每轮训练后保留前 6）

- 需求确认：随机池保留 6 个训练权重模型，外加固定内置 `berserker-rule`（共 7 个内部对手）；选型口径为 **0.5 × 对 berserker-rule 得分 + 0.5 × 对随机对手得分**，质量门未通过的候选扣 **0.05**；不对同一模型的检查点去重，纯按调整后分数取前 6。
- 新增 `sim/select_pool.py`：可用 `--run <训练目录> --include-existing --apply` 扫描本次运行的所有检查点（`--models` 可限定参与者）与现有池，复用 `sim/runs/<run>/eval/*-vs-{rule,random}.json` 缓存，缺失项按种子 `20262101`（规则）/ `20269408`（随机）、每个 1000 局、温度 1.0、`sim/combos.json`、组合探索 0.2 评估；短名单前 8 运行/复用完整质量门 `sim/stop_eval.py gate`，然后导出到 `sim/weights/pool/<id>.json` 并更新 `sim/weights/pool/manifest.json`，不覆盖旧六模型权重文件。选型报告位于 `sim/runs/pool-selection/latest.json`。
- 本次候选为 v12 的 `research` 与 `tactician` 各 17 个检查点（u000–u160）加现有旧池 6 个权重模型。v12 其余四个参与者（easy/normal/hard/counter）未纳入评估：训练日志中对规则的最高水平约 36%，即使对随机取 100%，综合分上界也低于 0.68，远低于入选线 0.90 以上，无法进入前 6。
- 旧池六模型同口径复测（对规则 / 对随机）：legacy-counter 9.8% / 94.9%、legacy-tactician 8.3% / 95.5%、legacy-normal 19.7% / 83.0%、legacy-research 4.3% / 96.0%、legacy-hard 12.0% / 86.4%、legacy-easy 3.5% / 63.1%，综合分均不高于 0.5235，全部淘汰。
- 入选前 6（全部为 v12 `research` 检查点；括号内为调整后分数）：

| 排名 | 候选 | 对规则 | 对随机 | 综合分 | 质量门 | 平局/英雄极差 |
|---:|---|---:|---:|---:|---|---|
| 1 | v12-research-u050 | 97.0% | 94.9% | 0.9595 | 通过 | 2.4% / 15.7% |
| 2 | v12-research-u100 | 93.6% | 96.7% | 0.9515 | 通过 | 3.4% / 14.3% |
| 3 | v12-research-u110 | 94.5% | 97.5% | 0.9600 → 0.9100 | 未通过 | 2.9% / 25.3% |
| 4 | v12-research-u070 | 95.3% | 96.6% | 0.9592 → 0.9092 | 未通过 | 1.9% / 26.8% |
| 5 | v12-research-u060 | 95.6% | 95.8% | 0.9570 → 0.9070 | 未通过 | 2.6% / 24.4% |
| 6 | v12-research-u140 | 94.2% | 97.2% | 0.9567 → 0.9067 | 未通过 | 1.0% / 33.7% |

- 第 7 名 `v12-research-u150`（93.1% / 98.3%，综合 0.9567，调整 0.9067）与第 6 名同分，按规则分 0.942 > 0.931 排在后面；`v12-tactician` 最佳为 u090（80.7% / 94.5%，综合 0.8760），调整后 0.8260，未进前 6。
- 运行时代码改为从 `sim/weights/pool/manifest.json` 读取当前 6 个权重模型，并自动追加 `berserker-rule`；`loadAiPolicy` 优先加载 `sim/weights/pool/<id>.json`，旧六模型文件继续作为兼容/历史权重保留。`selfplay.mjs` 后台互搏使用同一 manifest 顺序。
- 已导出 6 个 JSON 到 `sim/weights/pool/` 并更新 manifest；`node --test` 80 项、`pytest -q` 51 项全部通过。已重启本地 8010 服务（新 PID 12172，日志 `sim/runs/server-8010-pool.*.log`），`GET /api/selfplay` 返回的 `policyIds` 为上述 6 个 `v12-research-*` 加 `berserker-rule`，首局互搏已成功完成（u100 对 u060，11 回合）。
- 后续每轮训练后执行：
  ```powershell
  & 'D:\mycuda\envs\mycuda\python.exe' sim/select_pool.py --run sim/runs/<训练目录> --include-existing --top 6 --jobs 3 --apply
  ```
  然后重启 8010 服务使新 manifest 生效；旧权重文件不覆盖。

## 2026-12-18 v12 混合精修训练

- 配置 `sim/coevolution-v12-mixed-refine.json`，分支 `sim/runs/coevolution-v12-mixed-refine/`：六个参与者均从 v11 update 160 快照起步，`tactician` 学习率 8e-5 并保留真人辅训（动作 0.01、购买 0.02），其余模型学习率 3e-5、温度 1.0；`rule_opponent_prob=0.4`、`anchor_prob=0.2`，共 160 轮、64 环境、4096 horizon、seed `20262310`，训练耗时 220.5 秒。
- 训练累计对规则胜率：`research` 94.6%、`tactician` 78.6%，`normal` 34.2%、`hard` 29.3%、`counter` 24.9%、`easy` 24.8%；最后一轮汇总 `research` 98.2%、`tactician` 79.5%。所有检查点与 `metrics.jsonl` 均保留在分支内。
- 统一留出评估（规则种子 `20262101`、随机种子 `20269408`、每项 1000 局、温度 1.0、`sim/combos.json`、组合探索 0.2）：

| 模型/检查点 | 对 berserker-rule | 对随机 |
|---|---:|---:|
| tactician u40 | 78.7% | 94.0% |
| tactician u60 | 77.4% | 93.2% |
| tactician u80 | 78.6% | 93.5% |
| tactician u100 | 79.2% | 94.1% |
| tactician u120 | 79.3% | 94.0% |
| tactician u140 | 77.2% | 94.0% |
| tactician u160 | 76.6% | 94.2% |
| research u40 | 96.8% | 94.1% |
| research u80 | 94.8% | 96.0% |
| research u100 | 93.6% | 96.5% |
| research u120 | 93.4% | 97.1% |
| research u160 | 92.8% | 97.4% |

- 相较 v11 update 160，v12 混合精修同时改善了对规则与对随机：`tactician` 从 75.9% / 88.7% 提升到最高 79.3% / 94.2%，`research` 从 93.1% / 89.9% 提升到 93.6% / 96.5%（u100），且 `research` 各检查点对规则均在 92.8% 以上、对随机均在 94.1% 以上。
- 完整质量门（`sim/stop_eval.py gate`，温度 1.0、随机 2000 局、自博弈 1600 局，门槛为随机得分 ≥92%、平局率 ≤15%、英雄极差 ≤20%、最高行动占比 ≤80%）：

| 候选 | 对随机得分 | 自博弈平局率 | 英雄极差 | 最高行动占比 | 结果 |
|---|---:|---:|---:|---:|---|
| research u40 | 93.4% | 2.2% | 21.0% | block 32.6% | 仅英雄极差未过 |
| research u80 | 96.2% | 2.0% | 29.2% | heal 23.2% | 仅英雄极差未过 |
| **research u100** | **96.0%** | **3.4%** | **14.3%** | **heal 23.2%** | **全部通过** |
| research u120 | 97.0% | 2.6% | 21.3% | heal 24.9% | 仅英雄极差未过 |
| research u160 | 97.5% | 1.3% | 27.0% | heal 28.1% | 仅英雄极差未过 |
| tactician u120 | 94.2% | 0.1% | 61.0% | heal 56.1% | 仅英雄极差未过 |

- `research` update 100 是 v12 中唯一通过全部质量门的候选：独立种子 20269408 下对规则 93.6%、对随机 96.5%；质量门 2000 局对随机为 1917 胜 79 负 4 平（得分 95.95%，95% CI 95.09%–96.81%），自博弈得分 52.28%（CI 49.88%–54.69%）、平局 3.44%、英雄极差 14.35%。该候选已按精英池规则进入 `sim/weights/pool/v12-research-u100.json`（见上文“精英模型池”章节），旧 `sim/weights/` 文件未覆盖。
- 评估原件位于 `sim/runs/coevolution-v12-mixed-refine/eval/` 与各 `gate-*/gate.json`。

## 2026-12-18 圣骑士规则反制与 v11 集中训练

- 新增纯规则模型 `paladin-rule`（`sim/scripted_paladin.py`）：固定圣骑士与 `沐浴神光`，首回合同时购买巨斧与铁甲；技能就绪必放；用与狂战士规则一致的整数百分点口径追踪对手的祈福概率（对手普攻被完全格挡 +20、未被完全格挡 −15，夹在 0–100%），概率为 0 时格挡、大于 0 时普攻；第 22 回合祈福被掩码禁用，技能冷却时格挡。它不使用神经网络或权重。
- 新增 `sim/eval_rules.py` 做两侧纯规则对战评估（逐局交替座位、固定种子、Wilson 95% 区间），并在 `sim/eval.py` 增加 `--opponent paladin-rule`。规则对战结果：`paladin-rule` 对 `berserker-rule` 在种子 `20262401` 下 **3000 局全胜**（100%，95% Wilson 99.87%–100%）；反置双方 `p1=berserker-rule, p2=paladin-rule` 1000 局为 0:1000，另一独立种子 `20262403` 也是 1000:0。圣骑士行动占比为攻击 45.9%、格挡 31.4%、技能 22.7%，全程不祈福；狂战士的祈福全部在圣骑士普攻回合被打断，没有成功祈福，因此一件布甲都没有买到。
- 阈值扫描（每个阈值 3 个种子 × 600 局）显示圣骑士规则在阈值 0/5 时约 100%，10 时 99.3%–99.8%，15 时 99.2%–99.7%，20 时 98.0%–98.3%，25 时 94.2%–97.0%，30 时 94.0%–95.3%，40 时 87.0%–89.0%，50 时 79.7%–81.0%。
- 该模型是专门反制狂战士规则的“专用解”，不是通用强度模型：用 `sim/eval.py` 让 v10 的 `tactician`（`coevolution-v10-berserker-rule` update 80）对战 `paladin-rule`，200 局赢 199 局（99.5%）。因此没有把它加入线上七模型随机池或后台互搏池；线上规则与权重均未改动。
- 新增集中训练分支 `sim/runs/coevolution-v11-rule-focus/`，配置 `sim/coevolution-v11-rule-focus.json`：从 v10 update 80 的六份快照起步，`rule_opponent_prob=1.0`（全部对局对战 `berserker-rule`），训练 160 轮，64 环境、4096 horizon、seed `20262210`，其余学习率/熵与 v10 相同，使用同一真人素材配置；训练耗时约 2 分 16 秒。训练近期窗口（最后 20 轮）`research` 胜率约 93.9%、`tactician` 约 71.5%，累计胜率被早期轮次拉低（`research` 52.1%、`tactician` 55.5%）。
- v11 update 160 的统一留出评估（种子 `20262101`、每个模型 1000 局、`sim/combos.json`、组合探索 0.2、模型温度 1.0、规则温度 0.35）对 `berserker-rule` 的胜率为：`research` **93.1%**（95% CI 91.4%–94.5%）、`tactician` **75.9%**（73.2%–78.4%）、`counter` 39.0%（36.0%–42.1%）、`normal` 33.4%（30.5%–36.4%）、`hard` 33.3%（30.4%–36.3%）、`easy` 32.1%（29.3%–35.1%）。作为对照，v10 update 80 的同口径结果为 `tactician` 35.2%、`counter` 15.3%、`easy` 13.4%、`research` 8.1%、`hard` 4.2%、`normal` 32.0%。
- 独立留出种子 `20262410` 的 1000 局检查：`tactician` update 120/140/150/160 对 `berserker-rule` 为 62.0% / 64.9% / 63.8% / 76.3%。`research` update 160 的行为以格挡 42.6%、祈福 19.7%、技能 21.0%、恢复 9.6%、攻击 7.2% 为主，1000 局中购买泰坦之心 900 次；`tactician` update 160 为格挡 40.7%、恢复 27.5%、技能 21.4%、攻击 7.1%、祈福 3.3%。
- 对随机对手（种子 `20269408`、每个 1000 局、其余同组合口径）：v11 `tactician` update 120/140/160 为 85.2% / 90.5% / 88.7%；v10 `tactician` update 80 为 85.5%。v11 `research` update 160 为 89.9%，低于 v10 `research` update 80 的 94.4%。集中对战规则能有效破解狂战士规则，但会让部分模型损失对随机/通用棋力，且仍未达到 92% 的随机防退化门槛；没有覆盖 `sim/weights/` 或线上服务。
- 结论：现有证据不支持“狂战士这套打法已经超标到必须削数值”。`berserker-rule` 对旧通用权重很强，主要因为它固定采用强力开局双购、技能就绪必治疗，而模型没有针对它训练；圣骑士规则能在完全对局中完封它，继续集中训练也能让 `tactician` 与 `research` 在留出评估中超过五五开。因此本轮**没有**把狂怒每层暴击倍率从 `0.08` 改成 `0.05`，`game.mjs` 的规则数值保持原样。
- 验证：新增 `tests/test_paladin_rule.py`；`node --test` 79 项通过，`pytest -q` 全量 51 项通过。

## 2026-12-18 其他模型对抗狂战士规则模型

- 共演化训练器新增 `--rule-opponent-prob`。规则对手占训练席位时固定使用内置 `berserker-rule`，不实例化神经网络、不计算梯度、不生成或覆盖 checkpoint；规则状态按每个并行环境独立维护，统计和 `league_summary.json` 中单列 `completed_games_vs_rule` 与 `rule_opponent`。离线评估器也支持 `--opponent berserker-rule`，与运行时的规则口径一致。
- 正式分支为 `sim/runs/coevolution-v10-berserker-rule/`，从 v9 `tactician` update 120 及五个既有模型快照起步，六个权重模型共同混战 80 轮；每轮 64 个环境和 4096 个双方决策，规则模型占 25% 对手席位，种子 `20262110`，训练耗时 106 秒。配置为 `sim/coevolution-v10-berserker-rule.json`，全部检查点与 `ckpt_0080.pt` 均保留在分支内，尚未覆盖 `sim/weights/`。
- 训练前后使用同一基线口径：每个模型 1000 局，种子 `20262101`，`sim/combos.json`，组合探索 0.2，规则对手温度 0.35；模型温度与部署一致（easy 2.0、hard 0.35，其余 1.0）。得分率把平局按 0.5 计。结果如下：

| 模型 | 训练前胜/负/平 | 训练前得分率 | 训练后胜/负/平 | 训练后得分率 | 得分率变化 |
|---|---:|---:|---:|---:|---:|
| easy | 59 / 934 / 7 | 6.25% | 134 / 860 / 6 | 13.70% | +7.45 个百分点 |
| normal | 266 / 730 / 4 | 26.80% | 320 / 679 / 1 | 32.05% | +5.25 个百分点 |
| hard | 96 / 877 / 27 | 10.95% | 42 / 955 / 3 | 4.35% | −6.60 个百分点 |
| research | 33 / 967 / 0 | 3.30% | 81 / 919 / 0 | 8.10% | +4.80 个百分点 |
| counter | 90 / 909 / 1 | 9.05% | 153 / 847 / 0 | 15.30% | +6.25 个百分点 |
| tactician | 67 / 932 / 1 | 6.75% | 352 / 648 / 0 | 35.20% | +28.45 个百分点 |

- 训练改善了 easy、normal、research、counter，且 `tactician` 的提升最大；但 hard 明显退化，没有模型达到面对规则模型的五五开。`tactician` update 80 的 95% Wilson 区间为 32.3%–38.2%，训练后行为以格挡 37.7%、恢复 31.1%、技能 20.4% 为主，能拖长对局，但尚不能稳定破解规则模型。本次结果只证明共演化能产生针对该规则的策略，不证明所有参与者同时变强；各模型应分别选型，不能把整组 update 80 一并部署。
- 训练后的评估原件位于 `sim/runs/coevolution-v10-berserker-rule/eval/*-vs-rule.json`，训练前基线位于 `sim/runs/berserker-rule-eval/*-baseline.json`。本轮结束时没有离线训练进程，8010 服务及七模型随机池保持运行。

## 2026-12-18 狂战士规则模型

- 新增内置规则模型 `berserker-rule`（显示名“狂战士规则”），不依赖权重文件；它固定使用狂战士与 `沐浴神光`（即用户俗称的圣光术），并已加入统一人机随机池和后台模型互搏池。对局进行中仍隐藏型号，结束时历史和复盘显示真实型号。
- 首回合用初始 1000 金同时购买巨斧（560）与铁甲（440），共增加 58 攻击和 600 生命。行动优先级：技能就绪时 100% 施放技能；技能冷却时只在普攻与祈福之间按当前概率抽取。第 22 回合继续遵守通用 AI 掩码，禁止祈福，因此冷却时必普攻。
- 祈福概率为跨回合持久化的整数百分点，初始 0，范围 0–100%。自身普攻被对手完全格挡（`outcome: fullBlock`）时加 20 个百分点；自身普攻没有被完全格挡时视为成功攻击，减 15 个百分点；技能既不触发也不消耗该概率。全部概率增减都在整数百分点上计算，避免浮点累计漂移。
- 祈福成功事件发生后，下一回合开始前自动购买一件布甲并清除待购标记；祈福被打断不购买。一次成功祈福对应一件布甲，多次成功不会在同回合叠买。实现按“祈福成功”而不是“选择了祈福”触发，保证购买条件严格成立。
- 规则模型的开局购买是同一回合购买两件装备，因此人机训练记录和服务端推理选择新增 `buyIndices` / `items`（互搏记录还保存 `ruleState.prayerChancePct`）；原有 `buyIndex` / `buyChoice` 保留为第一件购买，现有单购买读取器仍可读取。后台互搏固定记录规则模型的狂战士/治疗技能阵容，其余模型仍随机英雄和技能。
- JavaScript 79 项测试通过，覆盖固定阵容、开局双购、技能优先、20/15 百分点增减、上下界、祈福成功/失败后的布甲购买、末回合禁祈福、统一人机服务端和历史型号。

## 2026-12-18 对手技能冷却感知（v9，已更新 tactician）

- 当前 `tactician` 的观测由 39 维扩为 **41 维**：前 39 维顺序完全不变，末尾追加 `self_skill_ready` 与 `opp_skill_ready`。两个标记严格按当前 `coolDown <= 0` 生成；原有 `skill_cd_norm` 保留，仍能表达剩余冷却。JS 环境、服务端推理、Python 训练/评估以及真人、互搏样本读取共用这一升级。
- 旧 39 维权重按特征名投影到 41 维输入，新列权重从零开始，因此旧模型加载后行为不变。Python checkpoint 也有按名迁移；旧 39 维真人/互搏样本根据原冷却值补出两个标记。运行时导出的 41 维权重必须带完整 `feature_names`。
- `sim/runs/coevolution-v9-skill-ready/` 从 v7 `tactician` update 120 与 v6-control 的三个 update 80 快照起步，四个参与者一起混战训练 140 轮；`tactician` 保持动作/购买真人辅训 `0.01/0.02`，学习率缩放 `0.75`、熵 `0.025`、35% 锚点，种子 `20261891`。
- 新增 `sim/diagnose_skill_ready.py` 做反事实检验。在 4096 个固定合法局面上，只翻转 `opp_skill_ready` 而不改其他输入：旧 v7 的平均动作概率总变差为 **0**；v9 update 120 为 **0.01681**，最大 0.05759，100% 局面非零。对手从冷却变为可用时，格挡概率平均下降 **1.73 个百分点**、攻击上升 1.72 个百分点、祈福上升 0.51 个百分点。完整冷却状态对比的总变差为 0.02247。证据表明模型确实读取并利用对手当前能否放技能；这不是格挡无法防技能时的推测性“策略故事”。
- 选择 update 120 作为候选：3000 局随机对手得分 **94.05%**（95% CI 93.13%–94.83%，种子 20261892），行动分布为攻击 49.7%、技能 23.0%、祈福 7.9%、恢复 11.9%、格挡 7.6%；1600 局直接对战旧 v5 得分 **54.00%**（51.49%–56.37%），对 v7 得分 **57.31%**（54.87%–59.72%，同一留出种子 20261893）。自博弈 2000 局得分 49.68%（47.36%–51.74%），平局 0.25%，最高行动占比 51.2%。
- update 120 的自博弈英雄极差仍为 **45.7%**，未过原仓库 20% 完整部署门；它比旧 v5 同口径的 67.5% 小，且随机、对旧模型和动作均衡均改善，因此本次只将其作为统一入口实验池的 `tactician` 更新，不把它称为已通过全部部署标准的困难档。后段 update 140 虽对显式标记更敏感（单特征平均总变差 0.02113），但随机得分回落到 90.80%，所以不按最后检查点选取。
- 已把 update 120 导出到 `sim/weights/tactician.json`（821.2 KB，41 维，温度 1.0，update 120，SHA-256 `B4414A75757020E0BDCF203994F9F83DA6204B789859AADB57B5D95604B00559`），并通过 JS `validateAiPolicy` 与单特征推理检查。其余五个随机池权重未改；旧 v5 的 checkpoint 与导出件仍保留在 `sim/runs/coevolution-v5/`。本地 8010 服务已重启到 PID 13844（日志 `sim/runs/server-8010-v9-skill-ready.*.log`）。JavaScript 67 项、Python 41 项测试全部通过。
- 目前学会的是 **根据双方当前技能冷却/可用状态决策**，不是从最近几回合推断对手习惯。网络仍是无历史输入的前馈 MLP；要识别“对手爱攒钱、爱格挡或惯于某时机放技能”，仍需另加动作历史、频率和节奏特征并重训。

## 2026-12-18 多模型共演化训练

- 新增 `sim/train_coevolution.py`。每个环境随机抽取两个不同活跃参与者，双方各自积累轨迹并用终局 ±1/0 奖励独立做 PPO 更新；支持不同网络宽度。`--anchor-prob` 可让少数对局改为对战自己的冻结起点，其余对局仍为活跃模型随机互打。
- 新模型 `tactician` 从 `980` 的 128×128 权重做 Net2Wider 扩展为 256×256，参数量由 23,696 增至 80,144，并加入 0.002 对称性扰动。它没有覆盖任何线上权重。
- 正式分支 `sim/runs/coevolution-v1/`：四个活跃模型 `tactician`、`research`、`counter`、`hard` 全部训练到 update 200；每个约完成 1,968–2,020 次优化器更新。后期 `tactician` 发生动作收窄，因此不按最后一轮选型。
- 当前最佳均衡检查点是 `sim/runs/coevolution-v1/policies/tactician/ckpt_0100.pt`。独立种子各 1000 局（温度 1.0，组合探索 0.2）的得分：对冻结 `research` 起点 58.6%（95% CI 55.2%–61.3%）、对冻结 `counter` 起点 55.0%（51.7%–57.9%）、对冻结旧 `hard` 起点 72.6%（68.6%–74.2%）。已导出到 `sim/runs/coevolution-v1/export/tactician.json`，尚未加入线上模型池。
- update 100 时其他参与者也都持续训练：`hard` 相对自身起点 600 局得分 60.5%，`research` 50.7%，`counter` 48.7%（后两者区间含 50，未确认退化）。带 20% 冻结起点的对照分支 `sim/runs/coevolution-v2/` 中，三个既有模型在 update 150 均击败各自起点（研究 54.0%、反打 55.3%、困难 75.2%），但该分支的 `tactician` 后期退化，因此不作为新模型交付。
- 新增 `sim/diagnose_buy_timing.py`。对 `tactician` update 100 对冻结反打起点 1000 局的诊断：基础装备可买时，模型平均选择攒钱 44.9%、买 800 以下基础装 36.7%、买 800 以上装备 18.5%。固定其余观测后，回合从 3 改到 15 时攒钱概率约由 70.7% 降到 51.9%；第 8 回合把血量从 90% 改到 20% 时约由 64.3% 升到 74.1%，证明策略确实依赖回合和血量，而非固定购买顺序。完整结果见 `sim/runs/coevolution-v1/eval/tactician100-buy-timing-vs-counter0.json`。
- 续训器补充了 `--lr-scale`、`--resume-update` 和独立 `--out`，可以从指定健康检查点续训而不自动继承退化后的 `latest.pt`；Python 全量测试 35 项通过。
- `sim/runs/coevolution-v3/` 从 v1 update 100 续训到 160（半学习率、熵 0.02、20% 冻结起点）。同种子 20269100/20269201/20269202 的 600 局筛选显示 update 140 对反打/研究/困难为 51.8% / 57.4% / 75.5%，对应起点为 50.8% / 57.3% / 73.3%，差异仍在抽样误差内；没有按最后一轮选取，也没有导出。
- `sim/coevolution-v4.json` 用各路线当前最好的健康快照重组联赛：v3 战术家与研究、v2 反打与困难。`coevolution-v4` 的 update 70 对反打/研究/困难/v2 反打/v1600 的 1000 局留出得分很强（61.5% / 55.0% / 87.1% / 62.1% / 80.5%），但对随机只有 87.5%，低于 92% 防退化门槛，因此淘汰。
- 正式选中候选是 `sim/runs/coevolution-v5/policies/tactician/ckpt_0050.pt`。`coevolution-v5` 使用同一健康起点配置、种子 20261813、35% 冻结起点、熵 0.025、75% 学习率，训练 80 轮并保留中间点。全新留出种子 20269401–20269406，每个条件 1000 局（温度 1.0、组合探索 0.2），相对 v3 起点的得分变化为：反打起点 54.90%→56.70%、研究起点 52.05%→55.75%、困难起点 75.35%→79.80%、v2 反打 51.80%→52.25%、v1600 71.80%→73.40%、随机 90.60%→92.30%。六项方向一致，但单个对手的增幅不大，不能宣称统计上全面压倒起点。
- 候选另做 3000 局随机检查（种子 20269408）为 **92.53%**，过 92% 门槛；2000 局自博弈（种子 20269409）平局 0.15%、最高行动攻击 42.5%、英雄极差 **67.5%**，仍远高于 20% 部署门槛。起点同种子英雄极差为 68.7%，说明偏科主要继承自整条谱系，并非本次训练新造成的退化，但候选仍不能加入线上权重池。
- 候选已导出到 `sim/runs/coevolution-v5/export/tactician.json`（815.7 KB，80,144 参数，SHA-256 `F3B272A640AF4CAEE6C4F6BBDF22CA55BEAF0FD3F2D4408324235D1C984EA18E`），并通过 JS `validateAiPolicy`。1000 局随机对手中命运圣剑、巨斧、泰坦均未购买，装备仍集中在布甲与板甲，装备多样性目标没有解决。按用户要求又以 `tactician` 型号写入 `sim/weights/tactician.json` 并注册到统一随机池，未覆盖其他五个权重；它仍未通过英雄极差部署门，只用于继续真人陪练和采集素材。

### 2026-12-18 混战训练与真人辅训（v6–v8）

- `sim/train_coevolution.py` 已支持只给指定参与者增加动作/购买行为克隆辅助损失；其他参与者仍只接受终局 PPO 训练。辅助系数按参与者配置，真人样本继续沿用 `sim/human_data.py` 的规则版本和权重。当时 `data/human-decisions.jsonl` 有 22 局、437 条动作样本和 67 条购买样本；其中 19 局属于旧规则，3 局属于当时现行规则（治疗 220、穿隙 `20/3/3/6`、狂怒 `0.05`），分别按 `0.35` 和 `1.0` 加权。
- `coevolution-v6` 从线上 v5 update 50 起，以较强真人辅训（动作 0.10、购买 0.10）混战训练 160 轮。对现有真人样本的贪心动作/购买命中率升到 63.6% / 80.6%，但 600 局随机评估仅 88.0%，攻击行动降到 31.9%，策略明显被示范分布拉偏，不能采用。
- `coevolution-v6-control` 用相同起点和参数训练 80 轮但不加真人辅训。正式门中随机 3000 局为 95.43%，对冻结 v5 的 1600 局为 49.875%（95% CI 47.55%–52.45%），自博弈英雄极差 52.08%；说明纯混战没有稳定提高棋力，也没有通过部署门槛。
- `coevolution-v7` 用较轻真人辅训（动作 0.01、购买 0.02）从 v5 update 50 续训 120 轮。对现有真人样本的动作/购买命中率为 53.1% / 62.7%；正式门随机 3000 局为 92.80%，对 v5 的 1600 局为 50.375%（95% CI 47.9%–52.8%），自博弈英雄极差 47.45%。它让购买头更接近真人样本，但棋力尚未显著超过 v5，且随机胜率略低于 v5 的 93.4%–93.7%，仍不能替代线上权重。候选检查点为 `sim/runs/coevolution-v7/policies/tactician/ckpt_0120.pt`，已隔离导出到 `sim/runs/coevolution-v7/export/tactician.json`。
- `coevolution-v8` 从 control update 80 继续训练 160 轮，学习率减半并使用动作 0.02、购买 0.03 的轻量辅训。最终 600 局随机评估为 91.83%，真人动作/购买命中率为 53.1% / 59.7%，没有优于 v7 或 v5；不继续这条分支。
- 截至 v8，没有正在运行的离线训练或评估进程；该阶段的 `tactician.json` 仍是 v5。后续 v9 已按上文更新为 41 维 update 120。
- 截至 v8，`tactician` 是 39 维输入、两层 256 的前馈网络。输入包含双方血量比例、攻击、当前生命规模、金币、技能冷却与已用次数、技能伤害/治疗、格挡、暴击率与倍率、特性层数、7 个英雄特性 one-hot，以及 `当前回合 / 22`。v9 已追加双方当前技能可用标记，但没有 RNN、历史特征或记忆模块，不能显式识别对手前几回合是在反复攻击、格挡、祈福还是攒钱；若要学习习惯仍需加入历史与节奏输入并重新训练。

## 当前状态

- 目前没有离线训练或评估进程；8010 主服务内启用了低频后台模型互搏，持续采集训练轨迹。
- 2026-12-18 真人陪练后调整了治疗技能：`沐浴神光` 的基础治疗量由 **240 下调为 220**，通用“恢复”行动仍为 250。战前战术导览已同步全部当前装备数值、格挡边界和技能说明。此前 11 场真人记录是在 240 规则下产生的；服务端会为新记录写入 `rules.skills`，后续训练/分析必须区分 240 与 220 两个规则版本。
- 2026-12-18 最新穿隙规则：**对手选择格挡时即触发（包括完全格挡与势均力敌），只有未被格挡不触发也不叠层**。本次伤害在叠层前计算，为 `溢出部分 + round(被格挡部分 × 当前穿透率)`；初始穿透 **20%**，结算后穿透率 **+3 个百分点**且原始攻击力 **+3**。最多 6 层，即最高穿透 **38%**、累计攻击 **+18**，满层后两者都不再增长。格挡本身的边界保持不变：攻击威力低于格挡值仍完全格挡并反击，相等不反击，高于格挡值只承受超出部分；穿隙在格挡结果上额外结算穿透伤害。狂战士「狂怒」为每层暴击率 +2%、暴击倍率 **+0.08**（最多 20 层，满层为 60% / 3.1×）；`crit_mult_norm` 继续按 `/2` 归一化。服务端新记录的 `rules.traits.graze.basePenetrationPct` 为 `20`、`penetrationStepPct` 与 `attackStep` 均为 `3`、`maxStacks` 为 `6`，且 `triggersOnAnyBlock` 为 `true`；`rules.traits.frenzy.multStep` 为 `0.08`。旧记录缺少这些字段或数值不同，包括上一版 `multStep:0.05`。
- 2026-12-18 AI 最后一回合动作掩码：第 22 回合结束后立即按血量比例判定，祈福的 +100 金币和 +10 攻击都没有后续价值，生命分支 +150 又严格弱于恢复的 +250；因此共享模型动作掩码从第 22 回合起禁止祈福，六个随机池模型与后续训练环境同时生效。人类玩家的原始行动规则不变。`sim/hb-env.mjs` 与 `ai.mjs` 共用 `buildActionMask`，新增 Python/JS 回归覆盖；当前 JavaScript 66 项、Python 35 项测试通过。
- 现有 `980`、原有四份内部权重、`counter` 权重和历史评估都产生于本次穿隙、狂怒数值调整之前，不能直接沿用其当前规则胜率或行为结论。本轮只完成规则、界面、战报、训练记录版本标记和测试同步，尚未重训或重评权重。
- 生产装备已按 2026-12-18 的结构重做：巨斧 560 金/+58 攻（与铁甲 440 金/+600 生命正好合计 1000 金），命运圣剑 700 金/+75 攻；新增板甲 800 金/+1200 生命；1100 金神装为泰坦之心 +3000 生命、荆棘护盾 +80 攻/+1600 生命。命运圣剑不再是祈福神装，两件神装都提供生命。刺客单剑为 215 攻，加一把匕首为 226 攻，按 95% 锚点计算都低于普通格挡 225，避免靠圣剑加匕首迅速形成压制；铁壁仍可成长到 300。
- 已新增 `sim/migrate_checkpoint.py`：将旧 9 维购买头按装备名称迁移到当前 10 维，旧装备 logits 原样保留，新增板甲初始化为零权重/`-20` 偏置。迁移件位于 `sim/runs/migrated-v19/`；它们是当前规则下可加载的研究起点，不代表已经学会板甲。运行时 `ai.mjs` 仍保留同类的只读加载适配。
- `sim/weights/hard.json` 仍是旧 v16 且未被覆盖；它现在只作为统一入口隐藏随机池的一员。旧权重在 39 维结构上仍可运行，但穿隙/狂怒/治疗规则已变化，不能把其旧胜率当成当前规则结论。
- 页面与大厅入口已统一为单个「人机对战」：不再提供简单、一般、困难或实验 980。`sim/weights/{easy,normal,hard,research,counter,tactician}.json` 的六个权重模型加内置 `berserker-rule` 规则模型组成七模型隐藏内部对手池，每次开局和重赛都等概率抽取；对局进行中的公开状态、SSE 与页面只暴露 `difficulty:"unified"` 和统一对手名 `AI·未知对手`。当前本地服务运行在 `http://localhost:8010`，后台模型互搏也已载入全部七个模型。
- 对局结束后的历史记录会用 `aiModel` 保存本局真实模型型号、显示名、update 和温度，并在历史列表与复盘页显示；复盘页会把型号放进 AI 一方信息卡中突出展示，面板和战报区随视口高度伸展。战报按 `玩家名（英雄）` 区分双方并记录双方全部购买，穿隙触发会明确写出叠层、攻击力变化与穿透率变化；旧复盘会按结构化事件和真人素材只读回填文案与购买，并保留其当时规则版本的原战报。旧版只有 `unified` 的记录会按对局 id 从同局真人素材自动回填，无法对应时显示“未知”。历史与复盘均不会回写或泄露玩家 token。
- 所有统一人机对局都会采集真人素材：完整对局结束向 `data/human-decisions.jsonl` 追加一行 `herobattle-human-v1`。当前记录写入 41 维观测；旧 39 维样本读取时按原冷却值补齐双方技能可用标记。记录包含规则/装备/特征版本、双方英雄技能与终局、逐回合局面和事件、人类行动与购买、AI 选择与概率、双方观测及合法掩码，不包含玩家 token。带最新穿隙 `20/3/3/6`、`triggersOnAnyBlock:true` 与狂怒 `multStep:0.08` 的规则样本训练权重为 `1.0`；历史规则样本（含上一版 `multStep:0.05`）按 `0.35` 降权，并在读取时校正治疗、狂怒与穿隙攻击特征。
- 本次狂怒 `multStep` 从 `0.05` 调到 `0.08` 后，之前基于旧倍率产出的权重与胜率评估不能直接当作当前规则结论；需要重新训练或重评。观测维度不变，`crit_mult_norm` 仍按实际暴击倍率 `/2` 计算，因此满层狂怒会从 1.25 变为 1.55。
- 圣骑士「守护」改为每层固定减免 0.25、最多 4 层（累计 −0.25 / −0.50 / −0.75 / −1.00），受到守护结算的暴击后获得「庇佑」，下一次普攻或格挡反击必暴。满层狂战士（3.1×）攻击满层守护时按 `max(1, 3.1 − 1.0) = 2.1×` 结算。
- 巨斧调整为 560 金/+58 攻，与铁甲 440 金合计正好 1000 金；旧权重和评估结果产生于 600 金/+62 攻版本，后续训练或比较前需要按新购买掩码重评。
- 新增后台模型互搏：主服务默认每 30 秒从七个模型中无放回随机抽两个不同模型（仅剩一个时自对弈）；六个权重模型随机英雄与技能，规则模型固定狂战士与治疗技能，用当前规则和同一 JS 推理打完整一局。每局压成独立 gzip 成员追加到 `data/selfplay-decisions.jsonl.gz`，样本 schema 为 `herobattle-selfplay-v1`。当前记录使用 41 维观测，旧 39 维记录可按特征名升级；记录双方模型 id、update、温度与权重指纹，逐回合计入观测、合法掩码、动作/购买、模型概率、包含随机探索混合的实际行为概率、logits、价值、结构化事件、最终状态与 ±1/0 终局收益；不写玩家历史，不含玩家 token。
- `sim/selfplay_data.py` 可读取拼接的 gzip 成员，拆成观测/掩码/动作/购买/行为概率/模型/席位/回合/胜负张量，并输出模型与结果覆盖统计。互搏数据是跨模型的行为策略轨迹，可用于行为克隆、离线 RL 或偏好分析；由于现有权重产生于最新穿隙规则之前，记录虽然带当前规则字段，策略选择仍来自旧权重，不能把样本动作当成当前规则下已验证的最优动作。
- 主服务可用 `--no-selfplay` 关闭互搏，用 `--selfplay-interval <毫秒>` 调整间隔；环境变量为 `HEROBATTLE_SELFPLAY=0` 与 `HEROBATTLE_SELFPLAY_INTERVAL_MS`（最小 1000 ms）。`GET /api/selfplay` 返回运行状态、完成局数、模型池和最近一局摘要。单元测试直接创建 `createHeroServer()` 时不会启动后台计时器，避免污染测试环境。
- 已新增反打规则教师 `sim/scripted_counter.py` 与真人素材加载器 `sim/human_data.py`：教师前段不买装备、用技能与格挡周旋，后段祈福攒钱并按局面购买板甲、泰坦/荆棘或攻击装收尾；训练器可把旧规则真人记录校正到当前 39 维特征后纳入带权行为克隆。
- 反打路线训练的最佳候选是 `sim/runs/ppo-equipment-v27-counter-refine/ckpt_1120.pt`，已导出为 `sim/weights/counter.json`（温度 `1.0`）并加入隐藏随机池，未覆盖 `hard.json`。独立留出 1600 局对 980 得分 56.125%，随机 92.6%，对反打教师 81.5%；但 PPO 最终仍偏向前期买甲和攻防混合，后段祈福与神装收尾路线没有保留，不能宣称已学会用户的完整反打思路。
- 本轮按“对 n-100/n-200/n-300 约 50%，对 v1600 和随机不低”口径完成的候选是 `sim/runs/ppo-equipment-v24-converge-to980/ckpt_0980.pt`，温度 `1.0`。新规则固定基线在 `sim/runs/equipment-baselines/`。种子 20263001、每代 4000 局：对 `880/780/680` 分别为 **50.8% / 52.2% / 51.1%**；种子 20263002：对迁移后的旧峰值 `v1600` 为 **65.0%**、随机 6000 局为 **96.3%**、自博弈平局 0.3%、主导行动攻击 49.9%。它达到用户重申的三代胜率标准，可以停止这条训练分支。
- `980` **没有通过**仓库原有的完整部署质量门：6000 局自博弈英雄极差为 **50.8%**，超过 20% 门槛。随机局祈福率降到 6.1%，板甲约 0.998 件/局，圣剑与泰坦几乎消失。因此它只作为“达到用户胜率标准”的研究候选，不覆盖 `sim/weights/hard.json`。
- 旧装备结构下的最强研究候选是 `sim/runs/ppo-scratch-v16-from405/ckpt_0420.pt`。它在三个新留出种子 20261381–20261383 全部通过质量门，合并得分 56.85% 胜过 update 295，并以 53.60% 显著胜过受控前基线 v15 update 405。它的第三个种子英雄差距为 19.8%，距 20% 门槛很近；对随机和旧困难档的表现也低于 v15 update 405，因此可以继续研究，暂不作为默认部署首选。
- 更均衡的候选是 `sim/runs/ppo-scratch-v15-from380-every5/ckpt_0405.pt`。它在种子 20261361–20261363 全部通过质量门，合并得分 52.99% 胜过 update 295、51.46% 胜过 update 380；随机得分 97.01%，英雄差距 9.56%，质量门余量更大。
- `sim/runs/ppo-scratch-v14-from380/ckpt_0405.pt` 是有效的探索结果，但训练时漏传 `--combo-update-every 5`，程序用了默认值 10，并非完全照交接配置运行。它保留作对照，不作为首选续训起点。
- 新规则下首个通过旧质量门的候选是 `sim/runs/ppo-equipment-v19b-from470/ckpt_0480.pt`，温度 `1.0`。两个独立留出种子的质量门均通过：随机得分 94.3% / 94.5%，自博弈英雄极差 18.7% / 18.5%，平局 0，主导行动约 43%。它显著胜过前一段 470（61.6%）。随机对局中圣剑 87 次、板甲 1848 次、泰坦 37 次、荆棘护盾 37 次；自博弈祈福率约 18.5%。对迁移后的旧困难档 v16 1600 局得分 41.5%，仍不适合直接替换线上困难档。
- v19b 最终 update 495 的随机得分更高（95.3%），但自博弈英雄极差 30.9%，已被淘汰，不从 495 续训。最终选择停在中间检查点 480。
- v19 第一段从迁移后的 v18 445 做购买头校准（教师从 700 金起接管购买示范，首回合给守卫/铁壁示范一次板甲），再训练到 470。470 在正式门中随机 90.5%、自博弈英雄极差 23.6%，未通过；随后从 470 起训练第二段，480 才首次连续通过质量门。
- 旧 v18 445 仍是上一版装备结构下的历史研究候选，未覆盖线上权重；当前工具已能为它生成 10 维迁移件，但它的购买价值来自旧圣剑与无板甲规则，不能当成新规则已收敛模型。
- 已执行“泰坦之心 +3000 → +2600、圣剑仍 +200”的旧结构隔离实验：从 v16 update 420 起按原受控配置训练到 update 495。在 +2600 下，495 的 1024 局首次可购诊断中 823 局到达条件，实际只抽到 1 次圣剑；泰坦条件概率约 99.5%，圣剑约 0.014%。独立的 2000 局正式评估仍是 0 次圣剑、1517 次泰坦，随机得分 95.78%。因此仅降低 400 生命并沿用原配方 75 个 update，没有让模型形成圣剑路线；该实验已被后续装备结构重做取代。

训练环境使用 `D:\mycuda\envs\mycuda\python.exe`。系统默认 Python 没有 PyTorch，训练和评估请使用该环境。

## 训练方法

目标范围是当前规则下的普通全信息对局。当前观测为 41 维：旧 39 维之外追加双方技能是否可用；旧 39 维权重仍可按名加载。双方英雄与技能组合覆盖 42 种情况。该模型不能代表决斗盲局。盲局需要单独调整观测环境和训练目标。

训练使用 PPO 自博弈和对手混合池。下列条目是较早 PPO 分支沿用的基础配方；本轮反打阶段另用 `counter` 教师与真人辅助损失，具体见后文。基础配置如下：

- 每轮使用 64 个并行环境，每个环境收集 2048 步，进行 4 轮 PPO 优化，minibatch 为 256。
- 模型结构为两层 128 单元，学习率为 `1e-5`，折扣因子为 `0.99`，GAE 为 `0.95`，熵系数为 `0.025`。
- 使用 `--policy-kl 0.2`，策略分布相对固定参考 `sim/runs/ppo-scratch-v4/ckpt_0275.pt` 约束。续训起点可以变化，KL 参考保持固定。
- 对手由随机策略、祈福规则教师、线上困难档 v16 和近期训练快照、历史锚点混合。近期设置为随机 `0.45`、教师 `0.10`、v16 `0.25`，其余由训练代码的快照和锚点池处理。v16 对手采样温度为 `0.35`。
- 开启 `--adaptive-heroes`。每 5 次更新基于近期相对英雄胜率调整采样权重，使用 Beta(2, 2) 平滑和 0.85 衰减，最低权重为 0.5。质量门仍均匀覆盖全部 42 种组合。
- 每次只训练约 25 个 update，每 5 个 update 保存检查点。训练阶段之间先评估，续训从已选出的较好检查点开始，不从最后一个 update 自动延续。

### 反打规则教师、真人素材与统一入口（2026-12-18）

- **反打教师**：`sim/scripted_counter.py` 模拟用户观察到的对手弱点。前段不购买装备，优先技能与格挡；第 10 回合后或对手较早残血时进入后段，祈福攒钱，950–1099 金优先等神装，800–949 金买板甲，并遵守动作/购买掩码。它用于给候选提供与 980 相反的前后期节奏示范。
- **已有真人素材**：`data/human-decisions.jsonl` 当时有 11 场、198 个行动样本、31 个购买样本，全部来自旧 240 治疗版本和 `research` 对手。`sim/human_data.py` 根据每步 `state` 校正受 220 治疗、穿隙攻击成长和狂怒改动影响的特征；旧样本以 `0.35` 权重、动作与购买辅助损失系数各 `0.35` 加入行为克隆，当前规则素材权重为 `1.0`。
- **行为克隆起点**：`sim/runs/ppo-equipment-v25-counter-bc-from980/` 从 980 起步，规则教师示范的行动占比为攻击 25.4%、技能 17.8%、祈福 12.2%、恢复 2.7%、格挡 41.8%。真人数据确实进入训练，但只用低权重作偏好辅助；在该起点上对旧真人样本的贪心行动命中率由 49.0% 降到 37.4%、购买命中率由 29.0% 降到 16.1%，购买 NLL 从 2.153 降到 0.747。不能把这解释成“已学会真人打法”。
- **PPO 第一段**：`sim/runs/ppo-equipment-v26-counter-from-bc/` 训练到 1080；1080 对 980 的 1000 局得分 55.75%（95% CI 52.4%–58.6%），对随机 92.7%，对反打教师 82.2%。但策略已回退为开局大量买板甲、基本不再祈福买神装，说明只靠当前奖励会覆盖示范路线。
- **精修与停止点**：`sim/runs/ppo-equipment-v27-counter-refine/` 从 1080 续训到 1140，选择 1120。独立留出种子 20263111 的 1600 局对 980 得分 **56.125%**（95% CI 53.62%–58.48%）；1000 局对随机 92.6%，1000 局对反打教师 81.5%。其行为是攻击 50.7%、技能 22.9%、祈福 4.1%、恢复 4.6%、格挡 17.8%，1600 局中没有购买圣剑、巨斧、泰坦或荆棘，板甲约 0.994 件/局、布甲约 2.26 件/局。
- **结论**：这条候选加强了通用棋力，但没有保持“前段不买、后段祈福、装备收尾”的路线，也没有解决英雄极差和装备多样性问题；因此只作为统一入口的隐藏研究对手，不替换 `hard.json`，不宣称反打路线训练成功。

质量门候选温度统一用 `1.0`。质量门条件为随机对手得分不低于 92%，自博弈平局率不高于 15%，英雄最高与最低得分差不大于 20%，单一行动占比不超过 80%。质量门通过只表示模型没有明显退化，不表示它已经收敛或可以部署。

## 最近结果

| 候选 | 留出种子 | 对 295 得分与 95% CI | 随机得分 | 自博弈平局 | 英雄差距 | 结论 |
|---|---:|---:|---:|---:|---:|---|
| update 335 | 20261322 | 51.8%（49.5%–54.2%），p=0.133 | 96.5% | 6.5% | 15.6% | 质量门通过，未证明胜过 295 |
| update 355 | 20261324 | 54.1%（51.8%–56.5%），p=0.00065 | 96.3% | 6.4% | 16.9% | 通过，作为筛选结果 |
| update 355 | 20261325 | 53.3%（50.9%–55.7%），p=0.0068 | 96.1% | 7.3% | 13.2% | 通过，独立确认支持胜过 295 |
| update 360 | 20261324 | 52.8%（50.5%–55.2%），p=0.019 | 96.4% | 6.5% | 24.3% | 英雄差距超标，淘汰 |
| update 380 | 20261327 | 54.4%（52.1%–56.8%），p=0.00027 | 97.0% | 5.0% | 12.1% | 通过，作为筛选结果 |
| update 380 | 20261328 | 51.9%（49.5%–54.3%），p=0.12 | 96.2% | 6.1% | 7.7% | 通过，但未确认胜过 295 |

随后对 update 355、380 在预先固定的种子 20261331–20261333 做了完整复测，二者在三个种子都通过质量门：

| 候选 | 对 295 合并得分（4800 局） | 随机得分（6000 局） | 自博弈英雄差距（6000 局） | 对旧困难 v16（4800 局） |
|---|---:|---:|---:|---:|
| update 355 | 53.56%（52.20%–54.92%） | 95.68% | 14.26% | 22.15% |
| update 380 | 53.49%（52.12%–54.86%） | 96.66% | 11.59% | 23.04% |

二者在三个种子上的直接对战没有显著差异。380 的质量门余量、随机得分和困难档得分更好，因此被选为下一段受控续训起点。

v14–v16 续训与验证结果：

| 候选 | 训练配置 | 正式留出种子 | 对 295 合并得分 | 随机得分 | 自博弈英雄差距 | 对旧困难 v16 | 结论 |
|---|---|---|---:|---:|---:|---:|---|
| v14 update 405 | 从 380；弱势英雄权重实际每 10 次更新 | 20261351–20261353 | 55.47% | 96.25% | 13.43% | 未作为部署比较 | 探索候选，配置有偏差 |
| v15 update 405 | 从 380；每 5 次更新弱势英雄权重 | 20261361–20261363 | 52.99% | 97.01% | 9.56% | 23.29% | 均衡研究候选 |
| v16 update 420 | 从 v15 405；每 5 次更新弱势英雄权重 | 20261381–20261383 | 56.85% | 95.98% | 16.25% | 22.10% | 最强研究候选，稳定性余量较小 |

关键直接对战：

- v15 405 对 update 380：51.46%，95% CI 50.08%–52.84%，p=0.040。
- v16 420 对 v15 405：53.60%，95% CI 52.23%–54.98%，p=3.3e-7。
- v16 420 对探索候选 v14 405：50.83%，95% CI 49.45%–52.21%，p=0.24，未确认差异。

随机对手对局中的行为（v15 405 → v16 420）：

- 祈福行动占比：20.13% → 19.41%。
- 布甲：1.791 → 1.679 件/局，平均购买回合 13.19 → 13.43。
- 泰坦之心：0.871 → 0.843 件/局，平均购买回合 5.44 → 5.60。
- `sim/eval.py` 现在额外输出 `buy_timing`，回合按每局从 1 开始的决策步计。旧报告没有这一字段；20261331–20261333 的随机对局另以 `vs_random-timing.json` 补跑了购买时机。

update 355 在随机对局中的祈福率约 20.2%，泰坦之心约 0.884 件/局。对困难档 v16 时，祈福率约 45.6%，泰坦之心约 0.224 件/局。对 v16 的单次测试为 1600 局，update 355 得分 22.4%（95% CI 20.5%–24.5%）。这项对局使用候选温度 `1.0`、v16 温度 `0.35`，适用于当前计划的候选采样方式。若更换候选运行温度，必须按新温度复测。

update 355 的两个已查看种子合计得分为 53.7%（95% CI 52.1%–55.4%）。其中一个种子用于筛选 checkpoint，所以这个合并结果有筛选偏差。独立种子 20261325 的单独结果更适合确认，仍需另外 2–3 个新种子复测。

## 接手后的计划

1. `sim/weights/hard.json` 保持旧 v16。`980` 达成用户重申的三代胜率标准，但未过英雄极差门槛且买装路线高度集中，不能直接替换线上权重。
2. 这条长训分支可停在 `980`。若目标是继续追求部署，下一阶段应先解决英雄极差和买装多样性，再从仍通过完整质量门的 `480` 做受控实验，不要把继续提高旧基线胜率当作唯一目标。
3. 新规则固定基线位于 `sim/runs/equipment-baselines/`；当前 `980` 的 `n-100/n-200/n-300` 对应 `880/780/680`。不要把这些新规则基线混回旧 9 维 `sim/baselines/`。
4. 旧 v15 405 / v16 420 是旧装备结构的部署比较对象；若以后切换装备规则，必须重新做当前规则下的直接对战与 JS 端到端验证，不能沿用旧规则得分。
5. 装备结构先保持本轮数值，不因单个模型没通过质量门回退。新板甲、被削弱的圣剑和两件神装是否平衡，仍要以各英雄、各构筑的真实路线选择判断。
6. 决斗盲局仍需单独建立观测遮罩和训练环境。普通全信息模型的行为与胜负不能直接当作盲局结论。

## 常用评估命令

PowerShell 中使用训练环境运行。输出目录和种子需要为每个实验设置唯一值。

```powershell
& 'D:\mycuda\envs\mycuda\python.exe' -u sim/stop_eval.py gate `
  --candidate sim/runs/ppo-scratch-v12-from335/ckpt_0355.pt `
  --reference sim/runs/ppo-scratch-v6-kl02/ckpt_0295.pt `
  --games 1600 --random-games 2000 --self-games 2000 `
  --seed 20261331 --temperature 1.0 --jobs 3 `
  --out-dir sim/runs/stop-eval/holdout-u355-seed20261331
```

候选与当前困难档 v16 的直接评估需要显式设置两边温度。候选为 `1.0`，v16 为线上 `0.35`。

```powershell
& 'D:\mycuda\envs\mycuda\python.exe' -u sim/eval.py `
  --model sim/runs/ppo-scratch-v12-from335/ckpt_0355.pt `
  --opponent sim/runs/ppo-robust-v16/ckpt_1125.pt `
  --games 1600 --seed 20261331 `
  --temperature 1.0 --opponent-temperature 0.35 --device cuda `
  --combos sim/combos.json --combo-explore 0 `
  --out sim/runs/stop-eval/holdout-u355-seed20261331/vs-hard-v16.json
```

所有训练检查点、评估报告和规则版本需保留。只有确认候选的运行温度、规则版本和独立种子结果后，才考虑改动 `sim/weights/hard.json`。

研究候选的隔离导出命令：

```powershell
& 'D:\mycuda\envs\mycuda\python.exe' sim/export_weights.py `
  --checkpoint sim/runs/ppo-scratch-v16-from405/ckpt_0420.pt `
  --out sim/runs/ppo-scratch-v16-from405/export-t1.0/hard.json `
  --id hard --temperature 1.0
```

导出的 JSON 已通过 `ai.mjs` 的结构校验，但还没有替换 `sim/weights/hard.json`。
