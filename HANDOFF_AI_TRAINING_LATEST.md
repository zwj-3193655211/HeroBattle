# AI 训练交接

更新日期为 2026-12-18。完整实验轨迹和早期结果见 [HANDOFF_SCRATCH_TRAINING.md](D:/HeroBattle/HANDOFF_SCRATCH_TRAINING.md)。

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
