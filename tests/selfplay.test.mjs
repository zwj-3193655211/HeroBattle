// tests/selfplay.test.mjs - 后台模型互搏与训练轨迹结构
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import zlib from 'node:zlib';

process.env.HEROBATTLE_DATA_DIR = fs.mkdtempSync(path.join(os.tmpdir(), 'herobattle-selfplay-test-'));

const { FEATURE_SIZE, makeRng } = await import('../sim/hb-env.mjs');
const {
  RULE_AI_ID,
  loadAiPolicy,
  UNIFIED_AI_POLICY_ORDER,
} = await import('../ai.mjs');
const {
  SELFPLAY_SCHEMA,
  chooseSelfplayPolicyPair,
  createSelfPlayWorker,
  loadSelfplayPolicies,
  runSelfplayMatch,
} = await import('../selfplay.mjs');
const {
  SELFPLAY_TRAINING_FILE,
  appendSelfplayTraining,
} = await import('../store.mjs');

test('模型互搏：完整一局会保存双方全部模型决策与终局结果', () => {
  const policies = [loadAiPolicy('easy'), loadAiPolicy('hard')];
  const record = runSelfplayMatch({
    policies,
    seed: 20261218,
    now: 1797570000000,
    id: 'selfplay-test',
  });

  assert.equal(record.schema, SELFPLAY_SCHEMA);
  assert.equal(record.id, 'selfplay-test');
  assert.deepEqual(record.policies.map((policy) => policy.id), ['easy', 'hard']);
  assert.equal(record.players.length, 2);
  assert.equal(record.players[0].policyId, 'easy');
  assert.equal(record.players[1].policyId, 'hard');
  assert.ok(record.result.rounds >= 1 && record.result.rounds <= 30);
  assert.equal(record.rounds.length, record.result.rounds);
  assert.equal(record.result.winnerPolicyId, record.policies[record.result.winnerSeat]?.id ?? null);
  assert.equal(record.rules.traits.graze.basePenetrationPct, 20);
  assert.equal(record.rules.traits.graze.penetrationStepPct, 3);
  assert.equal(record.rules.traits.graze.attackStep, 3);
  assert.equal(record.rules.traits.graze.maxStacks, 6);
  assert.equal(record.rules.traits.graze.triggersOnAnyBlock, true);

  let decisionCount = 0;
  for (const round of record.rounds) {
    assert.equal(round.decisions.length, 2);
    assert.equal(round.actions.length, 2);
    assert.equal(round.start.length, 2);
    assert.equal(round.end.length, 2);
    for (const decision of round.decisions) {
      decisionCount += 1;
      assert.equal(decision.kind, 'ai-policy');
      assert.equal(decision.features.length, FEATURE_SIZE);
      assert.equal(decision.actionMask.length, 5);
      assert.equal(decision.buyMask.length, 10);
      assert.equal(decision.actionMask[decision.chosen.actionIndex], 1);
      assert.equal(decision.buyMask[decision.chosen.buyChoice], 1);
      assert.equal(decision.actionLogits.length, 5);
      assert.equal(decision.buyLogits.length, 10);
      assert.ok(Number.isFinite(decision.value));
      assert.ok(Number.isFinite(decision.actionBehaviorProbability));
      assert.ok(Number.isFinite(decision.buyBehaviorProbability));
      assert.ok(decision.actionBehaviorProbability > 0);
      assert.ok(decision.buyBehaviorProbability > 0);
      assert.equal(decision.fallback, false);
    }
  }
  assert.equal(decisionCount, record.result.rounds * 2);

  const last = record.rounds.at(-1);
  assert.ok(last.terminal);
  assert.equal(last.terminal.winnerSeat, record.result.winnerSeat);
  assert.deepEqual(last.terminal.returns, record.result.returns);
  assert.equal(
    record.players.filter((player) => player.outcome === 'win').length,
    record.result.winnerSeat === null ? 0 : 1,
  );
  assert.doesNotMatch(JSON.stringify(record), /"token"/);
});

