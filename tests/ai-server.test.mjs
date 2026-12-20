// tests/ai-server.test.mjs - 人机房间完整流程（选将、自动结算、重赛、离开）
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

process.env.HEROBATTLE_DATA_DIR = fs.mkdtempSync(path.join(os.tmpdir(), 'herobattle-ai-test-'));
const { createHeroServer } = await import('../server.mjs');
const { ACTIONS, EQUIPMENT_POOL } = await import('../game.mjs');
const { FEATURE_SIZE } = await import('../sim/hb-env.mjs');
const { HUMAN_TRAINING_FILE, appendMatch } = await import('../store.mjs');
const { UNIFIED_AI_POLICY_ORDER } = await import('../ai.mjs');

async function startTestServer(t, options = {}) {
  const server = createHeroServer(options);
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  t.after(async () => {
    server.closeAllConnections?.();
    await new Promise((resolve) => server.close(resolve));
  });
  return { base };
}

test('模型互搏状态接口：返回后台任务进度且不暴露房间或玩家数据', async (t) => {
  const fake = {
    status: () => ({
      enabled: true,
      active: true,
      intervalMs: 30000,
      matchesCompleted: 7,
      lastMatch: { id: 'sp-test', policies: ['hard', 'research'] },
    }),
  };
  const { base } = await startTestServer(t, { selfplay: fake });
  const response = await fetch(base + '/api/selfplay');
  const payload = await response.json();
  assert.equal(response.status, 200);
  assert.equal(payload.ok, true);
  assert.equal(payload.selfplay.active, true);
  assert.equal(payload.selfplay.matchesCompleted, 7);
  assert.deepEqual(payload.selfplay.lastMatch.policies, ['hard', 'research']);
});

function makeClient(base) {
  async function post(route, body) {
    const res = await fetch(base + route, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    });
    return res.json();
  }
  async function state(room, token) {
    const res = await fetch(`${base}/api/state?room=${encodeURIComponent(room)}&token=${encodeURIComponent(token)}`);
    return { status: res.status, body: await res.json() };
  }
  return { post, state };
}

test('人机房间：建局即进入选将，确认后开战，AI 自动出招直到结算', async (t) => {
  const { base } = await startTestServer(t);
  const { post, state } = makeClient(base);

  const c = await post('/api/create', { name: '玩家', mode: 'ai' });
  assert.equal(c.ok, true);
  assert.equal(c.mode, 'ai');
  assert.equal(c.difficulty, undefined, '统一入口不应把内部模型编号回传给客户端');

  let st = (await state(c.room, c.token)).body.state;
  assert.equal(st.phase, 'selecting');
  assert.equal(st.mode, 'ai');
  assert.equal(st.difficulty, 'unified');
  assert.equal(st.difficultyLabel, null);
  assert.equal(st.you.seat, 0);
  assert.equal(st.opponent.isAI, true);
  assert.equal(st.opponent.name, 'AI·未知对手');
  assert.equal(st.opponent.difficulty, null);
  assert.equal(st.opponent.connected, true);

  assert.equal((await post('/api/join', { name: '路人', room: c.room })).ok, false, '人机房间不能被第三人加入');

  assert.equal((await post('/api/select', {
    room: c.room, token: c.token, heroIndex: 2, skillIndex: 0,
  })).ok, true);
  st = (await state(c.room, c.token)).body.state;
  assert.equal(st.phase, 'playing');
  assert.equal(st.you.hero.name, '法师');
  assert.ok(st.opponent.hero, '玩家确认后 AI 自动选将并开战');
  assert.equal(st.round, 1);

  let guard = 0;
  while (guard++ < 30) {
    st = (await state(c.room, c.token)).body.state;
    if (st.phase !== 'playing') break;
    const action = st.you.hero.cool_down <= 0 ? 'skill' : 'attack';
    const r = await post('/api/action', { room: c.room, token: c.token, action });
    assert.equal(r.ok, true, `提交行动失败：${JSON.stringify(r)}`);
    const after = (await state(c.room, c.token)).body.state;
    if (after.phase === 'playing') {
      assert.equal(after.round, st.round + 1, 'AI 立即行动，一回合应直接结算');
    } else {
      assert.equal(after.phase, 'finished', '终局回合后进入结算');
    }
    const block = [...after.log].reverse().find((item) => item.round === st.round);
    assert.ok(block, '应找到本回合日志');
    assert.equal(block.round, st.round);
    assert.ok(ACTIONS.includes(block.actions[1]), 'AI 行动合法');
    assert.ok(Array.isArray(block.events) && block.events.length > 0);
  }

  st = (await state(c.room, c.token)).body.state;
  assert.equal(st.phase, 'finished');
  assert.ok(st.result);
  assert.ok(['win', 'lose', 'draw', 'mutual'].includes(st.result.outcome));
  assert.ok(st.you.hero);
  assert.ok(st.opponent.hero);

  // 人机重赛无需等待 AI 同意
  assert.equal((await post('/api/rematch', { room: c.room, token: c.token })).ok, true);
  st = (await state(c.room, c.token)).body.state;
  assert.equal(st.phase, 'selecting');
  assert.equal(st.you.hero, null);
  assert.equal(st.opponent.hero, null);

  // 离开人机房间后立即销毁
  assert.equal((await post('/api/leave', { room: c.room, token: c.token })).ok, true);
  assert.equal((await state(c.room, c.token)).status, 404);
});

