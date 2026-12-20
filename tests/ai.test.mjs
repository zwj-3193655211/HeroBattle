// tests/ai.test.mjs - 服务端纯 JS 推理与三档权重校验
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {
  AI_DIFFICULTIES,
  AI_DIFFICULTY_ORDER,
  RULE_AI_ID,
  RULE_AI_LOADOUT,
  UNIFIED_AI_POLICY_ORDER,
  chooseUnifiedAiDifficulty,
  chooseAiLoadout,
  chooseAiMove,
  clearAiPolicyCache,
  createRuleAiState,
  isRuleAiPolicy,
  loadAiPolicy,
  policyLogits,
  specialistHeroIndex,
  unifiedAiPolicyOrder,
  updateRuleAiState,
  validateAiPolicy,
} from '../ai.mjs';
import {
  ACTIONS,
  EQUIPMENT_POOL,
  HERO_POOL,
  MAX_ROUNDS,
  SKILL_LIST,
  createFighter,
} from '../game.mjs';
import {
  HeroBattleEnv,
  FEATURE_NAMES,
  FEATURE_SIZE,
  LEGACY_FEATURE_NAMES,
  buildFeatures,
  makeRng,
} from '../sim/hb-env.mjs';

test('AI：三档正式权重与实验权重均可加载，特征/动作/装备顺序与训练端一致', () => {
  clearAiPolicyCache();
  assert.deepEqual(AI_DIFFICULTY_ORDER, ['easy', 'normal', 'hard', 'research']);
  for (const difficulty of AI_DIFFICULTY_ORDER) {
    const policy = loadAiPolicy(difficulty);
    assert.equal(policy.id, difficulty);
    assert.equal(policy.feature_names.length, 39);
    assert.deepEqual(policy.feature_names, LEGACY_FEATURE_NAMES);
    assert.deepEqual(policy.actions, ACTIONS);
    assert.deepEqual(policy.items, EQUIPMENT_POOL.map((item) => item.name));
    assert.match(AI_DIFFICULTIES[difficulty].name, /^AI·/);
    assert.ok(Number.isFinite(policy.inference.temperature));
  }
  const research = loadAiPolicy('research');
  assert.equal(research.inference.temperature, 1.0);
  assert.equal(research.source.update, 980);
  assert.equal(AI_DIFFICULTIES.research.label, '实验980');
  assert.equal(AI_DIFFICULTIES.research.name, 'AI·实验980');
});

test('AI：旧 39 维权重可读取当前 41 维输入并按特征名兼容投影', () => {
  const policy = loadAiPolicy('normal');
  const self = createFighter(0, 0);
  const opp = createFighter(1, 1);
  const features = buildFeatures(self, opp, 1);
  assert.equal(features.length, FEATURE_SIZE);
  const out = policyLogits(policy, features);
  const legacy = policyLogits(policy, features.slice(0, LEGACY_FEATURE_NAMES.length));
  assert.deepEqual(out, legacy);
  assert.equal(out.action.length, ACTIONS.length);
  assert.equal(out.buy.length, EQUIPMENT_POOL.length + 1);
  assert.ok(Number.isFinite(out.value));
  assert.ok(out.action.every(Number.isFinite));
  assert.ok(out.buy.every(Number.isFinite));
});

test('AI：统一入口只抽实际存在的内部权重，抽签结果不依赖调用方指定难度', () => {
  const first = chooseUnifiedAiDifficulty(() => 0);
  const last = chooseUnifiedAiDifficulty(() => 0.999999);
  assert.ok(UNIFIED_AI_POLICY_ORDER.includes(first));
  assert.ok(UNIFIED_AI_POLICY_ORDER.includes(last));
  assert.equal(loadAiPolicy(first).id, first);
  assert.equal(loadAiPolicy(last).id, last);
});

