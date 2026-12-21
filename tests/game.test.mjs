// tests/game.test.mjs - 规则引擎单元测试
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  Fighter, HERO_POOL, SKILL_LIST, EQUIPMENT_POOL, createFighter,
  resolveRound, resolveRoundDetailed, judgeRound, MAX_ROUNDS,
  TRAIT_PARAMS, BASE_BLOCK,
} from '../game.mjs';

/** 构造一个按固定序列返回的随机源；耗尽后返回 fallback */
function seqRng(values, fallback = 0.99) {
  let i = 0;
  return () => (i < values.length ? values[i++] : fallback);
}

function make(name, hp, atk, skillName = '火球术', trait = null) {
  const s = SKILL_LIST.find((x) => x.name === skillName);
  return new Fighter(name, hp, atk, s, trait);
}

test('普攻区间：ceil(0.8×攻击) ~ 攻击，20% 暴击 ×1.5', () => {
  // 甲 100 攻：下限 80；randInt 取 0 → 80，暴击 0.5 不暴击
  let a = make('甲', 1200, 100);
  let b = make('乙', 1200, 100);
  a.currentAction = 'attack';
  b.currentAction = 'pray';
  let lines = resolveRound(a, b, seqRng([0, 0.5]));
  assert.equal(b.health, 1200 - 80, '下限 80');
  assert.equal(b.attackPower, 100, '祈福被打断');
  assert.ok(lines.some((l) => l.includes('祈福被打断')));

  // randInt 取 0.5 → 90，暴击 0.05 → 135
  a = make('甲', 1200, 100);
  b = make('乙', 1200, 100);
  a.currentAction = 'attack';
  b.currentAction = 'pray';
  lines = resolveRound(a, b, seqRng([0.5, 0.05]));
  assert.equal(b.health, 1200 - 135, '90 × 1.5 = 135');
  assert.ok(lines.some((l) => l.includes('暴击')));

  // randInt 取 0.99 → 100，不暴击 → 100
  a = make('甲', 1200, 100);
  b = make('乙', 1200, 100);
  a.currentAction = 'attack';
  b.currentAction = 'pray';
  resolveRound(a, b, seqRng([0.99, 0.9]));
  assert.equal(b.health, 1100);
});

test('格挡：成功格挡后格挡者造成一次普攻（不再反弹）', () => {
  const a = make('甲', 1200, 100);
  const b = make('乙', 1200, 100);
  a.currentAction = 'attack';
  b.currentAction = 'block';
  // 甲攻击：80 不暴击 → 80 < 225 完全格挡
  // 乙反击：80 不暴击 → 甲扣 80
  const lines = resolveRound(a, b, seqRng([0, 0.5, 0, 0.5]));
  assert.equal(b.health, 1200, '格挡者不掉血');
  assert.equal(a.health, 1200 - 80, '格挡者打出一记普攻');
  assert.ok(lines.some((l) => l.includes('完全格挡')));
  assert.ok(lines.some((l) => l.includes('格挡反击') && l.includes('80')));
  assert.ok(!lines.some((l) => l.includes('反弹')));
});

test('格挡文案：暴击被完全格挡时只展示攻击威力，实际伤害为 0', () => {
  const a = make('牧师', 1000, 100);
  const b = make('法师', 1000, 100);
  a.currentAction = 'attack';
  b.currentAction = 'block';
  // 攻击下限 80，rng=0.75 掷出 95，暴击后为 143；法师格挡 225，完全挡下
  const { lines, events } = resolveRoundDetailed(a, b, seqRng([0.75, 0.1, 0.5, 0.5]));
  assert.equal(events[0].outcome, 'fullBlock');
  assert.equal(events[0].damage, 143);
  assert.equal(events[0].crit, true);
  assert.equal(b.health, 1000, '完全格挡不扣血');
  assert.ok(lines.some((line) => line.includes('攻击威力 143 点') && line.includes('暴击')));
  assert.ok(lines.some((line) => line.includes('完全格挡，实际受到 0 点伤害')));
  assert.ok(!lines.some((line) => /造成 143 点伤害/.test(line)), '不应把格挡前威力写成已造成伤害');
});

test('格挡：伤害超过格挡值时只受超出部分', () => {
  const a = make('甲', 1200, 200);
  const b = make('乙', 1200, 100);
  a.currentAction = 'attack';
  b.currentAction = 'block';
  // 甲攻击：randInt 0.9 → 160+36=196，暴击 0.1<0.2 → 294；格挡 225 后 69
  const lines = resolveRound(a, b, seqRng([0.9, 0.1]));
  assert.equal(b.health, 1200 - 69);
  assert.equal(a.health, 1200, '击穿格挡不触发反击');
  assert.ok(lines.some((l) => l.includes('格挡了 225 点') && l.includes('69')));
});

test('格挡：伤害恰好等于格挡值时势均力敌，不溢出、不反击', () => {
  const a = make('甲', 1200, 281);
  const b = make('乙', 1200, 100);
  a.currentAction = 'attack';
  b.currentAction = 'block';
  const { lines, events } = resolveRoundDetailed(a, b, seqRng([0, 0.5]));
  assert.equal(b.health, 1200, '格挡者没有溢出伤害');
  assert.equal(a.health, 1200, '不会触发格挡反击');
  assert.equal(events[0].outcome, 'tie');
  assert.equal(events[0].damage, BASE_BLOCK);
  assert.equal(events[0].effective, 0);
  assert.ok(!events.some((ev) => ev.outcome === 'counter'));
  assert.ok(lines.some((line) => line.includes('势均力敌')));
});

test('祈福/恢复：没被打断时生效', () => {
  const a = make('甲', 1200, 100);
  const b = make('乙', 1200, 100);
  a.currentAction = 'pray';
  b.currentAction = 'heal';
  a.health = 900;
  b.health = 800;
  const lines = resolveRound(a, b, seqRng([0.2]));
  assert.equal(a.attackPower, 110, '祈福攻击分支 +10');
  assert.equal(a.gold, 1100, '祈福 金币+100');
  assert.equal(b.health, 1050, '恢复 +250');
  assert.ok(lines.some((l) => l.includes('祈福成功')));
  assert.ok(lines.some((l) => l.includes('恢复 250')));
});

test('祈福：生命分支直接增加 150 当前生命，不存在生命上限', () => {
  const a = make('甲', 1200, 100);
  const b = make('乙', 1200, 100);
  a.health = 700;
  a.currentAction = 'pray';
  b.currentAction = 'block';
  const { lines, events } = resolveRoundDetailed(a, b, seqRng([0.9]));
  assert.equal(a.gold, 1100, '祈福 金币+100');
  assert.equal(a.attackPower, 100, '生命分支不增加攻击');
  assert.equal(a.initialHealth, 1200, '初始生命不变');
  assert.equal(a.health, 850, '当前生命 +150');
  assert.equal(a.maxHealth, undefined, '不引入生命上限字段');
  assert.deepEqual(events[0], {
    type: 'pray', actor: 0, success: true, gold: 100, bonus: 'health', health: 150,
  });
  assert.ok(lines.some((l) => l.includes('生命 +150')));
});

test('打断规则：纯治疗技能不打断，普攻或伤害技能打断', () => {
  // 乙使用沐浴神光（纯治疗）时，甲的祈福仍成功
  let a = make('甲', 1200, 100);
  let b = make('乙', 900, 100, '沐浴神光');
  b.health = 600;
  a.currentAction = 'pray';
  b.currentAction = 'skill';
  let { events } = resolveRoundDetailed(a, b, seqRng([0.1]));
  assert.deepEqual(events[0], {
    type: 'pray', actor: 0, success: true, gold: 100, bonus: 'attack', attack: 10,
  });
  assert.deepEqual(events[1], {
    type: 'skill', actor: 1, target: 1, skill: '沐浴神光', damage: 0, heal: 220, superEffective: false,
  });
  assert.equal(a.gold, 1100);
  assert.equal(a.attackPower, 110);

  // 甲使用沐浴神光时，乙的恢复也不被打断
  a = make('甲', 900, 100, '沐浴神光');
  a.health = 600;
  b = make('乙', 800, 100);
  b.health = 500;
  a.currentAction = 'skill';
  b.currentAction = 'heal';
  ({ events } = resolveRoundDetailed(a, b, seqRng([])));
  assert.deepEqual(events[0], {
    type: 'skill', actor: 0, target: 0, skill: '沐浴神光', damage: 0, heal: 220, superEffective: false,
  });
  assert.deepEqual(events[1], { type: 'heal', actor: 1, success: true, value: 250 });
  assert.equal(b.health, 750);

  // 伤害技能仍会打断祈福
  a = make('甲', 900, 100, '火球术');
  b = make('乙', 1200, 100);
  a.currentAction = 'skill';
  b.currentAction = 'pray';
  ({ events } = resolveRoundDetailed(a, b, seqRng([])));
  assert.equal(events[0].type, 'skill');
  assert.equal(events[0].damage, 160);
  assert.deepEqual(events[1], { type: 'pray', actor: 1, success: false });
  assert.equal(b.attackPower, 100);
  assert.equal(b.gold, 1000);
});

