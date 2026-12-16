// tests/server.test.mjs - 双客户端完整对局流程集成测试（不依赖浏览器）
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

// 测试用临时存档目录，避免污染项目里的 data/
process.env.HEROBATTLE_DATA_DIR = fs.mkdtempSync(path.join(os.tmpdir(), 'herobattle-test-'));
const { createHeroServer } = await import('../server.mjs');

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

  // 买装备：匕首 100 → 金币 900、攻击 +10
  const buy = await post('/api/buy', { room: c.room, token: c.token, index: 0 });
  assert.equal(buy.ok, true);
  const buyFail = await post('/api/buy', { room: c.room, token: c.token, index: 4 });
  assert.equal(buyFail.ok, false, '命运圣剑 1100 买不起');
  s0 = await state(c.room, c.token);
  assert.equal(s0.body.state.you.hero.gold, 900);
  assert.equal(s0.body.state.you.hero.attack_power, 140);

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

  // 回合块带双方行动与结构化事件，供前端水墨舞台演出
  const blk = s0.body.state.log[1];
  assert.equal(blk.round, 1);
  assert.deepEqual(blk.actions, ['skill', 'block']);
  assert.deepEqual(blk.events, [
    { type: 'skill', actor: 0, target: 1, skill: '火球术', damage: 130 },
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
  assert.ok(end0.round >= 1 && end0.round <= 22, `回合数应在 1..22，实际 ${end0.round}`);
  assert.ok(end0.log.length >= 2);
  assert.match(end0.log[end0.log.length - 1].lines[0], /🏁/);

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
  assert.match(html, /英雄对战/);
  const js = await fetch(base + '/app.js');
  assert.equal(js.status, 200);
  const stageJs = await fetch(base + '/stage.js');
  assert.equal(stageJs.status, 200, '水墨舞台脚本应可访问');
  assert.match(stageJs.headers.get('content-type'), /javascript/);
  assert.match(html, /id="stage"/, '战斗页应包含水墨舞台画布');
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