test('AI：JS 推理与 Python checkpoint 在同一局面下数值一致', () => {
  const env = new HeroBattleEnv();
  const obs = env.reset({ heroes: [2, 5], skills: [0, 3], seed: 42 });
  const out = policyLogits(loadAiPolicy('hard'), obs.seats[0].features);
  // 基准值由 sim/runs/ppo-robust-v16/ckpt_1125.pt 在同一 39 维特征上前向得到
  // （30 回合规则：round_norm = 1/30）。
  // 2026-12-20 英雄补强规则后基础暴击率 20% → 30%，第 9 / 28 维（自身与对手暴击率）变化，
  // 基准值由 sim/runs/regen_ai_baseline.py 重新生成；旧规则基准为 2.919363258334239 等。
  assert.ok(Math.abs(out.action[1] - 2.9138951301574707) < 2e-5);
  assert.ok(Math.abs(out.action[2] - (-2.2325332164764404)) < 2e-5);
  assert.ok(Math.abs(out.buy[4] - 2.6431572437286377) < 2e-5);
  assert.ok(Math.abs(out.value - 0.40307697653770447) < 2e-5);
});

test('AI：冷却中的技能被掩码，所有难度只返回合法行动与买得起的装备', () => {
  for (const difficulty of AI_DIFFICULTY_ORDER) {
    const rng = makeRng(12345);
    for (let i = 0; i < 80; i++) {
      const self = createFighter(i % HERO_POOL.length, i % SKILL_LIST.length);
      const opp = createFighter((i + 3) % HERO_POOL.length, (i + 2) % SKILL_LIST.length);
      if (i % 4 === 0) self.coolDown = 2;
      const choice = chooseAiMove({ difficulty, self, opp, round: (i % MAX_ROUNDS) + 1, rng });
      assert.ok(ACTIONS.includes(choice.action));
      if (choice.action === 'skill') assert.equal(self.coolDown, 0);
      if (choice.buyIndex >= 0) {
        assert.ok(choice.buyIndex < EQUIPMENT_POOL.length);
        assert.ok(self.gold >= EQUIPMENT_POOL[choice.buyIndex].price);
      }
      assert.equal(choice.fallback, false);
    }
  }
});

test('AI：最后两回合的祈福被掩码，随机池中的模型都不会选择', () => {
  const self = createFighter(0, 0);
  const opp = createFighter(1, 1);
  for (const difficulty of UNIFIED_AI_POLICY_ORDER) {
    const before = chooseAiMove({
      difficulty,
      self,
      opp,
      round: MAX_ROUNDS - 2,
      rng: () => 0.999999,
    });
    assert.equal(before.actionMask[ACTIONS.indexOf('pray')], 1);
    const penultimate = chooseAiMove({
      difficulty,
      self,
      opp,
      round: MAX_ROUNDS - 1,
      rng: () => 0.999999,
    });
    assert.equal(penultimate.actionMask[ACTIONS.indexOf('pray')], 0);
    assert.notEqual(penultimate.action, 'pray');
    const last = chooseAiMove({
      difficulty,
      self,
      opp,
      round: MAX_ROUNDS,
      rng: () => 0.999999,
    });
    assert.equal(last.actionMask[ACTIONS.indexOf('pray')], 0);
    assert.notEqual(last.action, 'pray');
  }
});

test('AI：sequence 权重按剩余金币连续购买，最多 max_buys 件', () => {
  const base = loadAiPolicy('normal');
  const buyBias = new Array(EQUIPMENT_POOL.length + 1).fill(-10000);
  buyBias[0] = 0;
  buyBias[1] = 10000; // 强选匕首（0 号装备，120 金）
  const sequencePolicy = {
    ...base,
    buy_mode: 'sequence',
    max_buys: 3,
    inference: {
      ...base.inference,
      temperature: 0.05,
      random_action_rate: 0,
      random_buy_rate: 0,
    },
    heads: {
      ...base.heads,
      buy: { ...base.heads.buy, bias: buyBias },
    },
  };
  validateAiPolicy(sequencePolicy);

  const opp = createFighter(0, 0);
  const rich = createFighter(3, 0);
  rich.gold = 1000;
  const richChoice = chooseAiMove({
    difficulty: 'hard',
    self: rich,
    opp,
    round: 1,
    policy: sequencePolicy,
    rng: makeRng(5),
  });
  assert.deepEqual(richChoice.buyIndices, [0, 0, 0], '金币充足时买满 max_buys 件');
  assert.equal(richChoice.buyIndex, 0);
  assert.equal(richChoice.buyChoice, 1);
  assert.equal(richChoice.features.length, FEATURE_SIZE);

  const poor = createFighter(3, 0);
  poor.gold = 250; // 只能买两把匕首（240），第三槽位掩码只剩停止
  const poorChoice = chooseAiMove({
    difficulty: 'hard',
    self: poor,
    opp,
    round: 1,
    policy: sequencePolicy,
    rng: makeRng(5),
  });
  assert.deepEqual(poorChoice.buyIndices, [0, 0]);
});