test('恢复与治疗可超过初始生命；技能伤害无视格挡且冷却递增', () => {
  const a = make('甲', 1200, 100, '火球术'); // 伤害160 冷却2
  const b = make('乙', 1200, 100, '沐浴神光'); // 治疗220 冷却3
  a.health = 900;
  a.currentAction = 'skill';
  b.currentAction = 'block';
  let lines = resolveRound(a, b, seqRng([]));
  assert.equal(b.health, 1200 - 160, '火球术 160 无视格挡');
  assert.equal(a.coolDown, 1, '火球术冷却2，回合末 -1 → 1');
  assert.equal(a.num, 1);
  assert.ok(lines.some((l) => l.includes('火球术')));

  // 第二回合：乙使用沐浴神光，从 1040 直接回复 220 → 1260，超过初始生命
  a.currentAction = 'block';
  b.currentAction = 'skill';
  lines = resolveRound(a, b, seqRng([]));
  assert.equal(a.coolDown, 0, '过一回合冷却归零');
  assert.equal(b.health, 1260, '治疗不封顶');
  assert.ok(lines.some((l) => l.includes('回复 220')));
  assert.equal(b.coolDown, 2, '沐浴神光冷却3，回合末 -1 → 2');
  assert.equal(b.num, 1);
});

test('技能冷却逐次 +1', () => {
  const a = make('甲', 5000, 100, '冰爆'); // 冷却1
  const b = make('乙', 5000, 100);
  const cd = [];
  for (let i = 0; i < 2; i++) {
    // 让冷却先归零再放
    while (a.coolDown > 0) {
      a.currentAction = 'block';
      b.currentAction = 'block';
      resolveRound(a, b, seqRng([]));
    }
    a.currentAction = 'skill';
    b.currentAction = 'block';
    resolveRound(a, b, seqRng([]));
    cd.push(a.coolDown);
  }
  // 冰爆 cd=1：第一次 1+0-1=0；第二次 1+1-1=1
  assert.deepEqual(cd, [0, 1]);
  assert.equal(a.num, 2);
});

test('技能冷却上限 5 回合：达到上限后不再增加', () => {
  const a = make('甲', 5000, 100, '毁灭斩'); // 冷却 5
  const b = make('乙', 5000, 100);
  const cd = [];
  for (let i = 0; i < 8; i++) {
    while (a.coolDown > 0) {
      a.currentAction = 'block';
      b.currentAction = 'block';
      resolveRound(a, b, seqRng([]));
    }
    a.currentAction = 'skill';
    b.currentAction = 'block';
    resolveRound(a, b, seqRng([]));
    cd.push(a.coolDown);
  }
  // 毁灭斩 cd=5：施放后冷却 = min(上限 5, 5+已用次数)，回合末 -1 → 恒为 4
  assert.deepEqual(cd, [4, 4, 4, 4, 4, 4, 4, 4]);
  assert.equal(a.num, 8, '技能使用次数照常累计');
  assert.ok(a.coolDown <= 5, '冷却不会超过上限');

  // 冷却取值上限本身
  const capped = make('丙', 5000, 100, '毁灭斩');
  for (let i = 0; i < 12; i++) {
    capped.currentAction = 'skill';
    b.currentAction = 'block';
    resolveRound(capped, b, seqRng([]));
    assert.ok(capped.coolDown <= 5, `第 ${i + 1} 次施放后冷却 ${capped.coolDown} 不超过 8`);
    capped.currentAction = 'block';
    resolveRound(capped, b, seqRng([]));
  }
});

test('装备购买：方案 B 价格、不限购、加属性并扣金币', () => {
  const f = createFighter(0, 0); // 圣骑士 1200/80
  const atk0 = f.attackPower;
  const hp0 = f.health;
  f.gold = 300;
  const price = EQUIPMENT_POOL[0].price; // 匕首 120
  let r = f.buy(0);
  assert.equal(r.ok, true);
  assert.equal(f.gold, 300 - price);
  assert.equal(f.attackPower, atk0 + 10);
  r = f.buy(0);
  assert.equal(r.ok, true, '同一种装备可以重复购买');
  assert.equal(f.gold, 300 - price * 2);
  assert.equal(f.attackPower, atk0 + 20);
  r = f.buy(0);
  assert.equal(r.ok, false, '金币不足');
  assert.equal(r.error, '金币不足');

  // 血装：直接把生命值加到当前生命，不产生生命上限
  f.gold = 100;
  r = f.buy(1); // 布甲 +120 生命 / 100 金
  assert.equal(r.ok, true);
  assert.equal(f.initialHealth, hp0);
  assert.equal(f.health, hp0 + 120);
  assert.equal(r.item.name, '布甲');

  assert.equal(f.buy(999).ok, false);

  // 方案 B 数值核对
  const byName = Object.fromEntries(EQUIPMENT_POOL.map((e) => [e.name, e]));
  assert.deepEqual([byName['匕首'].attack_bonus, byName['匕首'].price], [10, 120]);
  assert.deepEqual([byName['长剑'].attack_bonus, byName['长剑'].price], [26, 300]);
  assert.deepEqual([byName['巨斧'].attack_bonus, byName['巨斧'].price], [58, 560]);
  assert.deepEqual([byName['命运圣剑'].attack_bonus, byName['命运圣剑'].price], [75, 700]);
  assert.deepEqual([byName['布甲'].health_bonus, byName['布甲'].price], [120, 100]);
  assert.deepEqual([byName['铁甲'].health_bonus, byName['铁甲'].price], [600, 440]);
  assert.deepEqual([byName['板甲'].health_bonus, byName['板甲'].price], [1200, 800]);
  assert.deepEqual([byName['泰坦之心'].health_bonus, byName['泰坦之心'].price], [2400, 1100]);
  assert.deepEqual([byName['荆棘护盾'].attack_bonus, byName['荆棘护盾'].health_bonus, byName['荆棘护盾'].price], [80, 1600, 1100]);
});

test('巨斧 560 + 铁甲 440 正好可用初始 1000 金搭配成攻防组合', () => {
  const f = createFighter(0, 0);
  const axeIndex = EQUIPMENT_POOL.findIndex((item) => item.name === '巨斧');
  const ironIndex = EQUIPMENT_POOL.findIndex((item) => item.name === '铁甲');
  assert.equal(f.buy(axeIndex).ok, true);
  assert.equal(f.buy(ironIndex).ok, true);
  assert.equal(f.gold, 0);
  assert.equal(f.attackPower, 85 + 58);
  assert.equal(f.health, 1200 + 600);
});

test('命运圣剑：刺客单剑或剑加一把匕首都不会靠 95% 攻击锚点击穿普通格挡', () => {
  const swordIndex = EQUIPMENT_POOL.findIndex((item) => item.name === '命运圣剑');
  const assassin = createFighter(5, 0);
  assassin.gold = EQUIPMENT_POOL[swordIndex].price;
  assert.equal(assassin.buy(swordIndex).ok, true);
  assert.equal(assassin.getAttack(), 215);
  assert.ok(assassin.getAttack() * 0.95 < BASE_BLOCK);

  assassin.gold = EQUIPMENT_POOL[0].price;
  assert.equal(assassin.buy(0).ok, true);
  assert.equal(assassin.getAttack(), 226);
  assert.ok(assassin.getAttack() * 0.95 < BASE_BLOCK);
});