test('人机房间：统一入口忽略客户端指定的旧难度，只暴露统一对手身份', async (t) => {
  const { base } = await startTestServer(t);
  const { post, state } = makeClient(base);

  for (const difficulty of ['easy', 'normal', 'hard', 'research', 'nightmare']) {
    const c = await post('/api/create', { name: '玩家', mode: 'ai', difficulty });
    assert.equal(c.ok, true);
    assert.equal(c.difficulty, undefined);
    const st = (await state(c.room, c.token)).body.state;
    assert.equal(st.difficulty, 'unified');
    assert.equal(st.difficultyLabel, null);
    assert.equal(st.opponent.name, 'AI·未知对手');
    assert.equal(st.opponent.difficulty, null);
  }
});

test('规则模型人机局：强制狂战士与治疗技能，首回合买巨斧铁甲并写入真实型号', async (t) => {
  const { base } = await startTestServer(t);
  const { post, state } = makeClient(base);
  const originalRandom = Math.random;
  let created;
  try {
    // 七个模型中第 7 个是规则模型；抽签使用 0.93，其余随机不受影响。
    Math.random = () => 0.93;
    created = await post('/api/create', { name: '规则陪练', mode: 'ai' });
  } finally {
    Math.random = originalRandom;
  }
  assert.equal(created.ok, true);
  assert.equal((await post('/api/select', {
    room: created.room, token: created.token, heroIndex: 0, skillIndex: 0,
  })).ok, true);

  let st = (await state(created.room, created.token)).body.state;
  assert.equal(st.opponent.hero.name, '狂战士');
  assert.equal(st.opponent.hero.skill.name, '沐浴神光');
  assert.equal((await post('/api/action', {
    room: created.room, token: created.token, action: 'skill',
  })).ok, true);
  st = (await state(created.room, created.token)).body.state;
  const firstRound = [...st.log].reverse().find((item) => item.round === 1);
  assert.ok(firstRound.lines.some((line) => line.includes('购买了「巨斧」')));
  assert.ok(firstRound.lines.some((line) => line.includes('购买了「铁甲」')));
  assert.equal(firstRound.actions[1], 'skill');
  assert.equal(st.opponent.hero.attack_power, 148, '狂战士 90 + 巨斧 58');

  let guard = 0;
  while (guard++ < 30) {
    st = (await state(created.room, created.token)).body.state;
    if (st.phase !== 'playing') break;
    await post('/api/action', {
      room: created.room, token: created.token, action: 'attack',
    });
  }
  st = (await state(created.room, created.token)).body.state;
  assert.equal(st.phase, 'finished');
  const lines = fs.readFileSync(HUMAN_TRAINING_FILE, 'utf8').trim().split(/\r?\n/).filter(Boolean);
  const record = lines.map((line) => JSON.parse(line)).find((item) => item.id === st.result.recordId);
  assert.ok(record);
  assert.equal(record.policy.id, 'berserker-rule');
  assert.equal(record.policy.label, '狂战士规则');
  assert.deepEqual(record.rounds[0].ai.items, ['巨斧', '铁甲']);
  const firstDecision = record.decisions.find((item) => item.kind === 'ai' && item.round === 1);
  assert.deepEqual(firstDecision.chosen.items, ['巨斧', '铁甲']);
  assert.equal(record.players[1].hero, '狂战士');
  assert.equal(record.players[1].skill, '沐浴神光');

  const history = await (await fetch(`${base}/api/history/${record.id}`)).json();
  assert.equal(history.match.aiModel.id, 'berserker-rule');
  assert.equal(history.match.aiModel.label, '狂战士规则');

  try {
    Math.random = () => 0.93;
    assert.equal((await post('/api/rematch', {
      room: created.room, token: created.token,
    })).ok, true);
  } finally {
    Math.random = originalRandom;
  }
  assert.equal((await post('/api/select', {
    room: created.room, token: created.token, heroIndex: 0, skillIndex: 0,
  })).ok, true);
  await post('/api/action', {
    room: created.room, token: created.token, action: 'attack',
  });
  st = (await state(created.room, created.token)).body.state;
  const rematchFirst = [...st.log].reverse().find((item) => item.round === 1);
  assert.ok(rematchFirst.lines.some((line) => line.includes('购买了「巨斧」')));
  assert.ok(rematchFirst.lines.some((line) => line.includes('购买了「铁甲」')));
});

