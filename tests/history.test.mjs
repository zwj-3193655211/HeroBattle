// tests/history.test.mjs - 对局存档与复盘接口测试
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const DATA_DIR = fs.mkdtempSync(path.join(os.tmpdir(), 'herobattle-history-'));
process.env.HEROBATTLE_DATA_DIR = DATA_DIR;
const { createHeroServer } = await import('../server.mjs');
const { HISTORY_FILE } = await import('../store.mjs');

async function startTestServer(t) {
  const server = createHeroServer();
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  t.after(async () => {
    server.closeAllConnections?.();
    await new Promise((resolve) => server.close(resolve));
  });
  return base;
}

function makeClient(base) {
  const post = async (p, body) => {
    const res = await fetch(base + p, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    });
    return res.json();
  };
  const get = async (p) => {
    const res = await fetch(base + p);
    return { status: res.status, body: await res.json() };
  };
  const state = async (room, token) => (await get(`/api/state?room=${room}&token=${token}`)).body;
  return { post, get, state };
}

/** 打一整局：甲方进攻，乙方只祈福（不还手），直到分出胜负 */
async function playFullGame(client) {
  const a = await client.post('/api/create', { name: '甲' });
  const b = await client.post('/api/join', { name: '乙', room: a.room });
  await client.post('/api/select', { room: a.room, token: a.token, heroIndex: 2, skillIndex: 0 }); // 法师
  await client.post('/api/select', { room: a.room, token: b.token, heroIndex: 5, skillIndex: 0 }); // 刺客

  let guard = 0;
  while (guard++ < 40) {
    const st = await client.state(a.room, a.token);
    if (st.state.phase !== 'playing') break;
    const myAction = st.state.you.hero.cool_down <= 0 ? 'skill' : 'attack';
    const r1 = await client.post('/api/action', { room: a.room, token: a.token, action: myAction });
    assert.equal(r1.ok, true, `甲方提交失败：${JSON.stringify(r1)}`);
    const r2 = await client.post('/api/action', { room: a.room, token: b.token, action: 'pray' });
    assert.equal(r2.ok, true, `乙方提交失败：${JSON.stringify(r2)}`);
  }
  return { a, b };
}

test('对局结束后自动存档，并可通过接口读取复盘', async (t) => {
  const base = await startTestServer(t);
  const client = makeClient(base);

  const before = await client.get('/api/history');
  assert.equal(before.body.ok, true);
  assert.equal(before.body.list.length, 0, '开局前没有历史记录');

  const { a } = await playFullGame(client);

  // 1. 列表接口
  const list = await client.get('/api/history');
  assert.equal(list.status, 200);
  assert.equal(list.body.list.length, 1);
  const item = list.body.list[0];
  assert.ok(item.id);
  assert.match(item.time, /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/);
  assert.equal(item.room, a.room);
  assert.ok(item.rounds >= 1 && item.rounds <= 30, `回合数异常：${item.rounds}`);
  assert.equal(item.players.length, 2);
  assert.equal(item.players[0].name, '甲');
  assert.equal(item.players[1].name, '乙');
  assert.equal(item.players[0].hero, '法师');
  assert.equal(item.players[1].hero, '刺客');
  assert.equal(item.players[0].result, 'win');
  assert.equal(item.players[1].result, 'lose');
  assert.ok(item.reason.length > 0);

  // 2. 复盘详情接口
  const detail = await client.get('/api/history/' + encodeURIComponent(item.id));
  assert.equal(detail.status, 200);
  const match = detail.body.match;
  assert.equal(match.id, item.id);
  assert.ok(match.log.length >= 2, '战报应包含开局与回合记录');
  assert.ok(match.log.some((b) => b.round > 0), '战报应包含回合分隔');
  assert.ok(match.players[0].hero.skill.name, '应保存技能信息');
  assert.ok(match.players[0].finalHp >= 0);

  // 3. 未知 id 返回 404
  const missing = await client.get('/api/history/not-exist');
  assert.equal(missing.status, 404);

  // 4. 存档文件确实落盘
  assert.ok(fs.existsSync(HISTORY_FILE), '应生成 history.json');
  const saved = JSON.parse(fs.readFileSync(HISTORY_FILE, 'utf8'));
  assert.equal(saved.length, 1);
  assert.equal(saved[0].id, item.id);

  // 5. 结算状态里带上存档 id，方便客户端一键复盘
  const st = await client.state(a.room, a.token);
  assert.ok(st.state.result.recordId, '结算结果应包含 recordId');
  assert.equal(st.state.result.recordId, item.id);
});

test('多局记录按时间倒序排列', async (t) => {
  const base = await startTestServer(t);
  const client = makeClient(base);

  const before = (await client.get('/api/history')).body.list.length;
  await playFullGame(client);
  await new Promise((r) => setTimeout(r, 1100)); // 保证时间戳不同
  const second = await playFullGame(client);

  const list = await client.get('/api/history');
  assert.equal(list.body.list.length, before + 2);
  assert.equal(list.body.list[0].room, second.a.room, '最新一局排在最前');
  assert.ok(list.body.list[0].ts >= list.body.list[1].ts);
});