test('装备不限购：初始 1000 金可买多件低阶装备', () => {
  const f = createFighter(2, 0); // 法师
  f.gold = 1000;
  const buys = Array.from({ length: 9 }, () => f.buy(0)).filter((r) => r.ok).length; // 匕首 120 ×8 = 960，第 9 件金币不足
  assert.equal(buys, 8);
  assert.equal(f.gold, 40);
  assert.equal(f.attackPower, 120 + 80);
});

test('胜负判定：击杀 / 同归于尽 / 30 回合按血量百分比 / 平局', () => {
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

  // 30 回合按剩余血量百分比：甲 400/1000 = 40%，乙 700/2000 = 35%，甲胜
  const c = make('甲', 1000, 100);
  const d = make('乙', 2000, 100);
  c.health = 400;
  d.health = 700;
  assert.equal(judgeRound(c, d, MAX_ROUNDS - 1), null);
  v = judgeRound(c, d, MAX_ROUNDS);
  assert.deepEqual([v.type, v.winner], ['win', 'a']);
  assert.match(v.reason, /血量比例/);

  // 百分比相同 → 平局
  c.health = 400; // 40%
  d.health = 800; // 40%
  v = judgeRound(c, d, MAX_ROUNDS);
  assert.equal(v.type, 'draw');

  // 当前生命可以超过初始生命，比例仍按初始生命计算
  c.health = 1200; // 1200 / 1000 = 120%
  d.health = 2000; // 2000 / 2000 = 100%
  v = judgeRound(c, d, MAX_ROUNDS);
  assert.deepEqual([v.type, v.winner], ['win', 'a']);

  // 双方英雄同名时，传入座位称呼（玩家名/模型型号 + 英雄名）避免播报歧义
  const x = make('狂战士', 1000, 100);
  const y = make('狂战士', 1000, 100);
  x.health = 600;
  y.health = 500;
  v = judgeRound(x, y, MAX_ROUNDS, ['jevon（狂战士）', 'research-v3-u360（狂战士）']);
  assert.deepEqual([v.type, v.winner], ['win', 'a']);
  assert.equal(v.reason, `${MAX_ROUNDS} 回合结束，jevon（狂战士） 以血量比例优势获胜`);
  x.health = 0;
  v = judgeRound(x, y, 5, ['jevon（狂战士）', 'research-v3-u360（狂战士）']);
  assert.deepEqual([v.type, v.winner], ['win', 'b']);
  assert.equal(v.reason, 'research-v3-u360（狂战士） 击败了 jevon（狂战士）');
  assert.equal(judgeRound(x, y, 5).reason, '狂战士 击败了 狂战士', '未传 labels 时保持旧文案');
});

test('createFighter 校验下标与基础数据', () => {
  assert.throws(() => createFighter(99, 0), /英雄编号无效/);
  assert.throws(() => createFighter(0, -1), /技能编号无效/);
  const f = createFighter(2, 5);
  assert.equal(f.name, '法师');
  assert.equal(f.skill.name, '沐浴神光');
  assert.equal(f.skill.heal, 220);
  assert.equal(f.gold, 1000);
  assert.equal(f.trait, 'arcane');
  // 七位英雄与特性 ID
  assert.deepEqual(HERO_POOL.map((h) => h.trait), ['guard', 'graze', 'arcane', 'frenzy', 'grace', 'deadly', 'ironwall']);
  assert.deepEqual(SKILL_LIST.map((s) => s.damage), [160, 160, 200, 120, 180, 0]);
});

// ───────── 英雄特性（成长型） ─────────

test('刺客「致命」：攻击力 ×1.1（基础、装备、祈福都乘）', () => {
  const f = createFighter(5, 0); // 刺客 950/120
  assert.equal(f.getAttack(), 132);
  assert.equal(f.toView().attack_power, 132);
  f.buy(0); // 匕首 +10 → 130 ×1.1 = 143
  assert.equal(f.getAttack(), 143);
  f.currentAction = 'pray';
  const dummy = make('木', 5000, 10);
  dummy.currentAction = 'block';
  resolveRound(f, dummy, seqRng([0.2]));
  // 祈福 +10 → 140 ×1.1 = 154
  assert.equal(f.getAttack(), 154);
});

test('战士「铁壁」：格挡值 245 起，每次完全格挡 +10，最多 3 层（最高 275）', () => {
  const w = createFighter(6, 0); // 战士 1300/80
  assert.equal(w.getBlockValue(), 245);
  const a = make('甲', 100000, 50); // 伤害 40~50，暴击最多 75，必定被 245 完全格挡
  for (let i = 0; i < 5; i++) {
    a.currentAction = 'attack';
    w.currentAction = 'block';
    // 甲攻击：40 不暴击 → 完全格挡；战士反击：64 不暴击（0.8×80=64）
    const { lines } = resolveRoundDetailed(a, w, seqRng([0, 0.5, 0, 0.5]));
    if (i === 0) {
      assert.ok(lines.some((l) => l.includes('铁壁') && l.includes('255')));
    }
  }
  assert.equal(TRAIT_PARAMS.ironwall.maxStacks, 3);
  assert.equal(w.traitStacks, TRAIT_PARAMS.ironwall.maxStacks, '叠满 3 层');
  assert.equal(w.getBlockValue(), 275, '格挡值封顶 275');
  assert.ok(w.toView().trait.note.includes('275'));
  assert.equal(w.toView().trait.max_stacks, 3);
});

test('圣骑士「守护」：每层固定减免 0.25，最多 4 层（1.25 → 1.0 免暴）', () => {
  const p = make('圣', 1200, 80, '火球术', 'guard');
  const a = make('甲', 1200, 100);
  const hit = () => {
    a.currentAction = 'attack';
    p.currentAction = 'pray'; // 被打断
    return resolveRoundDetailed(a, p, seqRng([0.99, 0.05])); // 100 攻 ×暴击
  };
  assert.equal(p.toView().trait.note, '受暴击降为1.25');
  // 第 1 次：×1.25 → 125
  let r = hit();
  assert.equal(p.health, 1200 - 125);
  assert.equal(p.traitStacks, 1);
  assert.equal(p.toView().trait.note, '庇佑待发：下一次行动必定效果超群 · 免疫暴击');
  assert.equal(p.toView().trait.blessed, true);
  assert.ok(r.lines.some((l) => l.includes('×1.25') && l.includes('守护削弱')));
  assert.equal(r.events[0].crit, true);
  // 第 2 次：累计减免 0.50 → ×1.0 免暴 → 100
  r = hit();
  assert.equal(p.health, 1200 - 125 - 100);
  assert.equal(p.traitStacks, 2);
  assert.ok(r.lines.some((l) => l.includes('守护免疫暴击')));
  assert.equal(r.events[0].crit, false);
  assert.equal(r.events[0].critMult, 1);
  // 第 3、4 次继续按每层 0.25 叠到上限；第 5 次不再增加层数
  r = hit();
  assert.equal(p.health, 1200 - 125 - 100 - 100);
  assert.equal(p.traitStacks, 3);
  r = hit();
  assert.equal(p.health, 1200 - 125 - 100 - 100 - 100);
  assert.equal(p.traitStacks, TRAIT_PARAMS.guard.maxStacks);
  assert.equal(p.traitStacks, 4);
  r = hit();
  assert.equal(p.traitStacks, 4, '满层后不再增加守护层数');
  assert.equal(r.events[0].crit, false);
  assert.equal(r.events[0].damage, 100);
});

test('圣骑士「庇佑」：下一次普攻必定「效果超群」×1.5，可与暴击叠加（×1.5 ×1.5）', () => {
  const p = make('圣', 1200, 80, '火球术', 'guard');
  const a = make('甲', 1200, 100);

  a.currentAction = 'attack';
  p.currentAction = 'pray';
  resolveRoundDetailed(a, p, seqRng([0.99, 0.05]));
  assert.equal(p.guardBlessed, true);

  // 下一回合普攻不暴击（0.99）：64 × 1.5 = 96
  a.health = 1200;
  p.currentAction = 'attack';
  a.currentAction = 'pray';
  let r = resolveRoundDetailed(p, a, seqRng([0, 0.99]));
  assert.equal(p.guardBlessed, false, '普攻后消耗庇佑');
  assert.equal(r.events[0].crit, false);
  assert.equal(r.events[0].superEffective, true);
  assert.equal(a.health, 1200 - 96, '80 攻取 64 伤害后按效果超群 ×1.5');
  assert.ok(r.lines.some((line) => line.includes('效果超群') && line.includes('×1.5')));

  // 再次获得庇佑后普攻暴击（0.05）：64 × 1.5 × 1.5 = 144
  p.guardBlessed = true;
  a.health = 1200;
  p.currentAction = 'attack';
  a.currentAction = 'pray';
  r = resolveRoundDetailed(p, a, seqRng([0, 0.05]));
  assert.equal(p.guardBlessed, false);
  assert.equal(r.events[0].crit, true);
  assert.equal(r.events[0].superEffective, true);
  assert.equal(a.health, 1200 - 144, '64 × 1.5（暴击）× 1.5（效果超群）= 144');
  assert.ok(r.lines.some((line) => line.includes('暴击') && line.includes('效果超群')));
});