test('统一人机：完整对局会记录双方观测、合法掩码、购买、行动与结果', async (t) => {
  const { base } = await startTestServer(t);
  const { post, state } = makeClient(base);

  const c = await post('/api/create', { name: '陪练玩家', mode: 'ai' });
  assert.equal(c.ok, true);
  let st = (await state(c.room, c.token)).body.state;
  assert.equal(st.difficulty, 'unified');
  assert.equal(st.opponent.name, 'AI·未知对手');

  assert.equal((await post('/api/select', {
    room: c.room, token: c.token, heroIndex: 5, skillIndex: 0,
  })).ok, true);
  st = (await state(c.room, c.token)).body.state;
  assert.equal(st.phase, 'playing');

  const buy = await post('/api/buy', { room: c.room, token: c.token, index: 1 });
  assert.equal(buy.ok, true, '首回合应能买一件布甲');

  let guard = 0;
  while (guard++ < 30) {
    st = (await state(c.room, c.token)).body.state;
    if (st.phase !== 'playing') break;
    const action = st.you.hero.cool_down <= 0 ? 'skill' : 'attack';
    const r = await post('/api/action', { room: c.room, token: c.token, action });
    assert.equal(r.ok, true);
  }
  st = (await state(c.room, c.token)).body.state;
  assert.equal(st.phase, 'finished');
  assert.ok(st.result?.recordId);

  const lines = fs.readFileSync(HUMAN_TRAINING_FILE, 'utf8').trim().split(/\r?\n/).filter(Boolean);
  const records = lines.map((line) => JSON.parse(line));
  assert.ok(records.every((record) => record.schema === 'herobattle-human-v1'));
  const record = records.find((item) => item.id === st.result.recordId);
  assert.ok(record, '训练记录应与本局战绩使用同一个 battle id');
  assert.equal(record.mode, 'ai');
  assert.equal(record.difficulty, record.policy.id);
  assert.ok(UNIFIED_AI_POLICY_ORDER.includes(record.policy.id));
  assert.ok(Number.isFinite(record.policy.temperature));
  assert.ok(record.policy.update === null || Number.isFinite(record.policy.update));
  assert.deepEqual(record.rules.actions, ACTIONS);
  assert.deepEqual(record.rules.items, EQUIPMENT_POOL);
  assert.equal(record.rules.skills.find((skill) => skill.name === '沐浴神光').heal, 220);
  assert.equal(record.rules.traits.graze.basePenetrationPct, 20);
  assert.equal(record.rules.traits.graze.penetrationStepPct, 3);
  assert.equal(record.rules.traits.graze.attackStep, 3);
  assert.equal(record.rules.traits.graze.maxStacks, 6);
  assert.equal(record.rules.traits.graze.triggersOnAnyBlock, true);
  assert.equal(record.rules.traits.guard.baseReduction, 0.25);
  assert.equal(record.rules.traits.guard.stepReduction, 0.25);
  assert.equal(record.rules.traits.guard.maxStacks, 4);
  assert.equal(record.rules.traits.frenzy.chanceStep, 0.02);
  assert.equal(record.rules.traits.frenzy.multStep, 0.04);
  assert.equal(record.rules.featureNames.length, FEATURE_SIZE);
  assert.equal(record.players[0].role, 'human');
  assert.equal(record.players[1].role, 'ai');
  assert.equal(record.players[0].outcome, st.result.outcome);
  assert.ok(['win', 'lose', 'draw', 'mutual'].includes(record.result.type));
  assert.equal(record.result.rounds, st.round);
  assert.doesNotMatch(JSON.stringify(record), /"token"/);
  assert.doesNotMatch(JSON.stringify(record), new RegExp(c.token));

  assert.ok(record.rounds.length >= 2);
  const firstRound = record.rounds[0];
  assert.equal(firstRound.round, 1);
  assert.equal(firstRound.start.length, 2);
  assert.equal(firstRound.end.length, 2);
  assert.equal(firstRound.start[0].equipment[1], 0);
  assert.equal(firstRound.end[0].equipment[1], 1);
  assert.deepEqual(firstRound.human.buys[0], {
    round: 1, buyChoice: 2, buyIndex: 1, item: '布甲',
  });
  assert.equal(firstRound.human.action.action, 'skill');
  assert.ok(firstRound.ai);
  assert.ok(ACTIONS.includes(firstRound.ai.action));
  assert.ok(Array.isArray(firstRound.events));

  const humanBuy = record.decisions.find((decision) => decision.kind === 'human-buy');
  assert.ok(humanBuy);
  assert.equal(humanBuy.seat, 0);
  assert.equal(humanBuy.features.length, FEATURE_SIZE);
  assert.ok(humanBuy.features.every(Number.isFinite));
  assert.deepEqual(humanBuy.actionMask, [1, 1, 1, 1, 1]);
  assert.equal(humanBuy.buyMask.length, EQUIPMENT_POOL.length + 1);
  assert.deepEqual(humanBuy.chosen, { buyChoice: 2, buyIndex: 1, item: '布甲' });

  const humanActions = record.decisions.filter((decision) => decision.kind === 'human-action');
  assert.equal(humanActions.length, record.rounds.length);
  assert.ok(humanActions.every((decision) => decision.features.length === FEATURE_SIZE));
  assert.ok(humanActions.every((decision) => typeof decision.chosen.noPurchaseThisRound === 'boolean'));
  assert.equal(humanActions[0].chosen.action, 'skill');
  assert.deepEqual(humanActions[0].chosen.purchasesThisRound, [1]);
  assert.equal(humanActions[0].chosen.noPurchaseThisRound, false);

  const aiDecisions = record.decisions.filter((decision) => decision.kind === 'ai');
  assert.equal(aiDecisions.length, record.rounds.length);
  const aiDecision = aiDecisions[0];
  assert.equal(aiDecision.seat, 1);
  assert.equal(aiDecision.features.length, FEATURE_SIZE);
  assert.equal(aiDecision.actionMask.length, ACTIONS.length);
  assert.equal(aiDecision.buyMask.length, EQUIPMENT_POOL.length + 1);
  assert.equal(aiDecision.policyId, record.policy.id);
  assert.equal(aiDecision.fallback, false);
  assert.ok(Math.abs(aiDecision.actionProbabilities.reduce((a, b) => a + b, 0) - 1) < 1e-9);
  assert.ok(Math.abs(aiDecision.buyProbabilities.reduce((a, b) => a + b, 0) - 1) < 1e-9);
  assert.ok(ACTIONS.includes(aiDecision.chosen.action));
  assert.ok(Number.isInteger(aiDecision.chosen.buyChoice));
});