test('AI：实验决策返回可供真人偏好分析使用的观测、掩码与概率', () => {
  const self = createFighter(5, 0);
  const opp = createFighter(2, 3);
  self.gold = 710;
  const choice = chooseAiMove({
    difficulty: 'research',
    self,
    opp,
    round: 7,
    rng: makeRng(2026),
  });
  assert.equal(choice.policyId, 'research');
  assert.equal(choice.features.length, FEATURE_SIZE);
  assert.deepEqual(choice.actionMask, [1, 1, 1, 1, 1]);
  assert.equal(choice.buyMask[0], 1);
  assert.equal(choice.buyMask[EQUIPMENT_POOL.findIndex((item) => item.name === '命运圣剑') + 1], 1);
  assert.equal(choice.buyMask[EQUIPMENT_POOL.findIndex((item) => item.name === '板甲') + 1], 0);
  assert.ok(Math.abs(choice.actionProbabilities.reduce((a, b) => a + b, 0) - 1) < 1e-9);
  assert.ok(Math.abs(choice.buyProbabilities.reduce((a, b) => a + b, 0) - 1) < 1e-9);
  assert.ok(choice.actionProbabilities[choice.actionIndex] > 0);
  assert.ok(choice.buyProbabilities[choice.buyChoice] > 0);
  assert.equal(choice.actionLogits.length, ACTIONS.length);
  assert.equal(choice.buyLogits.length, EQUIPMENT_POOL.length + 1);
  assert.ok(Number.isFinite(choice.value));
  assert.equal(choice.actionRandomized, false);
  assert.equal(choice.buyRandomized, false);
  assert.ok(Math.abs(
    choice.actionBehaviorProbability - choice.actionProbabilities[choice.actionIndex],
  ) < 1e-12);
  assert.ok(Math.abs(
    choice.buyBehaviorProbability - choice.buyProbabilities[choice.buyChoice],
  ) < 1e-12);
});

test('AI：权重文件缺失时仍返回合法随机行动，不阻断人机开局', () => {
  const self = createFighter(2, 0);
  self.coolDown = 1;
  const opp = createFighter(3, 4);
  const choice = chooseAiMove({
    difficulty: 'hard',
    self,
    opp,
    round: 3,
    rng: makeRng(99),
    weightsDir: 'Z:\\definitely-missing-herobattle-weights',
  });
  assert.equal(choice.fallback, true);
  assert.ok(ACTIONS.includes(choice.action));
  assert.notEqual(choice.action, 'skill');
  if (choice.buyIndex >= 0) {
    assert.ok(self.gold >= EQUIPMENT_POOL[choice.buyIndex].price);
  }
});

test('规则模型：只绑定狂战士与治疗技能，首回合用 1000 金购买巨斧和铁甲并施放技能', () => {
  const policy = loadAiPolicy(RULE_AI_ID);
  assert.equal(isRuleAiPolicy(policy), true);
  assert.equal(policy.label, '狂战士规则');
  assert.equal(HERO_POOL[RULE_AI_LOADOUT.heroIndex].name, '狂战士');
  assert.equal(SKILL_LIST[RULE_AI_LOADOUT.skillIndex].name, '沐浴神光');
  assert.ok(UNIFIED_AI_POLICY_ORDER.includes(RULE_AI_ID));

  const self = createFighter(RULE_AI_LOADOUT.heroIndex, RULE_AI_LOADOUT.skillIndex);
  const opp = createFighter(0, 0);
  const state = createRuleAiState();
  const choice = chooseAiMove({
    difficulty: RULE_AI_ID,
    self,
    opp,
    round: 1,
    rng: () => 0.99,
    state,
  });
  const axeIndex = EQUIPMENT_POOL.findIndex((item) => item.name === '巨斧');
  const ironArmorIndex = EQUIPMENT_POOL.findIndex((item) => item.name === '铁甲');

  assert.equal(choice.action, 'skill');
  assert.deepEqual(choice.actionProbabilities, [0, 1, 0, 0, 0]);
  assert.deepEqual(choice.buyIndices, [axeIndex, ironArmorIndex]);
  assert.equal(EQUIPMENT_POOL[axeIndex].price + EQUIPMENT_POOL[ironArmorIndex].price, self.gold);
  assert.equal(choice.policyId, RULE_AI_ID);
  assert.equal(choice.fallback, false);
  assert.equal(state.openingPurchaseDone, true);
});