test('圣骑士「庇佑」：同回合新获得的庇佑不强化已经选定的攻击，可强化格挡反击', () => {
  const p = make('圣', 1200, 80, '火球术', 'guard');
  const a = make('甲', 1200, 100);

  // 座位 0 的甲先命中圣骑士，座位 1 的圣骑士本回合也选择了攻击。
  a.currentAction = 'attack';
  p.currentAction = 'attack';
  let r = resolveRoundDetailed(a, p, seqRng([0, 0.05, 0, 0.99]));
  assert.equal(r.events[0].crit, true);
  assert.equal(r.events[1].crit, false, '同回合刚获得的庇佑不能倒过来强化本次攻击');
  assert.equal(r.events[1].superEffective, undefined, '同回合新获得的庇佑不强化已选攻击');
  assert.equal(a.health, 1200 - 64, '圣骑士本次攻击只是普通伤害 64');
  assert.equal(p.guardBlessed, true, '庇佑保留到后续回合');

  // 下一回合选择格挡并反击，庇佑作用于反击：64 × 1.5 = 96
  p.currentAction = 'block';
  a.currentAction = 'attack';
  a.health = 1200;
  r = resolveRoundDetailed(p, a, seqRng([0, 0.99, 0, 0.99]));
  const counter = r.events.find((event) => event.outcome === 'counter');
  assert.equal(counter.crit, false);
  assert.equal(counter.superEffective, true);
  assert.equal(a.health, 1200 - 96, '格挡反击 64 × 1.5 = 96');
  assert.equal(p.guardBlessed, false);
});

test('圣骑士「庇佑」：伤害技能、治疗技能、恢复、祈福都必定「效果超群」并消耗', () => {
  // 伤害技能：火球术 160 × 1.5 = 240
  let p = make('圣', 1200, 85, '火球术', 'guard');
  let a = make('甲', 1200, 100);
  p.guardBlessed = true;
  p.currentAction = 'skill';
  a.currentAction = 'block';
  let r = resolveRoundDetailed(p, a, seqRng([]));
  assert.equal(p.guardBlessed, false, '伤害技能消耗庇佑');
  assert.equal(r.events[0].superEffective, true);
  assert.equal(r.events[0].damage, 240, '160 × 1.5 = 240');
  assert.equal(a.health, 1200 - 240);
  assert.ok(r.lines.some((l) => l.includes('效果超群')));

  // 治疗技能：沐浴神光 220 × 1.5 = 330
  p = make('圣', 1200, 85, '沐浴神光', 'guard');
  p.health = 600;
  p.guardBlessed = true;
  p.currentAction = 'skill';
  a = make('甲', 1200, 100);
  a.currentAction = 'block';
  r = resolveRoundDetailed(p, a, seqRng([]));
  assert.equal(p.guardBlessed, false, '治疗技能消耗庇佑');
  assert.equal(r.events[0].superEffective, true);
  assert.equal(r.events[0].heal, 330);
  assert.equal(p.health, 600 + 330);

  // 恢复：250 × 1.5 = 375
  p = make('圣', 1200, 85, '火球术', 'guard');
  p.health = 500;
  p.guardBlessed = true;
  p.currentAction = 'heal';
  a = make('甲', 1200, 100);
  a.currentAction = 'block';
  r = resolveRoundDetailed(p, a, seqRng([]));
  assert.equal(p.guardBlessed, false, '恢复消耗庇佑');
  assert.equal(r.events[0].superEffective, true);
  assert.equal(r.events[0].value, 375);
  assert.equal(p.health, 500 + 375);

  // 祈福（攻击分支）：金币 +150、攻击 +15
  p = make('圣', 1200, 85, '火球术', 'guard');
  p.guardBlessed = true;
  p.currentAction = 'pray';
  a = make('甲', 1200, 100);
  a.currentAction = 'block';
  r = resolveRoundDetailed(p, a, seqRng([0.1]));
  assert.equal(p.guardBlessed, false, '祈福消耗庇佑');
  assert.equal(p.gold, 1000 + 150);
  assert.equal(p.attackPower, 85 + 15);
  assert.equal(r.events[0].superEffective, true);
  assert.equal(r.events[0].gold, 150);
  assert.ok(r.lines.some((l) => l.includes('金币 +150') && l.includes('攻击 +15') && l.includes('效果超群')));

  // 祈福（生命分支）：金币 +150、生命 +225
  p = make('圣', 1200, 85, '火球术', 'guard');
  p.health = 700;
  p.guardBlessed = true;
  p.currentAction = 'pray';
  a = make('甲', 1200, 100);
  a.currentAction = 'block';
  r = resolveRoundDetailed(p, a, seqRng([0.9]));
  assert.equal(p.guardBlessed, false);
  assert.equal(p.gold, 1000 + 150);
  assert.equal(p.health, 700 + 225);
  assert.equal(r.events[0].superEffective, true);
  assert.equal(r.events[0].health, 225);
  assert.ok(r.lines.some((l) => l.includes('金币 +150') && l.includes('生命 +225') && l.includes('效果超群')));
});

test('圣骑士「庇佑」：被打断的恢复不消耗庇佑，未消耗的庇佑保留到之后的行动', () => {
  const p = make('圣', 1200, 85, '火球术', 'guard');
  const a = make('甲', 1200, 100);
  p.guardBlessed = true;
  p.currentAction = 'heal';
  a.currentAction = 'attack';
  // 甲先命中（不暴击，80 伤害）→ 恢复被打断
  let r = resolveRoundDetailed(a, p, seqRng([0, 0.99, 0, 0.99]));
  assert.equal(r.events.find((e) => e.type === 'heal').success, false);
  assert.equal(p.guardBlessed, true, '被打断的恢复不消耗庇佑');

  // 下一回合：对手攻击威力高于格挡值，格挡被击穿且没有格挡反击 → 庇佑继续保留
  const strong = make('强', 1200, 300);
  p.currentAction = 'block';
  strong.currentAction = 'attack';
  r = resolveRoundDetailed(p, strong, seqRng([0.5, 0.99]));
  assert.ok(r.events.some((e) => e.outcome === 'pierce'));
  assert.ok(!r.events.some((e) => e.outcome === 'counter'));
  assert.equal(p.guardBlessed, true, '没有触发反击就没有消耗庇佑');

  // 再下一回合攻击：庇佑仍生效，85 攻取 68 伤害 × 1.5 = 102
  strong.health = 1200;
  p.currentAction = 'attack';
  strong.currentAction = 'pray';
  r = resolveRoundDetailed(p, strong, seqRng([0, 0.99]));
  assert.equal(p.guardBlessed, false);
  assert.equal(r.events[0].superEffective, true);
  assert.equal(r.events[0].damage, 102);
  assert.equal(strong.health, 1200 - 102);
});

test('圣骑士「守护」面对满层狂战士：2.3 − 1.0 = 1.3，而不是降到 1.0', () => {
  const berserker = make('狂', 1100, 100, '火球术', 'frenzy');
  const paladin = make('圣', 1200, 85, '火球术', 'guard');
  berserker.healthLost = berserker.initialHealth * 2;
  paladin.traitStacks = TRAIT_PARAMS.guard.maxStacks;
  const profile = berserker.getCritProfile();
  assert.ok(Math.abs(profile.chance - 0.7) < 1e-12);
  assert.equal(profile.mult, 2.3);

  berserker.currentAction = 'attack';
  paladin.currentAction = 'pray';
  const r = resolveRoundDetailed(berserker, paladin, seqRng([0, 0.05]));
  assert.equal(r.events[0].crit, true);
  assert.ok(Math.abs(r.events[0].critMult - 1.3) < 1e-9);
  assert.equal(r.events[0].damage, 104);
  assert.equal(paladin.health, 1200 - 104);
  assert.ok(r.lines.some((line) => line.includes('×1.3') && line.includes('守护削弱')));
});

