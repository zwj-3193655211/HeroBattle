// game.mjs - 英雄对战核心规则（服务端权威判定）
// 数据取自原 game_data.py；判定规则对齐原 hero_battle.py 的「判定阶段」。
// 不依赖任何第三方库，浏览器端只负责展示与提交操作。

export const MAX_ROUNDS = 22;
export const START_GOLD = 1000;
export const ACTIONS = ['attack', 'skill', 'pray', 'heal', 'block'];

export const HERO_POOL = [
  { name: '圣骑士', health: 1200, attack_power: 80 },
  { name: '游侠', health: 1000, attack_power: 100 },
  { name: '法师', health: 900, attack_power: 120 },
  { name: '狂战士', health: 1100, attack_power: 90 },
  { name: '牧师', health: 1050, attack_power: 95 },
  { name: '刺客', health: 950, attack_power: 130 },
  { name: '战士', health: 1300, attack_power: 70 },
];

export const SKILL_LIST = [
  { name: '火球术', damage: 130, cool_down: 2 },
  { name: '雷霆击', damage: 150, cool_down: 3 },
  { name: '毁灭斩', damage: 200, cool_down: 5 },
  { name: '冰爆', damage: 100, cool_down: 1 },
  { name: '旋风斩', damage: 180, cool_down: 4 },
  { name: '沐浴神光', damage: 0, cool_down: 3 },
];

export const EQUIPMENT_POOL = [
  { name: '匕首', attack_bonus: 10, health_bonus: 0, price: 100 },
  { name: '布甲', attack_bonus: 0, health_bonus: 120, price: 100 },
  { name: '长剑', attack_bonus: 24, health_bonus: 0, price: 200 },
  { name: '铁甲', attack_bonus: 0, health_bonus: 600, price: 400 },
  { name: '命运圣剑', attack_bonus: 135, health_bonus: 0, price: 1100 },
  { name: '巨斧', attack_bonus: 62, health_bonus: 0, price: 500 },
  { name: '泰坦之心', attack_bonus: 0, health_bonus: 1600, price: 1100 },
  { name: '荆棘护盾', attack_bonus: 30, health_bonus: 800, price: 800 },
];

export const ACTION_LABEL = {
  attack: '攻击',
  skill: '技能',
  pray: '祈福',
  heal: '恢复',
  block: '格挡',
};

/** 角色状态（服务端权威） */
export class Fighter {
  constructor(name, health, attackPower, skill) {
    this.name = name;
    this.health = health;
    this.attackPower = attackPower;
    this.gold = START_GOLD;
    this.num = 0; // 技能已使用次数，每使用一次冷却 +1
    this.coolDown = 0;
    this.skill = { ...skill };
    this.isBlocking = false;
    this.wasAttacked = false;
    this.currentAction = null;
  }

  /** 发给客户端的公开视图 */
  toView() {
    return {
      name: this.name,
      health: Math.max(0, this.health),
      attack_power: this.attackPower,
      gold: this.gold,
      skill: { ...this.skill },
      cool_down: this.coolDown,
      num: this.num,
    };
  }

  /** 购买装备；不消耗行动 */
  buy(index) {
    if (!Number.isInteger(index) || index < 0 || index >= EQUIPMENT_POOL.length) {
      return { ok: false, error: '没有这件装备' };
    }
    const item = EQUIPMENT_POOL[index];
    if (this.gold < item.price) return { ok: false, error: '金币不足' };
    this.gold -= item.price;
    this.attackPower += item.attack_bonus;
    this.health += item.health_bonus;
    return { ok: true, item };
  }
}

