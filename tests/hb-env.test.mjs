// tests/hb-env.test.mjs - 无界面训练环境（双座位同时选动作、同时结算）测试
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import readline from 'node:readline';
import { fileURLToPath } from 'node:url';
import {
  HeroBattleEnv, ACTION_LIST, NUM_ACTIONS, NUM_ITEMS, FEATURE_SIZE, FEATURE_NAMES,
  LEGACY_FEATURE_NAMES, makeRng,
} from '../sim/hb-env.mjs';

test('hb-env：reset 固定 seed 可复现，并暴露 41 维特征与动作/购买掩码', () => {
  const e1 = new HeroBattleEnv();
  const e2 = new HeroBattleEnv();
  const o1 = e1.reset({ heroes: [2, 5], skills: [0, 2], seed: 42 });
  const o2 = e2.reset({ heroes: [2, 5], skills: [0, 2], seed: 42 });
  assert.equal(LEGACY_FEATURE_NAMES.length, 39);
  assert.equal(FEATURE_SIZE, 41);
  assert.equal(FEATURE_NAMES.length, FEATURE_SIZE);
  assert.deepEqual(FEATURE_NAMES.slice(-2), ['self_skill_ready', 'opp_skill_ready']);
  assert.deepEqual(FEATURE_NAMES.slice(0, 39), LEGACY_FEATURE_NAMES);
  assert.deepEqual(o1.seats[0].features, o2.seats[0].features);
  assert.equal(o1.seats[0].self.hero, '法师');
  assert.equal(o1.seats[1].self.hero, '刺客');
  assert.equal(o1.seats[1].self.attackPower, 132, '刺客基础攻击 120 × 1.1');
  assert.deepEqual(o1.seats[0].actionMask, [1, 1, 1, 1, 1]);
  assert.equal(o1.seats[0].buyMask.length, NUM_ITEMS);
  assert.equal(ACTION_LIST.length, NUM_ACTIONS);

  // 不传 heroes/skills 时用 seed 随机选，但同 seed 结果一致
  const r1 = e1.reset({ seed: 7 });
  const r2 = e2.reset({ seed: 7 });
  assert.equal(r1.seats[0].self.hero, r2.seats[0].self.hero);
  assert.equal(r1.seats[1].self.hero, r2.seats[1].self.hero);
  assert.equal(r1.seats[0].self.skill, r2.seats[0].self.skill);
});

test('hb-env：双方技能可用标记严格由当前实际冷却决定', () => {
  const env = new HeroBattleEnv();
  env.reset({ heroes: [2, 0], skills: [0, 0], seed: 1 });

  let obs = env.observation();
  assert.equal(obs.seats[0].features[39], 1);
  assert.equal(obs.seats[0].features[40], 1);
  assert.equal(obs.seats[1].features[39], 1);
  assert.equal(obs.seats[1].features[40], 1);

  env.fighters[1].coolDown = 2;
  obs = env.observation();
  assert.equal(obs.seats[0].features[39], 1, '座位 0 自己可放技能');
  assert.equal(obs.seats[0].features[40], 0, '座位 0 看到对手冷却中');
  assert.equal(obs.seats[1].features[39], 0, '座位 1 自己冷却中');
  assert.equal(obs.seats[1].features[40], 1, '座位 1 看到对手可放技能');

  env.fighters[0].coolDown = 1;
  env.fighters[1].coolDown = 1;
  const out = env.step(['attack', 'attack']);
  assert.equal(out.done, false);
  assert.equal(out.observation.seats[0].self.coolDown, 0, '冷却在回合末扣减');
  assert.equal(out.observation.seats[0].features[39], 1);
  assert.equal(out.observation.seats[0].features[40], 1);
});

