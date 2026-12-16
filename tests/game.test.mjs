// tests/game.test.mjs - 规则引擎单元测试
import test from 'node:test';
import assert from 'node:assert/strict';
import { Fighter, SKILL_LIST, EQUIPMENT_POOL, createFighter, resolveRound, resolveRoundDetailed, judgeRound, MAX_ROUNDS } from '../game.mjs';

/** 构造一个按固定序列返回的随机源；耗尽后返回 fallback */
function seqRng(values, fallback = 0.99) {
  let i = 0;
  return () => (i < values.length ? values[i++] : fallback);
}

function make(name, hp, atk, skillName = '火球术') {
  const s = SKILL_LIST.find((x) => x.name === skillName);
  return new Fighter(name, hp, atk, s);
}

test('攻击 + 格挡：伤害低于 225 完全格挡并反弹给攻击方', () => {
  const a = make('甲', 1200, 100);
  const b = make('乙', 1200, 100);
  a.currentAction = 'attack';
  b.currentAction = 'block';
  // 甲的攻击：randInt 取最小 70，暴击判定 0.5 不暴击
  const lines = resolveRound(a, b, seqRng([0, 0.5, 0.5, 0.5]));
  assert.equal(a.health, 1200 - 70);
  assert.equal(b.health, 1200);
  assert.ok(lines.some((l) => l.includes('完全格挡') && l.includes('反弹 70')));
});

test('攻击 + 格挡：伤害超过 225 时只受超出部分', () => {
  const a = make('甲', 1200, 200);
  const b = make('乙', 1200, 100);
  a.currentAction = 'attack';
  b.currentAction = 'block';
  // 甲攻击：randInt 170..200 → 197，暴击 0.1<0.2 → 394；格挡 225 后 169
  // 乙的行动是 block 不掷骰
  const lines = resolveRound(a, b, seqRng([0.9, 0.1]));
  assert.equal(b.health, 1200 - 169);
  assert.equal(a.health, 1200);
  assert.ok(lines.some((l) => l.includes('格挡了 225 点') && l.includes('169')));
});

test('普通攻击不格挡：20% 暴击伤害翻倍', () => {
  const a = make('甲', 1200, 100);
  const b = make('乙', 1200, 100);
  a.currentAction = 'attack';
  b.currentAction = 'block';
  // 甲 randInt 100，暴击 0.05 → 200 → 低于 225 被反弹
  let lines = resolveRound(a, b, seqRng([0.99, 0.05]));
  assert.equal(a.health, 1000);
  assert.ok(lines.some((l) => l.includes('暴击')));

  // 不格挡：直接扣血
  const c = make('丙', 1200, 100);
  const d = make('丁', 1200, 100);
  c.currentAction = 'attack';
  d.currentAction = 'pray';
  // 丙 randInt 100、暴击 → 200；丁祈福被打断（被攻击）
  lines = resolveRound(c, d, seqRng([0.99, 0.05]));
  assert.equal(d.health, 1000);
  assert.equal(d.attackPower, 100);
  assert.equal(d.gold, 1000);
  assert.ok(lines.some((l) => l.includes('祈福被打断')));
});

test('祈福/恢复：没被打断时生效', () => {
  const a = make('甲', 1200, 100);
  const b = make('乙', 1200, 100);
  a.currentAction = 'pray';
  b.currentAction = 'heal';
  a.health -= 300; // 1180→... 等一下，直接设 900 更直观
  a.health = 900;
  b.health = 800;
  const lines = resolveRound(a, b, seqRng([]));
  assert.equal(a.attackPower, 120, '祈福 攻击+20');
  assert.equal(a.gold, 1100, '祈福 金币+100');
  assert.equal(b.health, 1050, '恢复 +250');
  assert.ok(lines.some((l) => l.includes('祈福成功')));
  assert.ok(lines.some((l) => l.includes('恢复 250')));
});