/** 根据选择下标创建角色，非法下标抛错 */
export function createFighter(heroIndex, skillIndex) {
  if (!Number.isInteger(heroIndex) || heroIndex < 0 || heroIndex >= HERO_POOL.length) {
    throw new Error('英雄编号无效');
  }
  if (!Number.isInteger(skillIndex) || skillIndex < 0 || skillIndex >= SKILL_LIST.length) {
    throw new Error('技能编号无效');
  }
  const h = HERO_POOL[heroIndex];
  const s = SKILL_LIST[skillIndex];
  return new Fighter(h.name, h.health, h.attack_power, s);
}

function randInt(min, max, rng) {
  return Math.floor(rng() * (max - min + 1)) + min;
}

/**
 * 结算一回合（双方行动已写入 currentAction），同时产出：
 *   - lines: 战报文本（复盘 / 日志用）
 *   - events: 结构化事件（前端水墨舞台按顺序演出用）
 * 事件里 actor / target 为玩家下标（0 = a，1 = b）。
 * @param {Fighter} a 玩家0
 * @param {Fighter} b 玩家1
 * @param {() => number} rng 可注入随机源，便于测试
 */
export function resolveRoundDetailed(a, b, rng = Math.random) {
  const lines = [];
  const events = [];
  const pairs = [
    [a, b, 0, 1],
    [b, a, 1, 0],
  ];

  // 1. 回合开始时确定「是否被攻击」和格挡状态（攻击或技能都会打断祈福/恢复）
  for (const pair of pairs) pair[0].wasAttacked = false;
  for (const [me, opp] of pairs) {
    me.isBlocking = me.currentAction === 'block';
    if (opp.currentAction === 'attack' || opp.currentAction === 'skill') {
      me.wasAttacked = true;
    }
  }

  // 2. 依次结算双方行动
  for (const [me, opp, meIdx, oppIdx] of pairs) {
    const act = me.currentAction;

    if (act === 'attack') {
      let damage = randInt(me.attackPower - 30, me.attackPower, rng);
      const crit = rng() < 0.2;
      if (crit) damage *= 2;
      const critNote = crit ? '（⚡ 暴击）' : '';

      if (opp.isBlocking) {
        if (damage < 225) {
          lines.push(`🗡️ ${me.name} 攻击 ${opp.name}，造成 ${damage} 点伤害${critNote}`);
          lines.push(`🛡️ ${opp.name} 完全格挡！反弹 ${damage} 点伤害给 ${me.name}`);
          me.health -= damage;
          events.push({ type: 'attack', actor: meIdx, target: oppIdx, damage, crit, outcome: 'fullBlock', reflect: damage });
        } else {
          const eff = damage - 225;
          lines.push(`🗡️ ${me.name} 攻击 ${opp.name}，造成 ${damage} 点伤害${critNote}`);
          lines.push(`🛡️ ${opp.name} 格挡了 225 点伤害，仍受到 ${eff} 点伤害`);
          opp.health -= eff;
          events.push({ type: 'attack', actor: meIdx, target: oppIdx, damage, crit, outcome: 'pierce', block: 225, effective: eff });
        }
      } else {
        opp.health -= damage;
        lines.push(`🗡️ ${me.name} 攻击 ${opp.name}，造成 ${damage} 点伤害${critNote}`);
        events.push({ type: 'attack', actor: meIdx, target: oppIdx, damage, crit, outcome: 'hit' });
      }
    } else if (act === 'skill') {
      // 使用技能：基础冷却 + 已使用次数，之后回合末统一 -1
      me.coolDown = me.skill.cool_down + me.num;
      me.num += 1;
      if (me.skill.name === '沐浴神光') {
        me.health += 250;
        lines.push(`💖 ${me.name} 使用【${me.skill.name}】，回复 250 点生命`);
        events.push({ type: 'skill', actor: meIdx, target: meIdx, skill: me.skill.name, damage: 0, heal: 250 });
      } else {
        opp.health -= me.skill.damage;
        lines.push(`🎇 ${me.name} 使用【${me.skill.name}】，对 ${opp.name} 造成 ${me.skill.damage} 点伤害`);
        events.push({ type: 'skill', actor: meIdx, target: oppIdx, skill: me.skill.name, damage: me.skill.damage });
      }
    } else if (act === 'pray') {
      if (me.wasAttacked) {
        lines.push(`🍀 ${me.name} 的祈福被打断！`);
        events.push({ type: 'pray', actor: meIdx, success: false });
      } else {
        me.attackPower += 20;
        me.gold += 100;
        lines.push(`🍀 ${me.name} 祈福成功：攻击 +20，金币 +100`);
        events.push({ type: 'pray', actor: meIdx, success: true, attack: 20, gold: 100 });
      }
    } else if (act === 'heal') {
      if (me.wasAttacked) {
        lines.push(`💔 ${me.name} 的恢复被打断！`);
        events.push({ type: 'heal', actor: meIdx, success: false });
      } else {
        me.health += 250;
        lines.push(`💖 ${me.name} 恢复 250 点生命`);
        events.push({ type: 'heal', actor: meIdx, success: true, value: 250 });
      }
    } else if (act === 'block') {
      lines.push(`🛡️ ${me.name} 摆出了防御姿态`);
      events.push({ type: 'block', actor: meIdx });
    }
  }

  // 3. 回合结束清理
  for (const f of [a, b]) {
    f.wasAttacked = false;
    f.isBlocking = false;
    f.currentAction = null;
    f.coolDown = Math.max(0, f.coolDown - 1);
  }

  return { lines, events };
}