test('统一人机对局进行中隐藏模型，结束后历史记录保存真实模型型号', async (t) => {
  const { base } = await startTestServer(t);
  const { post, state } = makeClient(base);
  const countLines = () => {
    if (!fs.existsSync(HUMAN_TRAINING_FILE)) return 0;
    return fs.readFileSync(HUMAN_TRAINING_FILE, 'utf8').trim().split(/\r?\n/).filter(Boolean).length;
  };
  const before = countLines();

  const c = await post('/api/create', { name: '玩家', mode: 'ai' });
  assert.equal((await post('/api/select', {
    room: c.room, token: c.token, heroIndex: 5, skillIndex: 0,
  })).ok, true);
  let st;
  let guard = 0;
  do {
    st = (await state(c.room, c.token)).body.state;
    if (st.phase !== 'playing') break;
    await post('/api/action', { room: c.room, token: c.token, action: 'attack' });
  } while (guard++ < 30);
  st = (await state(c.room, c.token)).body.state;
  assert.equal(st.phase, 'finished');
  assert.equal(countLines(), before + 1);

  const records = fs.readFileSync(HUMAN_TRAINING_FILE, 'utf8')
    .trim().split(/\r?\n/).filter(Boolean).map((line) => JSON.parse(line));
  const record = records.find((item) => item.id === st.result.recordId);
  assert.ok(record);
  assert.ok(UNIFIED_AI_POLICY_ORDER.includes(record.policy.id));
  assert.equal(record.difficulty, record.policy.id, '内部素材记录保留真实模型编号');
  // outcome: "counter" 是格挡反击的事件类型，不代表内部模型编号泄露
  const stateForLeakCheck = JSON.stringify(st).replaceAll('"outcome":"counter"', '');
  assert.doesNotMatch(stateForLeakCheck, new RegExp(record.policy.id));

  const history = await (await fetch(`${base}/api/history/${record.id}`)).json();
  assert.equal(history.match.difficulty, 'unified');
  assert.equal(history.match.policy, undefined);
  assert.equal(history.match.aiModel.id, record.policy.id);
  assert.equal(history.match.aiModel.label, record.policy.label);
  assert.equal(history.match.aiModel.update, record.policy.update);
  assert.equal(history.match.players[1].name, record.policy.id, '复盘里 AI 对手显示模型型号');
  assert.ok(!JSON.stringify(history.match.log).includes('AI·未知对手'), '复盘日志不出现未知对手');
  assert.ok(!String(history.match.result.reason).includes('AI·未知对手'), '胜负原因不出现未知对手');
  const list = await (await fetch(`${base}/api/history`)).json();
  const summary = list.list.find((item) => item.id === record.id);
  assert.equal(summary.aiModel.id, record.policy.id);
  assert.equal(summary.players[1].name, record.policy.id, '历史列表里 AI 对手显示模型型号');
});