test('技能：伤害无视格挡；治疗技能回血且冷却递增', () => {
  const a = make('甲', 1200, 100, '火球术'); // 伤害130 冷却2
  const b = make('乙', 1200, 100, '沐浴神光'); // 治疗 冷却3
  a.health = 900;
  a.currentAction = 'skill';
  b.currentAction = 'block';
  let lines = resolveRound(a, b, seqRng([]));
  assert.equal(b.health, 1200 - 130, '技能伤害无视格挡');
  assert.equal(a.coolDown, 1, '火球术冷却2，回合末 -1 → 1');
  assert.equal(a.num, 1);
  assert.ok(lines.some((l) => l.includes('火球术')));

  // 第二回合无法用技能（冷却中），第三回合恢复可用
  a.currentAction = 'block';
  b.currentAction = 'skill'; // 沐浴神光
  lines = resolveRound(a, b, seqRng([]));
  assert.equal(a.coolDown, 0, '过一回合冷却归零');
  assert.equal(b.health, 1200 - 130 + 250, '治疗技能 +250');
  assert.equal(b.coolDown, 2, '沐浴神光冷却3，回合末 -1 → 2');
  assert.equal(b.num, 1);
});

test('技能冷却逐次 +1', () => {
  const a = make('甲', 5000, 100, '冰爆'); // 冷却1
  const b = make('乙', 5000, 100);
  const cd = [];
  for (let i = 0; i < 2; i++) {
    a.currentAction = 'skill';
    b.currentAction = 'block';
    // 让冷却先归零再放
    while (a.coolDown > 0) {
      a.currentAction = 'block';
      b.currentAction = 'block';
      resolveRound(a, b, seqRng([]));
    }
    resolveRound(a, b, seqRng([]));
    cd.push(a.coolDown);
  }
  // 冰爆 cd=1：第一次 1+0-1=0；第二次 1+1-1=1
  assert.deepEqual(cd, [0, 1]);
  assert.equal(a.num, 2);
});

test('装备购买：扣金币并加属性，金币不足拒绝', () => {
  const f = createFighter(0, 0);
  const atk0 = f.attackPower;
  const price = EQUIPMENT_POOL[0].price; // 匕首 100
  f.gold = 150;
  let r = f.buy(0);
  assert.equal(r.ok, true);
  assert.equal(f.gold, 150 - price);
  assert.equal(f.attackPower, atk0 + EQUIPMENT_POOL[0].attack_bonus);
  r = f.buy(4); // 命运圣剑 1100
  assert.equal(r.ok, false);
  assert.equal(r.error, '金币不足');
  r = f.buy(999);
  assert.equal(r.ok, false);
});

test('胜负判定：击杀 / 同归于尽 / 22 回合血量判定 / 平局', () => {
  const a = make('甲', 100, 100);
  const b = make('乙', 100, 100);
  a.health = -5;
  b.health = 50;
  let v = judgeRound(a, b, 5);
  assert.deepEqual([v.type, v.winner], ['win', 'b']);

  a.health = -1;
  b.health = 0;
  v = judgeRound(a, b, 5);
  assert.equal(v.type, 'mutual');

  a.health = 300;
  b.health = 200;
  assert.equal(judgeRound(a, b, MAX_ROUNDS - 1), null);
  v = judgeRound(a, b, MAX_ROUNDS);
  assert.deepEqual([v.type, v.winner], ['win', 'a']);

  a.health = 200;
  b.health = 200;
  v = judgeRound(a, b, MAX_ROUNDS);
  assert.equal(v.type, 'draw');
});

test('createFighter 校验下标', () => {
  assert.throws(() => createFighter(99, 0), /英雄编号无效/);
  assert.throws(() => createFighter(0, -1), /技能编号无效/);
  const f = createFighter(2, 5);
  assert.equal(f.name, '法师');
  assert.equal(f.skill.name, '沐浴神光');
  assert.equal(f.gold, 1000);
});

// ───────── 结构化事件（前端水墨舞台演出用） ─────────