test('规则模型：冷却时仅按祈福概率在攻击与祈福间选择，祈福概率按事件增减', () => {
  const self = createFighter(RULE_AI_LOADOUT.heroIndex, RULE_AI_LOADOUT.skillIndex);
  const opp = createFighter(0, 0);
  self.coolDown = 2;
  const state = createRuleAiState();

  let choice = chooseAiMove({
    difficulty: RULE_AI_ID,
    self,
    opp,
    round: 2,
    rng: () => 0,
    state,
  });
  assert.equal(choice.action, 'attack');
  assert.deepEqual(choice.actionProbabilities, [1, 0, 0, 0, 0]);

  updateRuleAiState(state, [
    { type: 'attack', actor: 0, outcome: 'fullBlock' },
    { type: 'attack', actor: 1, outcome: 'hit' },
  ], 0);
  assert.equal(state.prayerChancePct, 20);
  choice = chooseAiMove({
    difficulty: RULE_AI_ID,
    self,
    opp,
    round: 3,
    rng: () => 0.19,
    state,
  });
  assert.equal(choice.action, 'pray');
  assert.deepEqual(choice.actionProbabilities, [0.8, 0, 0.2, 0, 0]);
  choice = chooseAiMove({
    difficulty: RULE_AI_ID,
    self,
    opp,
    round: 3,
    rng: () => 0.2,
    state,
  });
  assert.equal(choice.action, 'attack');

  updateRuleAiState(state, [{ type: 'attack', actor: 0, outcome: 'hit' }], 0);
  assert.equal(state.prayerChancePct, 5);
  updateRuleAiState(state, [{ type: 'attack', actor: 0, outcome: 'tie' }], 0);
  assert.equal(state.prayerChancePct, 0);
  updateRuleAiState(state, [{ type: 'skill', actor: 0, damage: 0, heal: 220 }], 0);
  assert.equal(state.prayerChancePct, 0);
});

test('规则模型：祈福成功后的下一回合只买一件布甲，被打断不会购买', () => {
  const self = createFighter(RULE_AI_LOADOUT.heroIndex, RULE_AI_LOADOUT.skillIndex);
  const opp = createFighter(0, 0);
  const state = createRuleAiState();
  state.openingPurchaseDone = true;
  self.coolDown = 2;
  self.gold = 100;
  const clothArmorIndex = EQUIPMENT_POOL.findIndex((item) => item.name === '布甲');

  updateRuleAiState(state, [{ type: 'pray', actor: 0, success: false }], 0);
  let choice = chooseAiMove({
    difficulty: RULE_AI_ID,
    self,
    opp,
    round: 4,
    rng: () => 0,
    state,
  });
  assert.deepEqual(choice.buyIndices, []);

  updateRuleAiState(state, [{ type: 'pray', actor: 0, success: true }], 0);
  assert.equal(state.pendingArmorPurchase, true);
  choice = chooseAiMove({
    difficulty: RULE_AI_ID,
    self,
    opp,
    round: 5,
    rng: () => 0,
    state,
  });
  assert.deepEqual(choice.buyIndices, [clothArmorIndex]);
  assert.equal(state.pendingArmorPurchase, false);

  choice = chooseAiMove({
    difficulty: RULE_AI_ID,
    self,
    opp,
    round: 6,
    rng: () => 0,
    state,
  });
  assert.deepEqual(choice.buyIndices, []);
});

test('规则模型：祈福概率限制在 0–100%，最后一回合仍遵守禁止祈福掩码', () => {
  const self = createFighter(RULE_AI_LOADOUT.heroIndex, RULE_AI_LOADOUT.skillIndex);
  const opp = createFighter(0, 0);
  self.coolDown = 2;
  const state = createRuleAiState();
  for (let i = 0; i < 8; i += 1) {
    updateRuleAiState(state, [{ type: 'attack', actor: 0, outcome: 'fullBlock' }], 0);
  }
  assert.equal(state.prayerChancePct, 100);
  const last = chooseAiMove({
    difficulty: RULE_AI_ID,
    self,
    opp,
    round: MAX_ROUNDS,
    rng: () => 0,
    state,
  });
  assert.equal(last.action, 'attack');
  assert.equal(last.actionMask[ACTIONS.indexOf('pray')], 0);
});