test('旧版统一人机历史可从真人素材回填模型型号', async (t) => {
  const { base } = await startTestServer(t);
  const id = `legacy-ai-model-${Date.now()}`;
  const oldRecord = {
    id,
    ts: Date.now(),
    time: '2026-12-18 00:00:00',
    room: '0000',
    rounds: 1,
    result: { type: 'win', winnerId: 0, winnerName: '玩家', reason: '测试胜利' },
    players: [
      { id: 0, name: '玩家', hero: { name: '战士', skill: { name: '火球术' }, attack_power: 70, gold: 0 }, finalHp: 10, result: 'win' },
      { id: 1, name: 'AI·未知对手', hero: { name: '战士', skill: { name: '冰爆' }, attack_power: 132, gold: 0 }, finalHp: 0, result: 'lose' },
    ],
    mode: 'ai',
    difficulty: 'unified',
    log: [
      { round: 1, lines: ['🗡️ 战斗回合'], events: [] },
      {
        round: 2,
        lines: [
          '🛒 AI·未知对手 购买了「铁甲」',
          '🗡️ 战士 攻击 战士，攻击威力 250 点（⚡ 暴击）',
        ],
        events: [{
          type: 'attack',
          actor: 0,
          target: 1,
          damage: 250,
          crit: true,
          outcome: 'graze',
          block: 225,
          blocked: 225,
          overflow: 25,
          penetrated: 34,
          penetrationPct: 15,
          effective: 59,
        }],
      },
    ],
  };
  appendMatch(oldRecord);
  fs.appendFileSync(
    HUMAN_TRAINING_FILE,
    `${JSON.stringify({
      schema: 'herobattle-human-v1',
      id,
      difficulty: 'counter',
      policy: { id: 'counter', label: 'counter', update: 1120, temperature: 1 },
      decisions: [
        { kind: 'human-buy', round: 1, seat: 0, chosen: { item: '巨斧' } },
        { kind: 'human-buy', round: 1, seat: 0, chosen: { item: '匕首' } },
      ],
    })}\n`,
    'utf8',
  );

  const list = await (await fetch(`${base}/api/history`)).json();
  const summary = list.list.find((item) => item.id === id);
  assert.deepEqual(summary.aiModel, {
    id: 'counter',
    label: 'counter',
    update: 1120,
    temperature: 1,
  });
  assert.equal(summary.players[1].name, 'counter', '历史列表 AI 名称替换为回填的模型型号');
  const detail = await (await fetch(`${base}/api/history/${id}`)).json();
  assert.equal(detail.match.aiModel.id, 'counter');
  assert.equal(detail.match.players[1].name, 'counter');
  assert.deepEqual(detail.match.log[0].lines.slice(0, 2), [
    '🛒 玩家（战士） 购买了「巨斧」',
    '🛒 玩家（战士） 购买了「匕首」',
  ], '旧复盘可从真人素材回填己方购买');
  const legacyRound = detail.match.log[1].lines.join('\n');
  assert.equal(detail.match.log[1].lines[0], '🛒 counter（战士） 购买了「铁甲」');
  assert.match(legacyRound, /玩家（战士） 攻击 counter（战士）/);
  assert.match(legacyRound, /counter（战士） 格挡了 225 点/);
  assert.match(legacyRound, /叠至 1\/10 层，后续穿透率 15% → 16%/);
  assert.ok(!legacyRound.includes('AI·未知对手'), '旧复盘日志也替换为模型型号');
});