test('hb-env：双座位同时选动作同时结算；格挡成功触发格挡反击并按特性成长', () => {
  const env = new HeroBattleEnv();
  // 座位0 = 战士（铁壁），座位1 = 圣骑士（守护）；战士格挡、圣骑士攻击
  env.reset({ heroes: [6, 0], skills: [0, 0], seed: 42 });
  const out = env.step(['block', { action: 'attack' }]);
  assert.equal(out.done, false);
  assert.equal(out.round, 1);
  assert.equal(out.nextRound, 2);
  // 圣骑士 85 攻，伤害 68~85、暴击最多 128 < 245，必定被完全格挡；战士随后格挡反击
  const outcomes = out.events.map((e) => e.outcome || e.type);
  assert.ok(outcomes.includes('fullBlock'));
  assert.ok(outcomes.includes('counter'));
  assert.ok(!out.events.some((e) => e.outcome === 'fullBlock' && 'reflect' in e), '不再有反伤');
  const warrior = out.observation.seats[0].self;
  assert.equal(warrior.traitStacks, 1, '铁壁完全格挡 +1 层');
  assert.equal(warrior.blockValue, 250, '格挡值 245 → 250');
  assert.equal(warrior.health, 1300, '完全格挡者不掉血');
  assert.ok(out.observation.seats[1].self.health < 1200, '圣骑士吃到了格挡反击伤害');
  // 圣骑士是被反击方：反击暴击命中他时按「受到命中暴击」叠加守护
  const counter = out.events.find((e) => e.outcome === 'counter');
  assert.equal(counter.crit, true, '战士的格挡反击暴击');
  assert.equal(out.observation.seats[1].self.traitStacks, 1, '被暴击的格挡反击命中，触发圣骑士守护');
  assert.equal(out.observation.seats[1].self.guardBlessed, true, '并获得一次庇佑');
  assert.deepEqual(out.observation.seats, env.observation().seats);
});

test('hb-env：非法动作与买不起的装备会先整体校验并拒绝，不改动状态', () => {
  const env = new HeroBattleEnv();
  env.reset({ heroes: [2, 0], skills: [0, 0], seed: 1 }); // 座位0 法师 + 火球术(cd2)
  const before = JSON.stringify(env.observation().seats);

  assert.throws(() => env.step(['punch', 'block']), /动作无效/);
  assert.throws(() => env.step([{ action: 'attack', buys: [7] }, 'block']), /金币不足/);
  assert.throws(() => env.step([{ action: 'attack', buys: [4, 4] }, 'block']), /金币不足/, '连续购买第二件买不起也整体拒绝');
  assert.throws(() => env.step(['attack']), /seat0/);
  assert.equal(env.round, 1);
  assert.equal(JSON.stringify(env.observation().seats), before, '校验失败不应修改任何状态');

  // 合法：买两把匕首（不限购）+ 放技能
  const out = env.step([{ action: 'skill', buys: [0, 0] }, 'block']);
  const mage = out.observation.seats[0].self;
  assert.equal(mage.gold, 1000 - 120 * 2);
  assert.equal(mage.rawAttackPower, 120 + 20);
  assert.equal(mage.coolDown, 1, '火球术冷却 2，回合末 -1 → 1');
  assert.deepEqual(out.observation.seats[0].actionMask, [1, 0, 1, 1, 1], '冷却中技能被遮罩');
  assert.throws(() => env.step(['skill', 'block']), /冷却/);
  // 购买后的攻击力立即反映在快照中
  assert.equal(mage.attackPower, 140);
});

test('hb-env：模型动作掩码只在最后一回合禁止祈福', () => {
  const env = new HeroBattleEnv();
  env.reset({ heroes: [2, 0], skills: [0, 0], seed: 1 });
  env.round = 28;
  assert.deepEqual(env.actionMask(0), [1, 1, 1, 1, 1]);
  env.round = 29;
  assert.deepEqual(env.actionMask(0), [1, 1, 0, 1, 1], '第 29 回合起不再向模型开放祈福');
  env.round = 30;
  assert.deepEqual(env.actionMask(0), [1, 1, 0, 1, 1], '第 30 回合同样禁祈福');
});

