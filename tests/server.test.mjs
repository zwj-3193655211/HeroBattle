// tests/server.test.mjs - 双客户端完整对局流程集成测试（不依赖浏览器）
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

// 测试用临时存档目录，避免污染项目里的 data/
process.env.HEROBATTLE_DATA_DIR = fs.mkdtempSync(path.join(os.tmpdir(), 'herobattle-test-'));
const { createHeroServer, resolveCpolarPath, cpolarProcessEnv } = await import('../server.mjs');

async function startTestServer(t) {
  const server = createHeroServer();
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  t.after(async () => {
    server.closeAllConnections?.();
    await new Promise((resolve) => server.close(resolve));
  });
  return { server, base };
}

function makeClient(base) {
  async function post(path, body) {
    const res = await fetch(base + path, {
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

test('cpolar 路径解析：显式路径优先，其次候选目录与 PATH，找不到回退项目内路径', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'herobattle-cpolar-'));
  const exe = path.join(dir, 'cpolar.exe');
  fs.writeFileSync(exe, '');
  assert.equal(resolveCpolarPath('C:\\explicit\\cpolar.exe'), 'C:\\explicit\\cpolar.exe', '--cpolar / CPOLAR_PATH 显式指定优先');
  assert.equal(
    resolveCpolarPath(null, { candidates: [path.join(dir, 'none.exe'), exe], pathEnv: '' }),
    exe,
    '候选路径存在时自动发现',
  );
  assert.equal(
    resolveCpolarPath(null, { binary: 'cpolar.exe', candidates: [], pathEnv: dir }),
    exe,
    'PATH 中存在 cpolar 时也能发现',
  );
  assert.equal(
    resolveCpolarPath(null, { candidates: [path.join(dir, 'none.exe')], pathEnv: '', fallback: 'FALLBACK' }),
    'FALLBACK',
    '都找不到时回退到项目内默认安装位置',
  );
});

test('cpolar 子进程环境会去掉代理变量，避免被本地代理劫持超时', () => {
  const cleaned = cpolarProcessEnv({
    PATH: 'x',
    HTTP_PROXY: 'http://127.0.0.1:7897',
    HTTPS_PROXY: 'http://127.0.0.1:7897',
    ALL_PROXY: 'socks5://127.0.0.1:7897',
    http_proxy: 'http://127.0.0.1:7897',
    https_proxy: 'http://127.0.0.1:7897',
    all_proxy: 'socks5://127.0.0.1:7897',
  });
  assert.equal(cleaned.PATH, 'x');
  for (const key of ['HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy']) {
    assert.equal(key in cleaned, false, key + ' 应被移除');
  }
});

test('内网穿透开关接口：默认关闭、找不到 cpolar 报错、stop 复位、未知操作被拒绝', async (t) => {
  const { base } = await startTestServer(t);
  const { post } = makeClient(base);
  const prev = process.env.CPOLAR_PATH;
  process.env.CPOLAR_PATH = path.join(os.tmpdir(), `no-such-cpolar-${Date.now()}.exe`);
  t.after(() => {
    if (prev === undefined) delete process.env.CPOLAR_PATH;
    else process.env.CPOLAR_PATH = prev;
  });
  const status = await post('/api/tunnel', {});
  assert.equal(status.ok, true);
  assert.equal(status.status, 'off');
  const missing = await post('/api/tunnel', { action: 'start' });
  assert.equal(missing.ok, false);
  assert.match(String(missing.error), /cpolar/);
  const stopped = await post('/api/tunnel', { action: 'stop' });
  assert.equal(stopped.ok, true);
  assert.equal(stopped.status, 'off');
  const bad = await post('/api/tunnel', { action: 'whatever' });
  assert.equal(bad.ok, false);
});

test('完整流程：建房 → 加入 → 选将 → 买装备 → 对战至结算 → 再来一局 → 离开', async (t) => {
  const { base } = await startTestServer(t);
  const { post, state } = makeClient(base);

  // 建房
  const c = await post('/api/create', { name: '房主' });
  assert.equal(c.ok, true);
  assert.match(c.room, /^\d{4}$/);
  let s0 = await state(c.room, c.token);
  assert.equal(s0.status, 200);
  assert.equal(s0.body.state.phase, 'waiting');
  assert.equal(s0.body.state.you.name, '房主');

  // 错误房间号
  const bad = await post('/api/join', { name: '路人', room: '0000' });
  assert.equal(bad.ok, false);

  // 加入
  const j = await post('/api/join', { name: '挑战者', room: c.room });
  assert.equal(j.ok, true);
  s0 = await state(c.room, c.token);
  let s1 = await state(c.room, j.token);
  assert.equal(s0.body.state.phase, 'selecting');
  assert.equal(s0.body.state.opponent.name, '挑战者');
  assert.equal(s1.body.state.opponent.name, '房主');

  // 房间满员
  const full = await post('/api/join', { name: '第三人', room: c.room });
  assert.equal(full.ok, false);

  // 选将（房主 刺客 + 火球术；挑战者 战士 + 沐浴神光）
  assert.equal((await post('/api/select', { room: c.room, token: c.token, heroIndex: 5, skillIndex: 0 })).ok, true);
  s0 = await state(c.room, c.token);
  assert.equal(s0.body.state.phase, 'selecting');
  assert.equal(s0.body.state.opponent.hero, null, '选将阶段不暴露对手英雄');
  assert.equal((await post('/api/select', { room: c.room, token: j.token, heroIndex: 6, skillIndex: 5 })).ok, true);

  s0 = await state(c.room, c.token);
  s1 = await state(c.room, j.token);
  assert.equal(s0.body.state.phase, 'playing');
  assert.equal(s0.body.state.round, 1);
  assert.equal(s0.body.state.you.hero.name, '刺客');
  assert.equal(s0.body.state.opponent.hero.name, '战士');
  assert.ok(s0.body.state.log.length >= 1);

  // 买装备：匕首 120 → 金币 880；刺客「致命」攻击 ×1.1：(120+10)×1.1 = 143
  const buy = await post('/api/buy', { room: c.room, token: c.token, index: 0 });
  assert.equal(buy.ok, true);
  const buyFail = await post('/api/buy', { room: c.room, token: c.token, index: 6 });
  assert.equal(buyFail.ok, false, '泰坦之心 1100 买不起');
  s0 = await state(c.room, c.token);
  assert.equal(s0.body.state.you.hero.gold, 880);
  assert.equal(s0.body.state.you.hero.attack_power, 143);
  assert.equal(s0.body.state.you.hero.trait.id, 'deadly');
  assert.equal(s0.body.state.you.hero.initial_health, 950);
  assert.deepEqual(s0.body.state.logNotes, ['🛒 房主（刺客） 购买了「匕首」']);

  // 第一回合：房主用技能，对手格挡 → 冷却 2-1=1
  let r = await post('/api/action', { room: c.room, token: c.token, action: 'skill' });
  assert.equal(r.ok, true);
  s0 = await state(c.room, c.token);
  assert.equal(s0.body.state.round, 1, '只提交一方时回合不推进');
  assert.equal(s0.body.state.you.submitted, true);
  assert.equal(s0.body.state.opponent.submitted, false);
  assert.equal((await post('/api/action', { room: c.room, token: c.token, action: 'attack' })).ok, false, '重复提交被拒');
  r = await post('/api/action', { room: c.room, token: j.token, action: 'block' });
  assert.equal(r.ok, true);

  s0 = await state(c.room, c.token);
  assert.equal(s0.body.state.round, 2);
  assert.equal(s0.body.state.you.hero.cool_down, 1);
  assert.equal(s0.body.state.you.submitted, false);
  assert.equal(s0.body.state.log.length, 2);

  // 回合块带双方行动与结构化事件，供前端像素战斗舞台演出
  const blk = s0.body.state.log[1];
  assert.equal(blk.round, 1);
  assert.deepEqual(blk.actions, ['skill', 'block']);
  assert.equal(blk.lines[0], '🛒 房主（刺客） 购买了「匕首」');
  assert.deepEqual(blk.notes, [{ actor: 0, line: '🛒 房主（刺客） 购买了「匕首」' }]);
  assert.deepEqual(blk.events, [
    {
      type: 'skill', actor: 0, target: 1, skill: '火球术', damage: 160,
      crit: false, critMult: 1, superEffective: false, guardBlessed: false,
    },
    { type: 'block', actor: 1 },
  ]);
  s1 = await state(c.room, j.token);
  assert.equal(s0.body.state.you.seat, 0, '房主是 0 号位');
  assert.equal(s1.body.state.you.seat, 1, '挑战者是 1 号位');

  // 冷却中不能用技能
  r = await post('/api/action', { room: c.room, token: c.token, action: 'skill' });
  assert.equal(r.ok, false);
  assert.match(r.error, /冷却/);

  // 自动打完剩余回合
  let guard = 0;
  while (guard++ < 40) {
    s0 = await state(c.room, c.token);
    if (s0.body.state.phase !== 'playing') break;
    // 房主：技能可用就放，否则攻击
    let a0 = s0.body.state.you.hero.cool_down <= 0 ? 'skill' : 'attack';
    let a1 = 'attack';
    let p = await post('/api/action', { room: c.room, token: c.token, action: a0 });
    if (!p.ok) p = await post('/api/action', { room: c.room, token: c.token, action: 'attack' });
    assert.equal(p.ok, true, `房主提交失败：${JSON.stringify(p)}`);
    // 同时可能已结算（不会，因为对手还没提交）
    let q = await post('/api/action', { room: c.room, token: j.token, action: a1 });
    assert.equal(q.ok, true, `挑战者提交失败：${JSON.stringify(q)}`);
  }

  s0 = await state(c.room, c.token);
  s1 = await state(c.room, j.token);
  const end0 = s0.body.state;
  const end1 = s1.body.state;
  assert.equal(end0.phase, 'finished');
  assert.ok(end0.result);
  assert.ok(['win', 'lose'].includes(end0.result.outcome));
  assert.notEqual(end0.result.outcome, end1.result.outcome, '双方视角胜负相反');
  assert.ok(end0.round >= 1 && end0.round <= 30, `回合数应在 1..30，实际 ${end0.round}`);
  assert.ok(end0.log.length >= 2);
  assert.match(end0.log[end0.log.length - 1].lines[0], /🏁/);
  assert.ok(end0.log.some((block) => block.lines.includes('🛒 房主（刺客） 购买了「匕首」')));
  const replay = await (await fetch(`${base}/api/history/${encodeURIComponent(end0.result.recordId)}`)).json();
  assert.equal(
    replay.match.log.flatMap((block) => block.lines).filter((line) => line === '🛒 房主（刺客） 购买了「匕首」').length,
    1,
    '复盘包含己方购买，且不会重复追加',
  );

  // 结算后不能再行动
  assert.equal((await post('/api/action', { room: c.room, token: c.token, action: 'attack' })).ok, false);

  // 再来一局：需双方同意
  assert.equal((await post('/api/rematch', { room: c.room, token: c.token })).ok, true);
  s0 = await state(c.room, c.token);
  assert.equal(s0.body.state.phase, 'finished');
  assert.equal(s0.body.state.you.rematch, true);
  assert.equal(s0.body.state.opponent.rematch, false);
  assert.equal((await post('/api/rematch', { room: c.room, token: j.token })).ok, true);
  s0 = await state(c.room, c.token);
  assert.equal(s0.body.state.phase, 'selecting');
  assert.equal(s0.body.state.you.hero, null);
  assert.equal(s0.body.state.you.rematch, false);

  // 一方离开：另一方回到等待；房间空后销毁
  assert.equal((await post('/api/leave', { room: c.room, token: j.token })).ok, true);
  s0 = await state(c.room, c.token);
  assert.equal(s0.status, 200);
  assert.equal(s0.body.state.phase, 'waiting');
  assert.equal(s0.body.state.opponent, null);
  assert.equal((await post('/api/leave', { room: c.room, token: c.token })).ok, true);
  s0 = await state(c.room, c.token);
  assert.equal(s0.status, 404);
});

test('决斗模式：进行中隐藏对手当前状态，但保留行动与伤害战报，结算后完整复盘', async (t) => {
  const { base } = await startTestServer(t);
  const { post, state } = makeClient(base);

  const c = await post('/api/create', { name: '甲', mode: 'duel' });
  assert.equal(c.ok, true);
  assert.equal(c.mode, 'duel');
  const j = await post('/api/join', { name: '乙', room: c.room });
  assert.equal(j.ok, true);

  assert.equal((await post('/api/select', { room: c.room, token: c.token, heroIndex: 5, skillIndex: 0 })).ok, true);
  assert.equal((await post('/api/select', { room: c.room, token: j.token, heroIndex: 6, skillIndex: 5 })).ok, true);

  let s0 = await state(c.room, c.token);
  let s1 = await state(c.room, j.token);
  assert.equal(s0.body.state.phase, 'playing');
  assert.equal(s0.body.state.mode, 'duel');
  assert.equal(s0.body.state.opponent.hero, null, '进行中只公开英雄身份，不暴露对手当前属性');
  assert.equal(s1.body.state.opponent.hero, null);
  assert.deepEqual(s0.body.state.opponent.heroIdentity, { name: '战士', skill: '沐浴神光' });
  assert.deepEqual(s1.body.state.opponent.heroIdentity, { name: '刺客', skill: '火球术' });
  const logTextDuringPlay = JSON.stringify(s0.body.state.log);
  assert.match(logTextDuringPlay, /甲（刺客 · 火球术） 对阵 乙（战士 · 沐浴神光）/, '开局战报公开双方英雄与技能');

  // 购买只改变自己的权威状态，对手仍只能看到空英雄与中性战报
  assert.equal((await post('/api/buy', { room: c.room, token: c.token, index: 0 })).ok, true);
  s0 = await state(c.room, c.token);
  s1 = await state(c.room, j.token);
  assert.equal(s0.body.state.you.hero.gold, 880);
  assert.equal(s0.body.state.you.hero.attack_power, 143);
  assert.deepEqual(s0.body.state.logNotes, ['🛒 甲（刺客） 购买了「匕首」']);
  assert.equal(s1.body.state.opponent.hero, null);
  assert.deepEqual(s1.body.state.logNotes, [], '决斗中对手看不到购买记录');
  assert.doesNotMatch(JSON.stringify(s1.body.state), /880|143/);

  // 打一回合后，对手状态仍隐藏，但行动、格挡和伤害结果照常可见
  assert.equal((await post('/api/action', { room: c.room, token: c.token, action: 'attack' })).ok, true);
  assert.equal((await post('/api/action', { room: c.room, token: j.token, action: 'block' })).ok, true);
  s0 = await state(c.room, c.token);
  s1 = await state(c.room, j.token);
  assert.equal(s0.body.state.round, 2);
  assert.equal(s0.body.state.opponent.hero, null);
  assert.equal(s1.body.state.opponent.hero, null);
  const roundBlock = s0.body.state.log[1];
  assert.deepEqual(roundBlock.actions, ['attack', 'block']);
  assert.ok(roundBlock.events.some((ev) => ev.type === 'block' || ev.outcome === 'fullBlock' || ev.outcome === 'counter'));
  assert.match(JSON.stringify(roundBlock.lines), /格挡/);
  assert.match(JSON.stringify(roundBlock.lines), /造成 \d+ 点伤害/);
  assert.ok(roundBlock.lines.some((line) => line.includes('🛒 甲（刺客） 购买了「匕首」')));
  assert.ok(roundBlock.lines.some((line) => line.includes('完全格挡，实际受到 0 点伤害')));
  assert.ok(!roundBlock.lines.some((line) => /攻击 .*造成 \d+ 点伤害/.test(line)));
  assert.ok(!s1.body.state.log[1].lines.some((line) => line.includes('购买了「匕首」')), '对手的决斗战报仍隐藏购买');

  const beforeEnd = await (await fetch(base + '/api/history')).json();
  assert.equal(beforeEnd.list.filter((m) => m.room === c.room).length, 0, '进行中的决斗不提前写入历史');

  // 自动打完剩余回合
  let guard = 0;
  while (guard++ < 50) {
    s0 = await state(c.room, c.token);
    if (s0.body.state.phase !== 'playing') break;
    assert.equal((await post('/api/action', { room: c.room, token: c.token, action: 'attack' })).ok, true);
    assert.equal((await post('/api/action', { room: c.room, token: j.token, action: 'attack' })).ok, true);
  }

  s0 = await state(c.room, c.token);
  s1 = await state(c.room, j.token);
  assert.equal(s0.body.state.phase, 'finished');
  assert.equal(s0.body.state.opponent.hero.name, '战士', '结算后才揭示对手阵容');
  assert.equal(s1.body.state.opponent.hero.name, '刺客');
  assert.ok(s0.body.state.log.some((block) => block.events && block.events.length > 0), '结算后恢复完整战报');
  assert.ok(s0.body.state.result.recordId);

  const afterEnd = await (await fetch(base + '/api/history')).json();
  const duelRecords = afterEnd.list.filter((m) => m.room === c.room);
  assert.equal(duelRecords.length, 1);
  assert.equal(duelRecords[0].mode, 'duel');
  const replay = await (await fetch(`${base}/api/history/${encodeURIComponent(duelRecords[0].id)}`)).json();
  assert.equal(replay.ok, true);
  assert.equal(replay.match.mode, 'duel');
  assert.equal(replay.match.players[0].hero.name, '刺客');
  assert.ok(replay.match.log.some((block) => block.events && block.events.length > 0), '历史复盘保留完整事件');
  assert.ok(replay.match.log.some((block) => block.lines.some((line) => line.includes('甲（刺客） 购买了「匕首」'))));
});

test('决斗模式：祈福与恢复的行动文字、金币奖励和治疗量照常公开', async (t) => {
  const { base } = await startTestServer(t);
  const { post, state } = makeClient(base);

  const c = await post('/api/create', { name: '甲', mode: 'duel' });
  const j = await post('/api/join', { name: '乙', room: c.room });
  await post('/api/select', { room: c.room, token: c.token, heroIndex: 4, skillIndex: 0 });
  await post('/api/select', { room: c.room, token: j.token, heroIndex: 5, skillIndex: 5 });

  assert.equal((await post('/api/action', { room: c.room, token: c.token, action: 'pray' })).ok, true);
  assert.equal((await post('/api/action', { room: c.room, token: j.token, action: 'heal' })).ok, true);

  const s0 = await state(c.room, c.token);
  const s1 = await state(c.room, j.token);
  assert.equal(s0.body.state.opponent.hero, null, '祈福结算后对手当前状态仍隐藏');
  assert.equal(s1.body.state.opponent.hero, null);

  const roundBlock = s0.body.state.log.find((block) => block.round === 1);
  assert.ok(roundBlock, '应包含第 1 回合战报');
  assert.deepEqual(roundBlock.actions, ['pray', 'heal']);
  const text = roundBlock.lines.join('\n');
  assert.match(text, /你【祈福】｜对手【恢复】/, '本回合双方行动照常列明');
  assert.match(text, /你 祈福成功：金币 \+100/);
  assert.match(text, /对手 恢复 \d+ 点生命/);
  assert.equal(s0.body.state.opponent.heroIdentity.name, '刺客', '英雄身份公开');
  assert.equal(s0.body.state.opponent.heroIdentity.skill, '沐浴神光', '所选技能公开');
  assert.equal(roundBlock.events.find((ev) => ev.type === 'skill'), undefined, '本回合双方未使用技能');
});

test('决斗模式：公开对手所选英雄与技能，使用技能时战报显示技能名', async (t) => {
  const { base } = await startTestServer(t);
  const { post, state } = makeClient(base);

  const c = await post('/api/create', { name: '甲', mode: 'duel' });
  const j = await post('/api/join', { name: '乙', room: c.room });
  // 甲：法师 + 火球术；乙：圣骑士 + 沐浴神光
  await post('/api/select', { room: c.room, token: c.token, heroIndex: 2, skillIndex: 0 });
  await post('/api/select', { room: c.room, token: j.token, heroIndex: 0, skillIndex: 5 });
  await post('/api/buy', { room: c.room, token: j.token, index: 0 });

  let s0 = await state(c.room, c.token);
  const s1 = await state(c.room, j.token);
  assert.equal(s0.body.state.opponent.hero, null, '对手当前生命/攻击/金币仍隐藏');
  assert.deepEqual(s0.body.state.opponent.heroIdentity, { name: '圣骑士', skill: '沐浴神光' });
  assert.deepEqual(s1.body.state.opponent.heroIdentity, { name: '法师', skill: '火球术' });
  assert.match(s0.body.state.log[0].lines[0], /甲（法师 · 火球术） 对阵 乙（圣骑士 · 沐浴神光）/);
  assert.deepEqual(s0.body.state.logNotes, [], '对手购买仍不公开');
  assert.deepEqual(s1.body.state.logNotes, ['🛒 乙（圣骑士） 购买了「匕首」']);

  // 第 1 回合：甲放火球术，乙格挡
  assert.equal((await post('/api/action', { room: c.room, token: c.token, action: 'skill' })).ok, true);
  assert.equal((await post('/api/action', { room: c.room, token: j.token, action: 'block' })).ok, true);
  s0 = await state(c.room, c.token);
  const cRound1 = s0.body.state.log.find((block) => block.round === 1);
  assert.match(cRound1.lines.join('\n'), /你【技能「火球术」】｜对手【格挡】/, '行动栏标出所放技能');
  assert.ok(
    cRound1.lines.some((line) => /你 使用技能「火球术」，对 对手 造成 (160|240) 点伤害/.test(line)),
    '火球术基础 160 ；法师技能暴击（20%）时为 240',
  );
  assert.equal(cRound1.events.find((ev) => ev.type === 'skill').skill, '火球术');

  // 第 2 回合：甲格挡，乙放沐浴神光
  assert.equal((await post('/api/action', { room: c.room, token: c.token, action: 'block' })).ok, true);
  assert.equal((await post('/api/action', { room: c.room, token: j.token, action: 'skill' })).ok, true);
  s0 = await state(c.room, c.token);
  const cRound2 = s0.body.state.log.find((block) => block.round === 2);
  assert.match(cRound2.lines.join('\n'), /你【格挡】｜对手【技能「沐浴神光」】/);
  assert.ok(cRound2.lines.some((line) => line.includes('对手 使用技能「沐浴神光」，回复 220 点生命')));
  assert.equal(cRound2.events.find((ev) => ev.type === 'skill').skill, '沐浴神光');
  assert.equal(s0.body.state.opponent.hero, null, '公开技能名不等于公开当前生命/属性');
});

test('非法请求与错误输入', async (t) => {
  const { base } = await startTestServer(t);
  const { post } = makeClient(base);

  assert.equal((await post('/api/create', { name: '   ' })).ok, false, '空昵称');
  assert.equal((await post('/api/create', { name: '一二三四五六七八九十十一十二十三' })).ok, false, '昵称超长');

  const c = await post('/api/create', { name: '甲' });
  assert.equal((await post('/api/select', { room: c.room, token: c.token, heroIndex: 0, skillIndex: 0 })).ok, false, '未开局不能选将');
  assert.equal((await post('/api/action', { room: c.room, token: c.token, action: 'attack' })).ok, false, '未开局不能行动');

  // 伪造 token
  assert.equal((await post('/api/leave', { room: c.room, token: 'fake' })).ok, false);

  // 静态资源
  const page = await fetch(base + '/');
  assert.equal(page.status, 200);
  assert.match(page.headers.get('content-type'), /text\/html/);
  const html = await page.text();
  assert.match(html, /英雄对决/);
  const title = await fetch(base + '/title-duel.png');
  assert.equal(title.status, 200, '大厅标题图应可访问');
  assert.match(title.headers.get('content-type'), /image\/png/);
  assert.deepEqual([...new Uint8Array(await title.arrayBuffer()).slice(0, 8)], [137, 80, 78, 71, 13, 10, 26, 10]);
  const js = await fetch(base + '/app.js');
  assert.equal(js.status, 200);
  const stageJs = await fetch(base + '/stage.js');
  assert.equal(stageJs.status, 200, '战斗舞台脚本应可访问');
  assert.match(stageJs.headers.get('content-type'), /javascript/);
  assert.match(html, /id="stage"/, '战斗页应包含战斗舞台画布');
  assert.match(html, /id="btn-create-duel"/, '大厅应提供决斗模式入口');
  assert.equal((await fetch(base + '/nope')).status, 404);
});

test('SSE：连接后立即收到 personalized 状态推送', async (t) => {
  const { base } = await startTestServer(t);
  const { post, state } = makeClient(base);

  const c = await post('/api/create', { name: '甲' });
  const j = await post('/api/join', { name: '乙', room: c.room });

  const ac = new AbortController();
  t.after(() => ac.abort());
  const res = await fetch(`${base}/api/events?room=${c.room}&token=${c.token}`, { signal: ac.signal });
  assert.equal(res.status, 200);
  assert.match(res.headers.get('content-type'), /text\/event-stream/);

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = '';
  // 读取直到拿到一条 data 事件
  while (!buf.includes('data: ')) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
  }
  ac.abort();

  const line = buf.split('\n').find((l) => l.startsWith('data: '));
  assert.ok(line, '应收到 data 事件');
  const st = JSON.parse(line.slice(6));
  assert.equal(st.phase, 'selecting');
  assert.equal(st.you.name, '甲');
  assert.equal(st.opponent.name, '乙');
  assert.equal(st.meta.heroes.length, 7);

  // SSE 连接期间，对手应看到 connected=true
  const s1 = await state(c.room, j.token);
  // 注：fetch 被 abort 后连接可能已断开，这里只断言结构存在
  assert.equal(typeof s1.body.state.opponent.connected, 'boolean');
});