test('复盘展示：旧版同名英雄胜负原因按座位称呼重写，AI 对手显示模型型号', async (t) => {
  const { base } = await startTestServer(t);
  const stamp = Date.now();
  const id = `legacy-reason-${stamp}`;
  appendMatch({
    id,
    ts: stamp,
    time: '2026-12-20 22:39:40',
    room: '8365',
    rounds: 30,
    result: {
      type: 'win',
      winnerId: 1,
      winnerName: 'AI·未知对手',
      reason: '30 回合结束，狂战士 以血量比例优势获胜',
    },
    players: [
      { id: 0, name: 'jevon', hero: { name: '狂战士', skill: { name: '沐浴神光' }, attack_power: 148, gold: 0 }, finalHp: 1738, result: 'lose' },
      { id: 1, name: 'AI·未知对手', hero: { name: '狂战士', skill: { name: '旋风斩' }, attack_power: 90, gold: 0 }, finalHp: 2358, result: 'win' },
    ],
    mode: 'ai',
    difficulty: 'unified',
    aiModel: { id: 'specialist-berserker-v8-u1840', label: '狂战士专精', update: 1840, temperature: 1 },
    log: [
      { round: 0, lines: ['⚔️ 战斗开始：jevon（狂战士 · 沐浴神光） 对阵 AI·未知对手（狂战士 · 旋风斩）'], events: [] },
      { round: 30, lines: ['🗡️ AI·未知对手（狂战士） 攻击 jevon（狂战士）'], events: [] },
    ],
  });
  const pvpId = `legacy-pvp-reason-${stamp}`;
  appendMatch({
    id: pvpId,
    ts: stamp + 1,
    time: '2026-12-20 22:40:00',
    room: '8366',
    rounds: 8,
    result: { type: 'win', winnerId: 0, winnerName: '甲', reason: '狂战士 击败了 狂战士' },
    players: [
      { id: 0, name: '甲', hero: { name: '狂战士', skill: { name: '沐浴神光' } }, finalHp: 300, result: 'win' },
      { id: 1, name: '乙', hero: { name: '狂战士', skill: { name: '旋风斩' } }, finalHp: 0, result: 'lose' },
    ],
    mode: 'pvp',
    log: [],
  });

  const list = await (await fetch(`${base}/api/history`)).json();
  const summary = list.list.find((item) => item.id === id);
  const expectedAiReason = '30 回合结束，specialist-berserker-v8-u1840（狂战士） 以血量比例优势获胜';
  assert.equal(summary.reason, expectedAiReason);
  assert.equal(summary.players[1].name, 'specialist-berserker-v8-u1840');
  const pvpSummary = list.list.find((item) => item.id === pvpId);
  assert.equal(pvpSummary.reason, '甲（狂战士） 击败了 乙（狂战士）');

  const detail = await (await fetch(`${base}/api/history/${id}`)).json();
  assert.equal(detail.match.result.reason, expectedAiReason);
  assert.equal(detail.match.players[1].name, 'specialist-berserker-v8-u1840');
  const blob = JSON.stringify(detail.match);
  assert.ok(!blob.includes('AI·未知对手'), '旧记录复盘也不出现未知对手');
  assert.match(detail.match.log[0].lines[0], /specialist-berserker-v8-u1840（狂战士 · 旋风斩）/);
});