test('hb-env：随机合法对局都能在 30 回合内结束，零和奖励、结果自洽', () => {
  const actionRng = makeRng(20261217);
  for (let seed = 1; seed <= 60; seed++) {
    const env = new HeroBattleEnv();
    let out;
    let guard = 0;
    env.reset({ seed });
    while (!env.done && guard++ < 40) {
      const actions = [0, 1].map((seat) => {
        const mask = env.actionMask(seat);
        const legal = [];
        for (let i = 0; i < mask.length; i++) if (mask[i]) legal.push(i);
        const action = legal[Math.floor(actionRng() * legal.length)];
        // 偶尔尝试购买买得起的随机装备
        const buys = [];
        if (actionRng() < 0.3) {
          const bm = env.buyMask(seat);
          const idx = Math.floor(actionRng() * bm.length);
          if (bm[idx]) buys.push(idx);
        }
        return buys.length ? { action, buys } : action;
      });
      out = env.step(actions);
    }
    assert.equal(env.done, true, `seed ${seed} 应在 30 回合内结束`);
    assert.ok(out.round >= 1 && out.round <= 30);
    assert.ok(out.observation.round >= 1 && out.observation.round <= 30);
    assert.equal(out.rewards[0] + out.rewards[1], 0, '零和奖励');
    if (out.result.type === 'win') {
      assert.ok([0, 1].includes(out.winner));
      assert.equal(out.rewards[out.winner], 1);
      assert.equal(out.rewards[1 - out.winner], -1);
    } else {
      assert.equal(out.winner, null);
      assert.deepEqual(out.rewards, [0, 0]);
    }
  }
});

test('hb-env：compact 模式返回特征与掩码，不含大快照', () => {
  const env = new HeroBattleEnv();
  env.reset({ heroes: [5, 3], skills: [3, 0], seed: 99 }); // 刺客冰爆 vs 狂战士火球
  const out = env.step(['skill', 'attack'], { compact: true });
  assert.equal(out.obs.length, 2);
  assert.equal(out.obs[0].length, FEATURE_SIZE);
  assert.equal(out.obs[1].length, FEATURE_SIZE);
  assert.equal(out.mask.length, 2);
  assert.equal(out.mask[0].length, NUM_ACTIONS);
  assert.equal(out.buyMask.length, 2);
  assert.equal(out.observation, undefined);
  assert.equal(out.lines, undefined);
  // 狂战士受伤后狂怒层数应体现在特征里（trait_stacks_norm 索引 11）；冰爆 120/1100 → 1 层
  const atkIdx = 1;
  assert.ok(out.obs[1][atkIdx] > 0);
  assert.ok(out.obs[1][11] > 0, '累计已损失生命达到 10% 后狂怒层数进入特征');
});