test('游侠「穿隙」：对手选择格挡即触发，造成溢出 + 穿透伤害', () => {
  const rg = make('游', 1000, 100, '火球术', 'graze');
  const b = make('盾', 1200, 100);
  rg.currentAction = 'attack';
  b.currentAction = 'block';
  // 80 < 225：完全格挡并反击，但穿隙仍按被挡下的 80 点计算穿透伤害
  let { events, lines } = resolveRoundDetailed(rg, b, seqRng([0, 0.5, 0, 0.5]));
  assert.equal(b.health, 1200 - 16);
  assert.equal(rg.health, 1000 - 80, '格挡者仍可打出格挡反击');
  assert.equal(rg.traitStacks, 1, '完全格挡也触发穿隙');
  assert.equal(rg.getAttack(), 103);
  assert.equal(events[0].outcome, 'graze');
  assert.equal(events[0].fullBlock, true);
  assert.equal(events[0].blocked, 80);
  assert.equal(events[0].overflow, 0);
  assert.equal(events[0].penetrated, 16);
  assert.equal(events[0].effective, 16);
  assert.equal(events[1].outcome, 'counter');
  assert.equal(events[1].damage, 80);
  assert.ok(lines.some((l) => l.includes('穿隙') && l.includes('16')));

  // 240 > 225：溢出 15 + round(225×20%) = 15 + 45 = 60
  const high = make('游', 1000, 300, '火球术', 'graze');
  const target = make('盾', 1200, 100);
  high.currentAction = 'attack';
  target.currentAction = 'block';
  let result = resolveRoundDetailed(high, target, seqRng([0, 0.5]));
  assert.equal(target.health, 1200 - 60);
  assert.equal(high.traitStacks, 1);
  assert.equal(result.events[0].outcome, 'graze');
  assert.equal(result.events[0].blocked, 225);
  assert.equal(result.events[0].overflow, 15);
  assert.equal(result.events[0].penetrated, 45);
  assert.equal(result.events[0].effective, 60);
  assert.equal(result.events[0].grazeGrowth.increased, true);
  assert.equal(result.events[0].grazeGrowth.afterStacks, 1);
  assert.equal(result.events[0].grazeGrowth.afterPct, 23);
  assert.equal(result.events[0].grazeGrowth.attackGain, 3);
  assert.equal(result.events[0].grazeGrowth.afterAttack, 303);
  assert.equal(high.getAttack(), 303, '触发一次后攻击力 +3');
  assert.equal(high.getGrazePenetrationPct(), 23, '穿透率 20% → 23%');
  assert.ok(!result.events.some((ev) => ev.outcome === 'counter'), '击穿格挡后不反击');
  assert.ok(result.lines.some((l) => l.includes('穿隙') && l.includes('60')));
  assert.ok(result.lines.some((l) => l.includes('攻击力 +3') && l.includes('20% → 23%')));

  // 攻击力已 +3 为 303：最小伤害 243；溢出 18 + round(225×23%) = 18 + 52 = 70
  high.currentAction = 'attack';
  target.currentAction = 'block';
  result = resolveRoundDetailed(high, target, seqRng([0, 0.5]));
  assert.equal(target.health, 1200 - 60 - 70);
  assert.equal(high.traitStacks, 2);
  assert.equal(high.getAttack(), 306);
  assert.equal(high.getGrazePenetrationPct(), 26);
  assert.equal(result.events[0].penetrated, 52);
  assert.equal(result.events[0].effective, 70);

  // 战士完全格挡：穿隙照常触发，同时铁壁 +1 层并正常反击
  const rg2 = make('游', 1000, 100, '火球术', 'graze');
  const wall = make('战', 1300, 70, '火球术', 'ironwall');
  rg2.currentAction = 'attack';
  wall.currentAction = 'block';
  const wallRound = resolveRoundDetailed(rg2, wall, seqRng([0, 0.5, 0, 0.5]));
  assert.equal(wall.health, 1300 - 16);
  assert.equal(wall.traitStacks, 1, '完全格挡触发铁壁成长');
  assert.equal(wall.getBlockValue(), 255);
  assert.equal(rg2.health, 1000 - 64, '战士格挡反击造成 70×80%=56，铁壁 1 层再 ×1.15 = 64');
  assert.equal(rg2.traitStacks, 1, '游侠在被完全格挡时也叠穿隙');
  assert.ok(wallRound.lines.some((l) => l.includes('铁壁') && l.includes('255')));

  // 威力击穿铁壁时触发穿隙，但不算是完全格挡：铁壁不叠层也不反击
  const strong = make('游', 1000, 320, '火球术', 'graze');
  const wall2 = make('战', 1300, 70, '火球术', 'ironwall');
  strong.currentAction = 'attack';
  wall2.currentAction = 'block';
  const wallPierce = resolveRoundDetailed(strong, wall2, seqRng([0, 0.5]));
  assert.equal(wallPierce.events[0].outcome, 'graze');
  assert.equal(wall2.traitStacks, 0);
  assert.equal(strong.traitStacks, 1);
  assert.ok(!wallPierce.events.some((ev) => ev.outcome === 'counter'));
});

test('战报：同名英雄用玩家称呼区分，穿隙触发明确写出叠层', () => {
  const a = make('游侠', 1000, 300, '火球术', 'graze');
  const b = make('游侠', 1200, 100);
  a.currentAction = 'attack';
  b.currentAction = 'block';
  const { lines, events } = resolveRoundDetailed(
    a,
    b,
    seqRng([0, 0.5]),
    ['甲（游侠）', '乙（游侠）'],
  );
  assert.ok(lines.some((l) => l.includes('甲（游侠） 攻击 乙（游侠）')));
  assert.ok(lines.some((l) => l.includes('乙（游侠） 的格挡值为 225') && l.includes('甲（游侠） 的「穿隙」')));
  assert.ok(lines.some((l) => l.includes('叠至 1/6 层，攻击力 +3，后续穿透率 20% → 23%')));
  assert.equal(events[0].grazeGrowth.beforeStacks, 0);
  assert.equal(events[0].grazeGrowth.afterStacks, 1);
  assert.equal(a.getAttack(), 303);
});

test('游侠「穿隙」：未被格挡不触发也不叠层；层数上限 6，最高穿透 38%', () => {
  // 命中未格挡目标：正常伤害，不触发穿隙、不叠层、不加攻
  const rg = make('游', 1000, 100, '火球术', 'graze');
  const target = make('靶', 1200, 100);
  rg.currentAction = 'attack';
  target.currentAction = 'pray';
  resolveRound(rg, target, seqRng([0, 0.5]));
  assert.equal(target.health, 1200 - 80);
  assert.equal(rg.traitStacks, 0, '攻击没有被格挡时不触发穿隙');
  assert.equal(rg.getGrazePenetrationPct(), 20);
  assert.equal(rg.getAttack(), 100);
  assert.equal(rg.toView().trait.note, '穿透 20% · 攻击 +0');

  // 游侠作为格挡者打出格挡反击，属于未被格挡的攻击，也不叠层
  const blockingRanger = make('游', 1000, 100, '火球术', 'graze');
  const attacker = make('攻', 1200, 100);
  blockingRanger.currentAction = 'block';
  attacker.currentAction = 'attack';
  const counter = resolveRoundDetailed(blockingRanger, attacker, seqRng([0, 0.5, 0, 0.5]));
  assert.ok(counter.events.some((ev) => ev.outcome === 'counter'));
  assert.equal(blockingRanger.traitStacks, 0, '格挡反击本身不触发穿隙');

  // 只有被格挡触发才叠层，最多 6 层；此时穿透 38%
  const high = make('游', 1000, 300, '火球术', 'graze');
  const wall = make('盾', 100000, 10);
  for (let i = 0; i < 12; i++) {
    high.currentAction = 'attack';
    wall.currentAction = 'block';
    resolveRoundDetailed(high, wall, seqRng([0, 0.5]));
  }
  assert.equal(high.traitStacks, TRAIT_PARAMS.graze.maxStacks);
  assert.equal(high.getGrazePenetrationPct(), 38);
  assert.equal(high.getAttack(), 318, '每层攻击力 +3，叠满 +18');
  assert.equal(high.toView().trait.note, '穿透 38% · 攻击 +18');
  const before = wall.health;
  high.currentAction = 'attack';
  wall.currentAction = 'block';
  const maxStackRound = resolveRoundDetailed(high, wall, seqRng([0, 0.5]));
  // 攻击 318 的最小伤害 255：溢出 30 + round(225×38%) 86 = 116
  assert.equal(maxStackRound.events[0].effective, 116);
  assert.equal(maxStackRound.events[0].penetrated, 86);
  assert.equal(wall.health, before - 116);
  assert.equal(high.traitStacks, TRAIT_PARAMS.graze.maxStacks, '达到上限后不再增长');
  assert.equal(high.getAttack(), 318, '达到上限后不再增加攻击力');
  assert.equal(maxStackRound.events[0].grazeGrowth.attackGain, 0);
});