test('AI：精英池 manifest 决定统一入口顺序并从 pool 目录加载权重', () => {
  const weightsDir = fs.mkdtempSync(path.join(os.tmpdir(), 'herobattle-pool-'));
  const poolDir = path.join(weightsDir, 'pool');
  fs.mkdirSync(poolDir, { recursive: true });
  const source = JSON.parse(fs.readFileSync(path.resolve('sim/weights/normal.json'), 'utf8'));
  source.id = 'pool-alpha';
  source.label = '池测试模型';
  fs.writeFileSync(path.join(poolDir, 'pool-alpha.json'), JSON.stringify(source));
  fs.writeFileSync(
    path.join(poolDir, 'manifest.json'),
    JSON.stringify({ models: [{ id: 'pool-alpha' }] }),
  );

  assert.deepEqual(unifiedAiPolicyOrder(weightsDir), ['pool-alpha', RULE_AI_ID]);
  assert.equal(chooseUnifiedAiDifficulty(() => 0, weightsDir), 'pool-alpha');
  assert.equal(chooseUnifiedAiDifficulty(() => 0.999999, weightsDir), RULE_AI_ID);
  clearAiPolicyCache();
  assert.equal(loadAiPolicy('pool-alpha', weightsDir).label, '池测试模型');
});

test('AI：专精模型绑定英雄，manifest 的 specialists 也会进入随机池', () => {
  const weightsDir = fs.mkdtempSync(path.join(os.tmpdir(), 'herobattle-specialist-'));
  const poolDir = path.join(weightsDir, 'pool');
  fs.mkdirSync(poolDir, { recursive: true });
  const source = JSON.parse(fs.readFileSync(path.resolve('sim/weights/normal.json'), 'utf8'));
  source.id = 'pool-spec-warrior';
  source.label = '战士专精测试';
  source.specialist_hero = '战士';
  fs.writeFileSync(path.join(poolDir, 'pool-spec-warrior.json'), JSON.stringify(source));
  fs.writeFileSync(
    path.join(poolDir, 'manifest.json'),
    JSON.stringify({
      models: [{ id: 'pool-alpha' }],
      specialists: [{ id: 'pool-spec-warrior', specialist_hero: '战士' }],
    }),
  );
  const sourceAlpha = JSON.parse(fs.readFileSync(path.resolve('sim/weights/normal.json'), 'utf8'));
  sourceAlpha.id = 'pool-alpha';
  fs.writeFileSync(path.join(poolDir, 'pool-alpha.json'), JSON.stringify(sourceAlpha));

  assert.deepEqual(
    unifiedAiPolicyOrder(weightsDir),
    ['pool-alpha', 'pool-spec-warrior', RULE_AI_ID],
  );
  assert.equal(chooseUnifiedAiDifficulty(() => 0.5, weightsDir), 'pool-spec-warrior');
  clearAiPolicyCache();
  const specialist = loadAiPolicy('pool-spec-warrior', weightsDir);
  assert.equal(specialistHeroIndex(specialist), HERO_POOL.findIndex((hero) => hero.name === '战士'));
  assert.equal(specialistHeroIndex(loadAiPolicy('pool-alpha', weightsDir)), -1);
  assert.equal(specialistHeroIndex(loadAiPolicy(RULE_AI_ID, weightsDir)), -1);

  const warriorIndex = HERO_POOL.findIndex((hero) => hero.name === '战士');
  for (const roll of [0, 0.5, 0.999999]) {
    const loadout = chooseAiLoadout('pool-spec-warrior', () => roll, weightsDir);
    assert.equal(loadout.heroIndex, warriorIndex);
    assert.ok(loadout.skillIndex >= 0 && loadout.skillIndex < SKILL_LIST.length);
  }
  const ruleLoadout = chooseAiLoadout(RULE_AI_ID, () => 0.5, weightsDir);
  assert.deepEqual(ruleLoadout, RULE_AI_LOADOUT);
  const randomLoadout = chooseAiLoadout('pool-alpha', () => 0.5, weightsDir);
  assert.equal(randomLoadout.heroIndex, Math.floor(0.5 * HERO_POOL.length));
  clearAiPolicyCache();
});