test('hb-env worker：JSON 行单局与向量批量命令可用', async (t) => {
  const workerPath = fileURLToPath(new URL('../sim/hb-env.mjs', import.meta.url));
  const child = spawn(process.execPath, [workerPath, '--worker'], {
    stdio: ['pipe', 'pipe', 'pipe'],
    windowsHide: true,
  });
  const rl = readline.createInterface({ input: child.stdout });
  const waiting = [];
  rl.on('line', (line) => {
    const resolve = waiting.shift();
    if (resolve) resolve(JSON.parse(line));
  });
  t.after(() => {
    try { child.stdin.write(JSON.stringify({ cmd: 'close' }) + '\n'); } catch { /* ignore */ }
    try { child.kill(); } catch { /* ignore */ }
  });
  const call = (msg) => new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`worker 超时：${msg.cmd}`)), 4000);
    waiting.push((res) => { clearTimeout(timer); resolve(res); });
    child.stdin.write(JSON.stringify(msg) + '\n');
  });

  const meta = await call({ cmd: 'meta' });
  assert.equal(meta.ok, true);
  assert.equal(meta.feature_names.length, FEATURE_SIZE);
  assert.equal(meta.actions.length, NUM_ACTIONS);
  assert.equal(meta.items.length, NUM_ITEMS);

  const reset = await call({ cmd: 'reset', heroes: [2, 5], skills: [0, 3], seed: 42 });
  assert.equal(reset.ok, true);
  assert.equal(reset.obs.length, 2);
  assert.equal(reset.obs[0].length, FEATURE_SIZE);
  assert.equal(reset.mask[0].length, NUM_ACTIONS);

  const step = await call({ cmd: 'step', actions: ['attack', { action: 'block' }] });
  assert.equal(step.ok, true);
  assert.equal(step.playedRound, 1);
  assert.equal(step.obs.length, 2);
  assert.ok(Array.isArray(step.events));

  const bad = await call({ cmd: 'step', actions: ['attack', 'nonsense'] });
  assert.equal(bad.ok, false);
  assert.match(bad.error, /动作无效/);

  const vecReset = await call({ cmd: 'vec_reset', seeds: [11, 22, 33] });
  assert.equal(vecReset.ok, true);
  assert.equal(vecReset.results.length, 3);
  assert.equal(vecReset.results[2].obs[1].length, FEATURE_SIZE);

  const vecStep = await call({
    cmd: 'vec_step',
    actions: [['attack', 'attack'], ['block', 'attack'], [{ action: 'pray' }, 'skill']],
  });
  assert.equal(vecStep.ok, true);
  assert.equal(vecStep.results.length, 3);
  for (const r of vecStep.results) {
    assert.equal(r.obs.length, 2);
    assert.equal(r.rewards.length, 2);
  }

  const partial = await call({ cmd: 'vec_reset', indices: [1], seeds: [99], heroes: [[2, 5]], skills: [[0, 0]] });
  assert.equal(partial.ok, true);
  assert.equal(partial.results.length, 1);
});

test('hb-env worker：显式环境变量只覆盖该进程内的泰坦生命加成', async (t) => {
  const workerPath = fileURLToPath(new URL('../sim/hb-env.mjs', import.meta.url));
  const child = spawn(process.execPath, [workerPath, '--worker'], {
    env: { ...process.env, HB_SIM_TITAN_HEALTH: '2600' },
    stdio: ['pipe', 'pipe', 'pipe'],
    windowsHide: true,
  });
  const rl = readline.createInterface({ input: child.stdout });
  const waiting = [];
  rl.on('line', (line) => {
    const resolve = waiting.shift();
    if (resolve) resolve(JSON.parse(line));
  });
  t.after(() => {
    try { child.stdin.write(JSON.stringify({ cmd: 'close' }) + '\n'); } catch { /* ignore */ }
    try { child.kill(); } catch { /* ignore */ }
  });
  const call = (msg) => new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`worker 超时：${msg.cmd}`)), 4000);
    waiting.push((res) => { clearTimeout(timer); resolve(res); });
    child.stdin.write(JSON.stringify(msg) + '\n');
  });

  const meta = await call({ cmd: 'meta' });
  assert.deepEqual(meta.rule_overrides, { titan_health: 2600 });
  assert.equal(meta.equipment.find((item) => item.name === '泰坦之心').health_bonus, 2600);
  assert.equal(meta.equipment.find((item) => item.name === '命运圣剑').attack_bonus, 75);

  await call({ cmd: 'reset', heroes: [6, 6], skills: [5, 5], seed: 20261441 });
  let gold = 1000;
  let last = null;
  for (let i = 0; i < 10 && gold < 1100; i += 1) {
    last = await call({ cmd: 'step', actions: ['pray', 'heal'] });
    gold = Math.round(last.obs[0][3] * 1500);
  }
  assert.ok(gold >= 1100, '祈福应攒够泰坦价格');
  const before = Math.round(last.obs[0][2] * 2500);
  const bought = await call({ cmd: 'step', actions: [{ action: 'block', buys: [6] }, 'block'] });
  const after = Math.round(bought.obs[0][2] * 2500);
  assert.equal(after - before, 2600);
});