test('人机决斗模式：公开 AI 英雄与技能但隐藏当前状态，AI 仍读取完整信息，结算后保留决斗标记', async (t) => {
  const { base } = await startTestServer(t);
  const { post, state } = makeClient(base);

  const c = await post('/api/create', { name: '决斗玩家', mode: 'ai', duel: true });
  assert.equal(c.ok, true);
  assert.equal(c.mode, 'ai');
  assert.equal(c.duel, true);
  let st = (await state(c.room, c.token)).body.state;
  assert.equal(st.phase, 'selecting');
  assert.equal(st.mode, 'ai');
  assert.equal(st.duel, true);
  assert.equal(st.opponent.isAI, true);
  assert.equal(st.opponent.hero, null);
  assert.equal(st.opponent.heroIdentity, null, '选将阶段不提前暴露对手');

  assert.equal((await post('/api/select', {
    room: c.room, token: c.token, heroIndex: 2, skillIndex: 0,
  })).ok, true);
  st = (await state(c.room, c.token)).body.state;
  assert.equal(st.phase, 'playing');
  assert.equal(st.duel, true);
  assert.equal(st.you.hero.name, '法师');
  assert.equal(st.opponent.hero, null, '进行中不暴露 AI 对手当前生命/攻击/金币');
  const identity = st.opponent.heroIdentity;
  assert.ok(identity && identity.name && identity.skill, '进行中公开 AI 所选英雄与技能');
  assert.ok(st.meta.heroes.some((hero) => hero.name === identity.name));
  assert.ok(st.meta.skills.some((skill) => skill.name === identity.skill));
  assert.deepEqual(Object.keys(identity).sort(), ['name', 'skill'], '只公开身份，不带当前数值');
  assert.match(st.log[0].lines[0], new RegExp(`决斗玩家（法师 · 火球术） 对阵 AI·未知对手（${identity.name} · ${identity.skill}）`));
  assert.equal('health' in st.opponent.heroIdentity, false);

  // 玩家购买照常可见；AI 购买不会出现在决斗战报里
  assert.equal((await post('/api/buy', { room: c.room, token: c.token, index: 0 })).ok, true);
  st = (await state(c.room, c.token)).body.state;
  assert.deepEqual(st.logNotes, ['🛒 决斗玩家（法师） 购买了「匕首」']);
  assert.equal(st.opponent.hero, null);
  assert.deepEqual(st.opponent.heroIdentity, identity);

  assert.equal((await post('/api/action', { room: c.room, token: c.token, action: 'block' })).ok, true);
  st = (await state(c.room, c.token)).body.state;
  assert.equal(st.opponent.hero, null, '首回合结算后仍隐藏 AI 对手当前状态');
  assert.deepEqual(st.opponent.heroIdentity, identity);
  const roundOne = st.log.find((block) => block.round === 1);
  assert.ok(roundOne, '应包含第 1 回合战报');
  assert.equal(roundOne.actions[0], 'block');
  assert.ok(ACTIONS.includes(roundOne.actions[1]), 'AI 行动照常公开');
  assert.ok(Array.isArray(roundOne.events) && roundOne.events.length > 0);
  assert.ok(roundOne.lines.some((line) => line.includes('本回合行动')));
  assert.ok(roundOne.lines.some((line) => line.includes('购买了「匕首」')), '玩家自己的购买记录保留');
  assert.ok(!roundOne.lines.some((line) => line.includes('AI·未知对手') && line.includes('购买了')), 'AI 购买不公开');
  for (const ev of roundOne.events) {
    if (ev.type === 'skill') {
      assert.ok(st.meta.skills.some((skill) => skill.name === ev.skill), '技能事件公开真实技能名');
    }
  }

  let guard = 0;
  while (guard++ < 40) {
    st = (await state(c.room, c.token)).body.state;
    if (st.phase !== 'playing') break;
    const r = await post('/api/action', { room: c.room, token: c.token, action: 'attack' });
    assert.equal(r.ok, true);
    const mid = (await state(c.room, c.token)).body.state;
    if (mid.phase === 'playing') {
      assert.equal(mid.opponent.hero, null, '终局前持续隐藏对手当前状态');
      assert.deepEqual(mid.opponent.heroIdentity, identity, '终局前英雄与技能持续可见');
      for (const block of mid.log) {
        for (const ev of block.events || []) {
          if (ev.type === 'skill') {
            assert.ok(mid.meta.skills.some((skill) => skill.name === ev.skill), '战报中的技能名保持真实');
          }
        }
      }
    }
  }
  st = (await state(c.room, c.token)).body.state;
  assert.equal(st.phase, 'finished');
  assert.ok(st.opponent.hero, '结算后揭示 AI 对手完整状态');
  const revealedHero = st.opponent.hero.name;
  const revealedSkill = st.opponent.hero.skill.name;
  assert.equal(revealedHero, identity.name, '结算前后英雄一致');
  assert.equal(revealedSkill, identity.skill, '结算前后技能一致');
  assert.match(st.log[0].lines[0], /决斗玩家（法师/);
  assert.ok(st.log[0].lines[0].includes(revealedHero), '结算后保留完整开局战报');
  assert.ok(st.result.recordId);

  // 训练素材仍记录双方完整状态：AI 侧观测与行动输入没有被决斗隐藏裁剪
  const records = fs.readFileSync(HUMAN_TRAINING_FILE, 'utf8')
    .trim().split(/\r?\n/).filter(Boolean).map((line) => JSON.parse(line));
  const record = records.find((item) => item.id === st.result.recordId);
  assert.ok(record, '人机决斗仍写入真人训练素材');
  assert.equal(record.mode, 'ai');
  assert.equal(record.players[0].hero, '法师');
  assert.equal(record.players[1].hero, revealedHero);
  assert.equal(record.rounds[0].start.length, 2);
  assert.equal(record.rounds[0].start[0].hero, '法师');
  assert.equal(record.rounds[0].start[1].hero, revealedHero);
  const aiDecision = record.decisions.find((item) => item.kind === 'ai');
  assert.ok(aiDecision);
  assert.equal(aiDecision.features.length, FEATURE_SIZE);
  assert.ok(aiDecision.features.every(Number.isFinite));

  // 历史与复盘带决斗标记，结算后保留真实阵容与模型型号
  const history = await (await fetch(`${base}/api/history/${record.id}`)).json();
  assert.equal(history.match.mode, 'ai');
  assert.equal(history.match.duel, true);
  assert.equal(history.match.players[1].hero.name, revealedHero);
  assert.equal(history.match.aiModel.id, record.policy.id);
  const list = await (await fetch(`${base}/api/history`)).json();
  const summary = list.list.find((item) => item.id === record.id);
  assert.equal(summary.mode, 'ai');
  assert.equal(summary.duel, true);

  // 人机决斗重赛仍保持决斗标记
  assert.equal((await post('/api/rematch', { room: c.room, token: c.token })).ok, true);
  st = (await state(c.room, c.token)).body.state;
  assert.equal(st.phase, 'selecting');
  assert.equal(st.mode, 'ai');
  assert.equal(st.duel, true);
  assert.equal(st.opponent.hero, null);
  assert.equal(st.opponent.heroIdentity, null);
  assert.equal((await post('/api/select', {
    room: c.room, token: c.token, heroIndex: 0, skillIndex: 1,
  })).ok, true);
  st = (await state(c.room, c.token)).body.state;
  assert.equal(st.phase, 'playing');
  assert.equal(st.duel, true);
  assert.equal(st.opponent.hero, null, '重赛后的人机决斗继续隐藏对手当前状态');
  assert.ok(st.opponent.heroIdentity && st.opponent.heroIdentity.name && st.opponent.heroIdentity.skill);
});