test('模型互搏：专精模型固定绑定英雄，技能仍随机', () => {
  const base = loadAiPolicy('easy');
  const specialist = { ...base, id: 'specialist-test-warrior', specialist_hero: '战士' };
  const record = runSelfplayMatch({
    policies: [specialist, base],
    seed: 20261219,
    now: 1797570000000,
    id: 'selfplay-specialist-test',
  });
  assert.equal(record.players[0].policyId, 'specialist-test-warrior');
  assert.equal(record.players[0].hero, '战士');
  assert.ok(record.players[0].heroIndex >= 0);
});

test('模型互搏：模型池中随机抽两个不同策略，只有一个时才允许自对弈', () => {
  const policies = UNIFIED_AI_POLICY_ORDER.map((id) => loadAiPolicy(id));
  for (let seed = 1; seed <= 30; seed += 1) {
    const pair = chooseSelfplayPolicyPair(policies, makeRng(seed));
    assert.equal(pair.length, 2);
    assert.notEqual(pair[0].id, pair[1].id);
  }
  const only = chooseSelfplayPolicyPair([policies[0]], () => 0.5);
  assert.deepEqual(only.map((policy) => policy.id), [policies[0].id, policies[0].id]);
});

test('模型互搏后台任务：runOnce 落盘并更新可查询状态', () => {
  const writes = [];
  const worker = createSelfPlayWorker({
    intervalMs: 60000,
    initialDelayMs: 60000,
    now: () => 1797570000000,
    append: (record) => writes.push(record),
  });
  try {
    const record = worker.runOnce();
    assert.equal(writes.length, 1);
    assert.equal(writes[0], record);
    const status = worker.status();
    assert.equal(status.enabled, true);
    assert.equal(status.matchesCompleted, 1);
    assert.equal(status.lastMatch.id, record.id);
    assert.deepEqual(
      [...status.policyIds].sort(),
      [...UNIFIED_AI_POLICY_ORDER].sort(),
    );
    assert.equal(status.lastError, null);
  } finally {
    worker.stop();
  }
});

test('模型互搏素材：每局追加为独立 gzip 成员，读取后仍是完整 JSON 行', () => {
  const record = { schema: SELFPLAY_SCHEMA, id: 'gzip-test', result: { rounds: 3 } };
  appendSelfplayTraining(record);
  const lines = zlib.gunzipSync(fs.readFileSync(SELFPLAY_TRAINING_FILE))
    .toString('utf8')
    .trim()
    .split(/\r?\n/);
  assert.equal(lines.length, 1);
  assert.deepEqual(JSON.parse(lines[0]), record);
});

test('规则模型互搏：不依赖权重文件，固定阵容并在首回合记录完整开局采购', () => {
  const loaded = loadSelfplayPolicies({
    weightsDir: path.join(os.tmpdir(), 'herobattle-no-such-weights'),
  });
  assert.deepEqual(loaded.errors, []);
  assert.deepEqual(loaded.policies.map((policy) => policy.id), [RULE_AI_ID]);

  const rule = loadAiPolicy(RULE_AI_ID);
  const record = runSelfplayMatch({
    policies: [rule, rule],
    seed: 20261218,
    now: 1797570000000,
    id: 'rule-selfplay-test',
  });
  assert.equal(record.policies[0].format, 'herobattle-rule-v1');
  assert.equal(record.players[0].hero, '狂战士');
  assert.equal(record.players[1].hero, '狂战士');
  assert.equal(record.players[0].skill, '沐浴神光');
  assert.equal(record.players[1].skill, '沐浴神光');
  for (const decision of record.rounds[0].decisions) {
    assert.equal(decision.policyId, RULE_AI_ID);
    assert.equal(decision.chosen.action, 'skill');
    assert.equal(decision.chosen.buyIndices.length, 2);
    assert.deepEqual(decision.chosen.items, ['巨斧', '铁甲']);
    assert.equal(decision.fallback, false);
    assert.ok(Math.abs(decision.actionProbabilities.reduce((a, b) => a + b, 0) - 1) < 1e-9);
  }
});
