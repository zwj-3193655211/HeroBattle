import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

class FakeClassList {
  constructor() {
    this.values = new Set();
  }

  add(name) {
    this.values.add(name);
  }

  remove(name) {
    this.values.delete(name);
  }

  toggle(name, force) {
    if (force === undefined) {
      if (this.values.has(name)) this.values.delete(name);
      else this.values.add(name);
      return this.values.has(name);
    }
    if (force) this.values.add(name);
    else this.values.delete(name);
    return Boolean(force);
  }

  contains(name) {
    return this.values.has(name);
  }
}

function makeElement() {
  return { classList: new FakeClassList(), innerHTML: '' };
}

test('历史战绩：读取排行榜时显示内容与加载/失败状态，不留下空白容器', async () => {
  const source = fs.readFileSync(new URL('../public/app.js', import.meta.url), 'utf8');
  const historyList = makeElement();
  const rankList = makeElement();
  const tabContainer = {
    buttons: ['matches', 'rank'].map((name) => ({ dataset: { tab: name }, classList: new FakeClassList() })),
    querySelectorAll() {
      return this.buttons;
    },
  };
  const elements = new Map([
    ['#history-list', historyList],
    ['#rank-list', rankList],
    ['#screen-history .tabs', tabContainer],
  ]);
  let fetchImpl = async () => ({
    ok: true,
    json: async () => ({
      ok: true,
      list: [
        {
          id: 'match-1',
          time: '2026-12-18 18:00:00',
          room: '1234',
          rounds: 9,
          mode: 'ai',
          reason: '测试获胜',
          players: [
            { name: '阿伟', hero: '游侠', result: 'win' },
            { name: 'AI·未知对手', hero: '战士', result: 'lose' },
          ],
        },
      ],
    }),
  });
  const context = vm.createContext({
    console,
    document: {
      addEventListener() {},
      querySelector(selector) {
        return elements.get(selector) || null;
      },
      querySelectorAll() {
        return [];
      },
    },
    fetch: (...args) => fetchImpl(...args),
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    window: { scrollTo() {} },
  });
  vm.runInContext(source, context);

  await vm.runInContext('loadHistory()', context);
  vm.runInContext("selectHistoryTab('rank')", context);
  assert.equal(historyList.classList.contains('hidden'), true);
  assert.equal(rankList.classList.contains('hidden'), false);
  assert.match(rankList.innerHTML, /阿伟/);
  assert.match(rankList.innerHTML, /9 回合/);
  assert.match(rankList.innerHTML, /最快获胜的 10 场/);

  vm.runInContext("historyStatus = 'loading'", context);
  vm.runInContext('renderRank()', context);
  assert.match(rankList.innerHTML, /正在读取排行榜/);

  fetchImpl = async () => {
    throw new Error('offline');
  };
  await vm.runInContext('loadHistory()', context);
  assert.match(rankList.innerHTML, /读取排行榜失败/);
  assert.match(historyList.innerHTML, /读取战绩失败/);
});

test('复盘页：AI 对手直接显示模型型号，人类一侧不出现「AI 模型」徽章', async () => {
  const source = fs.readFileSync(new URL('../public/app.js', import.meta.url), 'utf8');
  const elements = new Map();
  for (const selector of ['#replay-head', '#replay-log', '#result-overlay']) {
    elements.set(selector, makeElement());
  }
  const context = vm.createContext({
    console,
    document: {
      addEventListener() {},
      querySelector(selector) {
        return elements.get(selector) || null;
      },
      querySelectorAll() {
        return [];
      },
    },
    fetch: async () => ({
      ok: true,
      json: async () => ({
        ok: true,
        match: {
          id: 'match-replay',
          time: '2026-12-20 23:18:44',
          room: '9038',
          rounds: 21,
          mode: 'ai',
          aiModel: { id: 'berserker-rule', label: '狂战士规则', update: null, temperature: 0 },
          result: { reason: 'berserker-rule（狂战士） 击败了 jevon（狂战士）' },
          players: [
            { name: 'jevon', hero: { name: '狂战士', skill: { name: '沐浴神光' }, attack_power: 180, gold: 0 }, finalHp: 1449, result: 'lose' },
            { name: 'berserker-rule', hero: { name: '狂战士', skill: { name: '沐浴神光' }, attack_power: 148, gold: 0 }, finalHp: 0, result: 'win' },
          ],
          log: [],
        },
      }),
    }),
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    window: { scrollTo() {} },
  });
  vm.runInContext(source, context);

  await vm.runInContext("openReplay('match-replay')", context);
  const head = elements.get('#replay-head').innerHTML;
  assert.match(head, /<b>jevon<\/b>/, '人类一侧显示玩家名');
  assert.match(head, /<b>berserker-rule<\/b>/, 'AI 一侧显示模型型号');
  assert.ok(!head.includes('AI 模型'), '型号已作为名称展示，不再重复渲染 AI 模型徽章');
  assert.ok(!head.includes('未知对手'));
});

test('历史战绩：从复盘返回时切回战绩列表并重新加载数据', async () => {
  const source = fs.readFileSync(new URL('../public/app.js', import.meta.url), 'utf8');
  const historyList = makeElement();
  const rankList = makeElement();
  const resultOverlay = makeElement();
  const tabContainer = {
    buttons: ['matches', 'rank'].map((name) => ({ dataset: { tab: name }, classList: new FakeClassList() })),
    querySelectorAll() {
      return this.buttons;
    },
  };
  const elements = new Map([
    ['#history-list', historyList],
    ['#rank-list', rankList],
    ['#result-overlay', resultOverlay],
    ['#screen-history .tabs', tabContainer],
  ]);
  let fetchCalls = 0;
  const context = vm.createContext({
    console,
    document: {
      addEventListener() {},
      querySelector(selector) {
        return elements.get(selector) || null;
      },
      querySelectorAll() {
        return [];
      },
    },
    fetch: async () => {
      fetchCalls += 1;
      return {
        ok: true,
        json: async () => ({
          ok: true,
          list: [
            {
              id: 'match-2',
              time: '2026-12-18 18:30:00',
              room: '5678',
              rounds: 12,
              mode: 'ai',
              reason: '测试获胜',
              players: [
                { name: '阿伟', hero: '圣骑士', result: 'win' },
                { name: 'AI·未知对手', hero: '狂战士', result: 'lose' },
              ],
            },
          ],
        }),
      };
    },
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    window: { scrollTo() {} },
  });
  vm.runInContext(source, context);

  vm.runInContext("showScreen('replay')", context);
  await vm.runInContext('openHistory()', context);

  assert.equal(fetchCalls, 1, '返回战绩列表时应重新请求战绩');
  assert.equal(vm.runInContext('currentScreen', context), 'history');
  assert.equal(vm.runInContext('historyStatus', context), 'loaded');
  assert.equal(historyList.classList.contains('hidden'), false);
  assert.equal(rankList.classList.contains('hidden'), true);
  assert.match(historyList.innerHTML, /阿伟/);
  assert.match(source, /\$\('#btn-history'\)\.addEventListener\('click',\s*openHistory\)/);
  assert.match(source, /\$\('#btn-replay-back'\)\.addEventListener\('click',\s*openHistory\)/);
});