test('大厅页面只保留统一人机入口，不再显示难度或研究模型身份', async (t) => {
  const { base } = await startTestServer(t);
  const html = await (await fetch(base + '/')).text();
  const app = await (await fetch(base + '/app.js')).text();
  assert.match(html, /id="btn-ai-game"/);
  assert.match(html, /id="btn-ai-duel"/, '大厅应提供人机决斗入口');
  assert.match(app, /createAiGame\(true\)/);
  assert.match(html, /<div class="ai-entry-title">人机对战<\/div>/);
  assert.match(html, /随机对手 · 每局积累真实对战素材/);
  assert.doesNotMatch(html, /data-ai-difficulty/);
  assert.doesNotMatch(html, /实验 980/);
  assert.match(html, /新手提示 · 行动克制与装备购买/);
  assert.match(html, /攒到 1100 金币可购买神装/);
  assert.match(html, /沐浴神光」回复 220 生命/);
  assert.match(html, /巨斧 560（\+58 攻）/);
  assert.match(html, /被攻击方只承受超出部分/);
  assert.match(html, /势均力敌/);
  assert.match(html, /每次触发 \+3 个百分点且攻击力 \+3（最多 6 层，最高 38%）/);
  assert.match(html, /穿隙在对手选择格挡时触发（包括完全格挡与势均力敌）/);
  assert.match(html, /未格挡不触发也不叠层/);
  assert.match(html, /每层所受暴击倍率 −0\.25，最多 4 层/);
  assert.match(html, /每层暴击率 \+2%、暴击倍率 \+0\.04/);
  assert.match(html, /30% 基础暴击率/);
  assert.match(html, /技能获得 20% 暴击几率、每层再 \+4%/);
  assert.match(app, /if \(name !== 'battle'\) hideResult\(\);/);
  assert.match(app, /hideResult\(\);\s*showScreen\('replay'\);/);
  assert.match(app, /AI 模型/);
  assert.match(app, /class="rh-model"><span>AI 模型<\/span><b>\$\{esc\(model\)\}<\/b>/);
  assert.match(app, /Array\.isArray\(st\.logNotes\)/);
});