test('游侠「穿隙」：威力等于格挡值时势均力敌、不反击，但触发穿隙', () => {
  const rg = make('游', 1000, 281, '火球术', 'graze');
  const target = make('盾', 1200, 100);
  rg.currentAction = 'attack';
  target.currentAction = 'block';
  let { events, lines } = resolveRoundDetailed(rg, target, seqRng([0, 0.5]));
  assert.equal(events[0].outcome, 'graze');
  assert.equal(events[0].tie, true);
  assert.equal(events[0].damage, BASE_BLOCK);
  assert.equal(events[0].penetrated, 45);
  assert.equal(events[0].effective, 45);
  assert.equal(target.health, 1200 - 45);
  assert.equal(rg.traitStacks, 1);
  assert.equal(rg.getAttack(), 284);
  assert.equal(rg.getGrazePenetrationPct(), 23);
  assert.ok(!events.some((ev) => ev.outcome === 'counter'));
  assert.ok(lines.some((line) => line.includes('势均力敌')));
  assert.ok(lines.some((line) => line.includes('穿隙') && line.includes('45')));

  // 新的游侠再次势均力敌时同样触发，不反击
  const rg2 = make('游', 1000, 281, '火球术', 'graze');
  const target2 = make('盾', 1200, 100);
  rg2.currentAction = 'attack';
  target2.currentAction = 'block';
  const tied = resolveRoundDetailed(rg2, target2, seqRng([0, 0.5]));
  assert.equal(tied.events[0].outcome, 'graze');
  assert.equal(tied.events[0].tie, true);
  assert.equal(target2.health, 1200 - 45);
  assert.equal(rg2.traitStacks, 1);
  assert.equal(rg2.getAttack(), 284);
  assert.ok(!tied.events.some((ev) => ev.outcome === 'counter'));
});

test('狂战士「狂怒」：累计已损失生命永久叠层，最多 20 层', () => {
  const f = createFighter(3, 0); // 狂战士 1100/90
  let prof = f.getCritProfile();
  assert.equal(prof.chance, 0.3);
  assert.equal(prof.mult, 1.5);

  f.healthLost = 109; // 累计损失 < 10% → 0 层
  assert.equal(f.getFrenzyLayers(), 0);
  f.healthLost = 110; // 累计损失 10% → 1 层：32% / 1.54×
  assert.equal(f.getFrenzyLayers(), 1);
  prof = f.getCritProfile();
  assert.ok(Math.abs(prof.chance - 0.32) < 1e-9);
  assert.ok(Math.abs(prof.mult - 1.54) < 1e-9);
  f.healthLost = 1100; // 累计损失 100% → 10 层：50% / 1.9×
  assert.equal(f.getFrenzyLayers(), 10);
  prof = f.getCritProfile();
  assert.ok(Math.abs(prof.chance - 0.50) < 1e-9);
  assert.ok(Math.abs(prof.mult - 1.9) < 1e-9);
  f.healthLost = 2200; // 累计损失 200% → 20 层：70% / 2.3×
  assert.equal(f.getFrenzyLayers(), 20);
  prof = f.getCritProfile();
  assert.ok(Math.abs(prof.chance - 0.70) < 1e-9);
  assert.ok(Math.abs(prof.mult - 2.3) < 1e-9);
  f.healthLost = 99999; // 封顶 20 层
  assert.equal(f.getFrenzyLayers(), 20);

  // 10 层实战：90 攻取上限 90，暴击 0.3 < 0.5 → round(90×1.9)=171
  f.healthLost = 1100;
  f.health = 1100;
  const b = make('乙', 1200, 100);
  f.currentAction = 'attack';
  b.currentAction = 'pray';
  const { events } = resolveRoundDetailed(f, b, seqRng([0.99, 0.3]));
  assert.equal(events[0].crit, true);
  assert.equal(events[0].damage, 171);
  assert.equal(b.health, 1200 - 171);
  assert.equal(b.healthLost, 171);
});

test('狂怒：受伤累计、回血与买装不掉层，技能伤害也计入', () => {
  const f = createFighter(3, 0); // 狂战士 1100/90
  const b = make('乙', 1200, 100, '火球术');

  // 乙普攻 100：狂战士祈福被打断，累计损失 100
  f.currentAction = 'pray';
  b.currentAction = 'attack';
  resolveRoundDetailed(f, b, seqRng([0.99, 0.99]));
  assert.equal(f.health, 1000);
  assert.equal(f.healthLost, 100);
  assert.equal(f.getFrenzyLayers(), 0);

  // 再吃一次 100：累计 200，达到 10% 阈值 → 1 层
  f.currentAction = 'pray';
  b.currentAction = 'attack';
  resolveRoundDetailed(f, b, seqRng([0.99, 0.99]));
  assert.equal(f.healthLost, 200);
  assert.equal(f.getFrenzyLayers(), 1);

  // 恢复 250：当前生命超过初始生命，但累计损失和层数不回退
  f.currentAction = 'heal';
  b.currentAction = 'pray';
  resolveRoundDetailed(f, b, seqRng([0.99]));
  assert.equal(f.health, 1150);
  assert.equal(f.healthLost, 200);
  assert.equal(f.getFrenzyLayers(), 1);

  // 买泰坦之心 +2400 生命：当前生命继续提高，永久层数不变
  f.gold = 1100;
  assert.equal(f.buy(6).ok, true);
  assert.equal(f.health, 3550);
  assert.equal(f.healthLost, 200);
  assert.equal(f.getFrenzyLayers(), 1);

  // 技能伤害同样计入累计已损失生命
  f.currentAction = 'pray';
  b.currentAction = 'skill';
  resolveRoundDetailed(f, b, seqRng([]));
  assert.equal(f.health, 3550 - 160);
  assert.equal(f.healthLost, 360);
  assert.equal(f.getFrenzyLayers(), 3);
});

test('法师「奥术专注」：每次释放技能后后续技能 +5%，最多 6 层', () => {
  const m = make('法', 900, 120, '火球术', 'arcane');
  const dummy = make('木', 100000, 10);
  const castAndWait = () => {
    while (m.coolDown > 0) {
      m.currentAction = 'block';
      dummy.currentAction = 'block';
      resolveRound(m, dummy, seqRng([]));
    }
    m.currentAction = 'skill';
    dummy.currentAction = 'block';
    resolveRound(m, dummy, seqRng([]));
    return 100000 - dummy.health;
  };
  const damages = [];
  let prev = 0;
  for (let i = 0; i < 8; i++) {
    const total = castAndWait();
    damages.push(total - prev);
    prev = total;
  }
  // 160, ×1.05=168, ×1.10=176, ×1.15=184, ×1.20=192, ×1.25=200, ×1.30=208, 封顶后仍 208
  assert.deepEqual(damages, [160, 168, 176, 184, 192, 200, 208, 208]);
  assert.equal(m.traitStacks, TRAIT_PARAMS.arcane.maxStacks);
  assert.ok(m.toView().trait.note.includes('30%'));
});