test('事件：普攻命中 / 暴击 / 完全格挡反弹 / 格挡被击穿', () => {
  // 普攻命中：甲 100 攻打 乙 → 70 伤害，不暴击
  let a = make('甲', 1200, 100);
  let b = make('乙', 1200, 100);
  a.currentAction = 'attack';
  b.currentAction = 'block';
  let { events } = resolveRoundDetailed(a, b, seqRng([0, 0.5, 0.5, 0.5]));
  // 甲打乙：70 < 225 被完全格挡并反弹；乙只是格挡不出手
  assert.equal(events.length, 2);
  assert.deepEqual(events[0], {
    type: 'attack', actor: 0, target: 1, damage: 70, crit: false, outcome: 'fullBlock', reflect: 70,
  });
  assert.deepEqual(events[1], { type: 'block', actor: 1 });

  // 不格挡 + 暴击
  a = make('甲', 1200, 100);
  b = make('乙', 1200, 100);
  a.currentAction = 'attack';
  b.currentAction = 'pray';
  ({ events } = resolveRoundDetailed(a, b, seqRng([0.99, 0.05])));
  // 甲打乙：100 暴击 → 200 命中；乙祈福被打断
  assert.equal(events[0].type, 'attack');
  assert.equal(events[0].outcome, 'hit');
  assert.equal(events[0].crit, true);
  assert.equal(events[0].damage, 200);
  assert.deepEqual(events[1], { type: 'pray', actor: 1, success: false });

  // 格挡被击穿
  a = make('甲', 1200, 200);
  b = make('乙', 1200, 100);
  a.currentAction = 'attack';
  b.currentAction = 'block';
  ({ events } = resolveRoundDetailed(a, b, seqRng([0.9, 0.1])));
  assert.equal(events[0].outcome, 'pierce');
  assert.equal(events[0].damage, 394);
  assert.equal(events[0].block, 225);
  assert.equal(events[0].effective, 169);
  assert.deepEqual(events[1], { type: 'block', actor: 1 });
});

test('事件：技能 / 治疗 / 祈福 / 格挡 / 恢复 都有对应事件', () => {
  // 甲火球术打乙格挡（技能无视格挡）；乙站桩格挡
  let a = make('甲', 1200, 100, '火球术');
  let b = make('乙', 1200, 100, '冰爆');
  a.currentAction = 'skill';
  b.currentAction = 'block';
  let { events } = resolveRoundDetailed(a, b, seqRng([]));
  assert.deepEqual(events[0], { type: 'skill', actor: 0, target: 1, skill: '火球术', damage: 130 });
  assert.deepEqual(events[1], { type: 'block', actor: 1 });

  // 甲沐浴神光治疗自己；乙恢复（技能也算「被技能命中」，恢复被打断）
  a = make('甲', 900, 100, '沐浴神光');
  b = make('乙', 800, 100, '火球术');
  a.currentAction = 'skill';
  b.currentAction = 'heal';
  ({ events } = resolveRoundDetailed(a, b, seqRng([])));
  assert.deepEqual(events[0], { type: 'skill', actor: 0, target: 0, skill: '沐浴神光', damage: 0, heal: 250 });
  assert.deepEqual(events[1], { type: 'heal', actor: 1, success: false });

  // 甲祈福、乙恢复（互不攻击 → 都成功）
  a = make('甲', 900, 100);
  b = make('乙', 800, 100);
  a.currentAction = 'pray';
  b.currentAction = 'heal';
  ({ events } = resolveRoundDetailed(a, b, seqRng([])));
  assert.deepEqual(events[0], { type: 'pray', actor: 0, success: true, attack: 20, gold: 100 });
  assert.deepEqual(events[1], { type: 'heal', actor: 1, success: true, value: 250 });

  // 乙恢复被甲攻击打断
  a = make('甲', 1200, 100, '冰爆');
  b = make('乙', 800, 100);
  a.currentAction = 'attack';
  b.currentAction = 'heal';
  ({ events } = resolveRoundDetailed(a, b, seqRng([0.5, 0.9])));
  assert.equal(events[0].type, 'attack');
  assert.deepEqual(events[1], { type: 'heal', actor: 1, success: false });
});

test('resolveRound 仍返回文本数组（旧接口不变）', () => {
  const a = make('甲', 1200, 100, '冰爆');
  const b = make('乙', 1200, 100, '火球术');
  a.currentAction = 'attack';
  b.currentAction = 'attack';
  const lines = resolveRound(a, b, seqRng([0.5, 0.9, 0.5, 0.9]));
  assert.ok(Array.isArray(lines));
  assert.equal(lines.length, 2);
  assert.ok(lines.every((l) => typeof l === 'string'));
});