/**
 * 结算一回合，只返回战报文本数组（保持旧接口不变）。
 * @param {Fighter} a 玩家0
 * @param {Fighter} b 玩家1
 * @param {() => number} rng 可注入随机源，便于测试
 */
export function resolveRound(a, b, rng = Math.random) {
  return resolveRoundDetailed(a, b, rng).lines;
}

/**
 * 判定胜负；未结束返回 null。
 * 返回 { type: 'win' | 'draw' | 'mutual', winner?: 'a' | 'b', reason: string }
 */
export function judgeRound(a, b, round) {
  const aDead = a.health <= 0;
  const bDead = b.health <= 0;
  if (aDead && bDead) {
    return { type: 'mutual', reason: '双方同归于尽，玉石俱焚' };
  }
  if (aDead) return { type: 'win', winner: 'b', reason: `${b.name} 击败了 ${a.name}` };
  if (bDead) return { type: 'win', winner: 'a', reason: `${a.name} 击败了 ${b.name}` };
  if (round >= MAX_ROUNDS) {
    if (a.health > b.health) {
      return { type: 'win', winner: 'a', reason: `${MAX_ROUNDS} 回合结束，${a.name} 以血量优势获胜` };
    }
    if (b.health > a.health) {
      return { type: 'win', winner: 'b', reason: `${MAX_ROUNDS} 回合结束，${b.name} 以血量优势获胜` };
    }
    return { type: 'draw', reason: `${MAX_ROUNDS} 回合结束，双方血量相同，平局` };
  }
  return null;
}

export const RULES_TEXT = [
  '每回合双方同时秘密选择一项行动：攻击 / 技能 / 祈福 / 恢复 / 格挡，双方都提交后一起结算。',
  '攻击：造成 [攻击力-30, 攻击力] 的随机伤害，有 20% 概率暴击（伤害翻倍）。',
  '技能：造成固定伤害或回复 250 生命；使用后进入冷却，每多用一次冷却 +1。',
  '祈福：攻击 +20、金币 +100；恢复：回复 250 生命。二者若被对手攻击或技能命中则被打断。',
  '格挡：抵挡最多 225 点普攻伤害；伤害低于 225 时完全格挡并反弹，超过 225 则只受超出部分。',
  '购买装备：花费金币永久提升攻击/生命，不消耗行动，每回合随时可买。',
  '22 回合仍未分胜负则按剩余血量判定；血量归零则落败，双方同时归零为「玉石俱焚」。',
];