test('奥术专注只强化技能治疗，不强化通用恢复', () => {
  const m = make('法', 900, 120, '沐浴神光', 'arcane');
  const dummy = make('木', 5000, 10);
  m.traitStacks = 4; // +20%
  m.health = 400;
  m.currentAction = 'heal';
  dummy.currentAction = 'block';
  let { events } = resolveRoundDetailed(m, dummy, seqRng([]));
  assert.equal(events[0].value, 250, '恢复行动不吃奥术专注');
  assert.equal(m.health, 650);
  assert.equal(m.traitStacks, 4, '恢复不增加奥术专注层数');

  m.health = 400;
  m.currentAction = 'skill';
  dummy.currentAction = 'block';
  ({ events } = resolveRoundDetailed(m, dummy, seqRng([])));
  assert.equal(events[0].heal, 264, '沐浴神光 220×1.20=264');
  assert.equal(m.health, 664);
  assert.equal(m.traitStacks, 5, '施放技能后叠层');
});

test('牧师「圣疗」：每次成功治疗，后续治疗 +8%（最多 5 层）；被打断不叠层', () => {
  const pr = make('牧', 1050, 95, '沐浴神光', 'grace');
  const dummy = make('木', 5000, 10);

  pr.health = 500;
  pr.currentAction = 'heal';
  dummy.currentAction = 'block';
  let { events } = resolveRoundDetailed(pr, dummy, seqRng([]));
  assert.equal(pr.health, 750, '第 1 次治疗 250');
  assert.equal(pr.traitStacks, 1);
  assert.equal(events[0].value, 250);

  pr.currentAction = 'heal';
  dummy.currentAction = 'block';
  ({ events } = resolveRoundDetailed(pr, dummy, seqRng([])));
  assert.equal(pr.health, 750 + 270, '第 2 次治疗 250×1.08=270');
  assert.equal(events[0].value, 270);
  assert.equal(pr.traitStacks, 2);

  // 技能治疗 220 × 1.16 = 255.2 → 255（四舍五入）
  pr.health = 400;
  pr.currentAction = 'skill';
  dummy.currentAction = 'block';
  const skillRes = resolveRoundDetailed(pr, dummy, seqRng([]));
  assert.equal(pr.health, 400 + 255);
  assert.equal(skillRes.events[0].heal, 255);
  assert.equal(pr.traitStacks, 3);

  // 被打断的恢复不叠层（木桩 10 攻打 8 点，但治疗没有生效）
  pr.health = 500;
  pr.currentAction = 'heal';
  dummy.currentAction = 'attack';
  resolveRoundDetailed(pr, dummy, seqRng([0, 0.9]));
  assert.equal(pr.health, 492, '恢复被打断且吃到 8 点伤害');
  assert.equal(pr.traitStacks, 3);

  // 叠满 5 层后 +40%
  for (let i = 0; i < 4; i++) {
    pr.health = 500;
    pr.currentAction = 'heal';
    dummy.currentAction = 'block';
    resolveRoundDetailed(pr, dummy, seqRng([]));
  }
  assert.equal(pr.traitStacks, TRAIT_PARAMS.grace.maxStacks);
  pr.health = 500;
  pr.currentAction = 'heal';
  dummy.currentAction = 'block';
  const after = resolveRoundDetailed(pr, dummy, seqRng([]));
  assert.equal(after.events[0].value, Math.round(250 * 1.4));
  assert.equal(pr.traitStacks, 5, '层数不再增长');
});

test('格挡反击按格挡者特性结算（可暴击、狂怒加成）', () => {
  const a = make('甲', 1200, 100);
  const f = make('狂', 1100, 90, '火球术', 'frenzy');
  f.health = 550;
  f.healthLost = 1100; // 10 层：暴击率 50%、倍率 1.9
  a.currentAction = 'attack';
  f.currentAction = 'block';
  // 甲：80 不暴击 → 完全格挡（狂战士 225 基值，80<225）
  // 狂反击：randInt 0.99 → 90，暴击 0.3 < 0.5 → round(90×1.9)=171
  const { events } = resolveRoundDetailed(a, f, seqRng([0, 0.5, 0.99, 0.3]));
  assert.equal(f.health, 550, '格挡者不掉血');
  assert.equal(a.health, 1200 - 171);
  assert.equal(a.healthLost, 171, '格挡反击伤害计入受击者累计已损失生命');
  assert.equal(f.healthLost, 1100, '完全格挡不掉血，也不减少已有累计损失');
  const counter = events.find((e) => e.outcome === 'counter');
  assert.ok(counter);
  assert.equal(counter.actor, 1);
  assert.equal(counter.target, 0);
  assert.equal(counter.crit, true);
  assert.equal(counter.damage, 171);
});

// ───────── 结构化事件（前端像素战斗舞台演出用） ─────────

test('事件：普攻命中 / 暴击 / 完全格挡+格挡反击 / 格挡被击穿', () => {
  // 完全格挡 + 反击：事件顺序 = 攻击(fullBlock) → 反击(counter) → 格挡姿态(block)
  let a = make('甲', 1200, 100);
  let b = make('乙', 1200, 100);
  a.currentAction = 'attack';
  b.currentAction = 'block';
  let { events } = resolveRoundDetailed(a, b, seqRng([0, 0.5, 0, 0.5]));
  assert.equal(events.length, 3);
  assert.deepEqual(events[0], {
    type: 'attack', actor: 0, target: 1, damage: 80, crit: false, outcome: 'fullBlock', block: BASE_BLOCK,
  });
  assert.deepEqual(events[1], {
    type: 'attack', actor: 1, target: 0, damage: 80, crit: false, outcome: 'counter',
  });
  assert.deepEqual(events[2], { type: 'block', actor: 1 });

  // 不格挡 + 暴击 ×1.5
  a = make('甲', 1200, 100);
  b = make('乙', 1200, 100);
  a.currentAction = 'attack';
  b.currentAction = 'pray';
  ({ events } = resolveRoundDetailed(a, b, seqRng([0.99, 0.05])));
  assert.equal(events[0].type, 'attack');
  assert.equal(events[0].outcome, 'hit');
  assert.equal(events[0].crit, true);
  assert.equal(events[0].damage, 150);
  assert.deepEqual(events[1], { type: 'pray', actor: 1, success: false });

  // 格挡被击穿
  a = make('甲', 1200, 200);
  b = make('乙', 1200, 100);
  a.currentAction = 'attack';
  b.currentAction = 'block';
  ({ events } = resolveRoundDetailed(a, b, seqRng([0.9, 0.1])));
  assert.equal(events[0].outcome, 'pierce');
  assert.equal(events[0].damage, 294);
  assert.equal(events[0].block, 225);
  assert.equal(events[0].effective, 69);
  assert.deepEqual(events[1], { type: 'block', actor: 1 });
});

test('事件：技能 / 治疗 / 祈福 / 格挡 / 恢复 都有对应事件', () => {
  // 甲火球术打乙格挡（技能无视格挡）；乙站桩格挡
  let a = make('甲', 1200, 100, '火球术');
  let b = make('乙', 1200, 100, '冰爆');
  a.currentAction = 'skill';
  b.currentAction = 'block';
  let { events } = resolveRoundDetailed(a, b, seqRng([]));
  assert.deepEqual(events[0], {
    type: 'skill', actor: 0, target: 1, skill: '火球术', damage: 160,
    crit: false, critMult: 1, superEffective: false, guardBlessed: false,
  });
  assert.deepEqual(events[1], { type: 'block', actor: 1 });

  // 甲沐浴神光治疗自己（当前 600 → 回复 220）；纯治疗不打断乙恢复
  a = make('甲', 900, 100, '沐浴神光');
  a.health = 600;
  b = make('乙', 800, 100, '火球术');
  b.health = 500;
  a.currentAction = 'skill';
  b.currentAction = 'heal';
  ({ events } = resolveRoundDetailed(a, b, seqRng([])));
  assert.deepEqual(events[0], {
    type: 'skill', actor: 0, target: 0, skill: '沐浴神光', damage: 0, heal: 220, superEffective: false,
  });
  assert.deepEqual(events[1], { type: 'heal', actor: 1, success: true, value: 250 });
  assert.equal(b.health, 750);

  // 甲祈福、乙恢复（互不攻击 → 都成功）
  a = make('甲', 900, 100);
  b = make('乙', 800, 100);
  b.health = 600;
  a.currentAction = 'pray';
  b.currentAction = 'heal';
  ({ events } = resolveRoundDetailed(a, b, seqRng([0.2])));
  assert.deepEqual(events[0], {
    type: 'pray', actor: 0, success: true, gold: 100, bonus: 'attack', attack: 10,
  });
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

test('toView 暴露特性状态与初始生命，供前端展示', () => {
  const f = createFighter(3, 0); // 狂战士
  f.health = 550;
  f.healthLost = 1100;
  const v = f.toView();
  assert.equal(v.initial_health, 1100);
  assert.equal(v.health_lost, 1100);
  assert.equal(v.max_health, undefined);
  assert.equal(v.trait.id, 'frenzy');
  assert.equal(v.trait.name, '狂怒');
  assert.equal(v.trait.stacks, 10);
  assert.equal(v.trait.max_stacks, 20);
  assert.equal(v.trait.note, '暴击 50% ×1.9');
});

// ───────── 2026-12-20 英雄补强规则 ─────────

test('基础暴击率 30%：普攻暴击判定边界', () => {
  let a = make('甲', 1200, 100);
  assert.equal(a.getCritProfile().chance, 0.3, '基础暴击率 20% → 30%');

  // randInt 0.5 → 90；暴击判定 0.29 < 0.3 → 90 × 1.5 = 135
  let b = make('乙', 1200, 100);
  a.currentAction = 'attack';
  b.currentAction = 'pray';
  resolveRound(a, b, seqRng([0.5, 0.29]));
  assert.equal(b.health, 1200 - 135);

  // 暴击判定 0.31 > 0.3 → 不暴击 → 90
  a = make('甲', 1200, 100);
  b = make('乙', 1200, 100);
  a.currentAction = 'attack';
  b.currentAction = 'pray';
  resolveRound(a, b, seqRng([0.5, 0.31]));
  assert.equal(b.health, 1200 - 90);
});

test('战士「铁壁」：每层使自己的格挡反击伤害 +15%，最多 3 层', () => {
  const wall = make('战', 1300, 80, '火球术', 'ironwall');
  const a = make('甲', 1200, 100);
  a.currentAction = 'attack';
  wall.currentAction = 'block';
  // 甲 100 攻：80 < 245 完全格挡；铁壁先 +1 层（1 层 → 反击伤害 +15%）
  // 战士反击：ceil(80×80%)=64 → 64 × 1.15 = 73.6 → 74
  const r = resolveRoundDetailed(a, wall, seqRng([0, 0.5, 0, 0.5]));
  assert.equal(wall.traitStacks, 1, '完全格挡触发铁壁成长');
  assert.equal(a.health, 1200 - 74, '格挡反击 64 × 1.15 = 74');
  assert.ok(r.lines.some((l) => l.includes('铁壁 1 层') && l.includes('反击伤害 +15%')));

  // 已有 2 层再被完全格挡 → 3 层（满层）→ 反击伤害 +45%：64 × 1.45 = 92.8 → 93
  const wall2 = make('战', 1300, 80, '火球术', 'ironwall');
  wall2.traitStacks = 2;
  const b = make('乙', 1200, 100);
  b.currentAction = 'attack';
  wall2.currentAction = 'block';
  const r2 = resolveRoundDetailed(b, wall2, seqRng([0, 0.5, 0, 0.5]));
  assert.equal(wall2.traitStacks, 3);
  assert.equal(b.health, 1200 - 93, '格挡反击 64 × 1.45 = 93');
  assert.ok(r2.lines.some((l) => l.includes('铁壁 3 层') && l.includes('反击伤害 +45%')));

  // 满 3 层后不再叠层，格挡值维持 275，反击仍按 3 层 +45% 结算
  const c = make('丙', 1200, 100);
  c.currentAction = 'attack';
  wall2.currentAction = 'block';
  const r3 = resolveRoundDetailed(c, wall2, seqRng([0, 0.5, 0, 0.5]));
  assert.equal(wall2.traitStacks, 3, '达到 3 层上限后不再增加');
  assert.equal(wall2.getBlockValue(), 275);
  assert.equal(c.health, 1200 - 93);
  assert.ok(r3.lines.some((l) => l.includes('铁壁 3 层') && l.includes('反击伤害 +45%')));
});

test('圣骑士「守护」：完全格挡成功且敌方攻击触发暴击判定时同样叠加守护', () => {
  const pal = make('圣', 1200, 85, '火球术', 'guard');
  const a = make('甲', 1200, 100);
  a.currentAction = 'attack';
  pal.currentAction = 'block';
  // 甲 100 攻：90（暴击 ×1.25 = 113）< 225 完全格挡；暴击判定 0.29 < 0.3
  const r = resolveRoundDetailed(a, pal, seqRng([0.5, 0.29]));
  assert.equal(pal.health, 1200, '完全格挡不掉血');
  assert.equal(pal.traitStacks, 1, '格挡成功也叠加守护');
  assert.equal(pal.guardBlessed, true, '并获得一次庇佑');
  assert.ok(r.lines.some((l) => l.includes('完全格挡') && l.includes('庇佑')));

  // 敌方攻击没有触发暴击判定时：不叠加守护
  const pal2 = make('圣', 1200, 85, '火球术', 'guard');
  const b = make('乙', 1200, 100);
  b.currentAction = 'attack';
  pal2.currentAction = 'block';
  resolveRoundDetailed(b, pal2, seqRng([0.5, 0.31]));
  assert.equal(pal2.traitStacks, 0, '没有暴击判定就不叠加守护');
});

test('法师「奥术专注」：技能 20% 暴击，伤害技能暴击 ×1.5 并可触发圣骑士守护', () => {
  const mage = make('法', 900, 120, '火球术', 'arcane');
  assert.equal(mage.getSkillCritChance(), 0.2, '技能基础暴击率 20%');
  assert.equal(mage.toView().trait.note, '技能 +0% · 技能暴击 20%');

  const pal = make('圣', 1200, 85, '火球术', 'guard');
  mage.currentAction = 'skill';
  pal.currentAction = 'pray';
  // 技能暴击判定 0.19 < 0.2；守护减免 0.25 → ×1.25：160 × 1.25 = 200
  const r = resolveRoundDetailed(mage, pal, seqRng([0.19]));
  assert.equal(r.events[0].crit, true);
  assert.equal(r.events[0].damage, 200);
  assert.equal(pal.health, 1200 - 200);
  assert.equal(pal.traitStacks, 1, '技能暴击命中也会触发圣骑士守护');
  assert.equal(pal.guardBlessed, true, '并获得一次庇佑');
  assert.ok(r.lines.some((l) => l.includes('暴击') && l.includes('守护削弱')));

  // 每层奥术专注 +4% 技能暴击率
  mage.traitStacks = 2;
  assert.equal(mage.getSkillCritChance(), 0.28);
  assert.equal(mage.toView().trait.note, '技能 +10% · 技能暴击 28%');

  // 非法师英雄没有技能暴击判定
  assert.equal(make('乙', 900, 120, '火球术').getSkillCritChance(), 0);
});

test('法师治疗技能暴击称「效果超群」，治疗 ×1.5 且不触发圣骑士守护', () => {
  const healer = make('法', 900, 120, '沐浴神光', 'arcane');
  healer.health = 600;
  const pal = make('圣', 1200, 85, '火球术', 'guard');
  healer.currentAction = 'skill';
  pal.currentAction = 'pray';
  const r = resolveRoundDetailed(healer, pal, seqRng([0.19]));
  assert.equal(r.events[0].superEffective, true);
  assert.equal(r.events[0].heal, 330, '220 × 1.5 = 330');
  assert.equal(healer.health, 600 + 330);
  assert.equal(pal.traitStacks, 0, '效果超群不触发圣骑士守护');
  assert.ok(r.lines.some((l) => l.includes('效果超群')));

  // 没有触发暴击时按原量治疗
  const healer2 = make('法', 900, 120, '沐浴神光', 'arcane');
  healer2.health = 600;
  healer2.currentAction = 'skill';
  const foe = make('乙', 1200, 100);
  foe.currentAction = 'pray';
  const r2 = resolveRoundDetailed(healer2, foe, seqRng([0.21]));
  assert.equal(r2.events[0].superEffective, false);
  assert.equal(r2.events[0].heal, 220);
});
