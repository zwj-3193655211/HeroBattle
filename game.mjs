// game.mjs - 英雄对决核心规则（服务端权威判定）
// 数据取自原 game_data.py；判定规则对齐原 hero_battle.py 的「判定阶段」。
// 不依赖任何第三方库，浏览器端只负责展示与提交操作。

export const MAX_ROUNDS = 30;
export const START_GOLD = 1000;
export const ACTIONS = ['attack', 'skill', 'pray', 'heal', 'block'];

/** 基础数值常量 */
export const BASE_BLOCK = 225;          // 基础格挡值
export const CRIT_CHANCE = 0.3;         // 基础暴击率
export const CRIT_MULT = 1.5;           // 基础暴击倍率
export const SUPER_EFFECTIVE_MULT = 1.5; // 「效果超群」收益倍率
export const ATTACK_MIN_RATE = 0.8;     // 普攻下限：攻击力 × 80%（向上取整）
export const HEAL_ACTION = 250;         // 恢复行动的基础治疗量
export const SKILL_COOLDOWN_CAP = 5;    // 技能冷却上限：达到后每多用一次也不再增加

/** 成长型英雄特性参数 */
export const TRAIT_PARAMS = {
  ironwall: { startBlock: 245, stepBlock: 10, maxStacks: 3, counterDamageStep: 0.15 },
  guard: {
    baseReduction: 0.25,
    stepReduction: 0.25,
    maxReduction: 1.0,
    maxStacks: 4,
    blessingGuaranteedSuper: true,
    blockTriggersGuard: true,
  },
  graze: { basePenetrationPct: 20, penetrationStepPct: 3, attackStep: 3, maxStacks: 6, triggersOnAnyBlock: true },
  arcane: { skillStep: 0.05, maxStacks: 6, skillCritChance: 0.2, skillCritChanceStep: 0.04 },
  frenzy: { chanceStep: 0.02, multStep: 0.04, maxStacks: 20 },
  grace: { healStep: 0.08, maxStacks: 5 },
  deadly: { attackMultiplier: 1.1 },
};

export const HERO_TRAITS = {
  ironwall: { name: '铁壁', desc: '格挡值 245 起，每次完全格挡 +10（最多 3 层，最高 275）；每层使自己的格挡反击伤害 +15%' },
  guard: { name: '守护', desc: '受到命中暴击时获得「庇佑」，并叠加守护：每层使所受暴击倍率 −0.25（最多 4 层，最低 1.0 免暴）；完全格挡成功且对方的攻击触发了暴击判定时，同样叠加守护并获得「庇佑」；庇佑使下一次行动必定「效果超群」（普攻/格挡反击、技能、恢复、祈福都生效，收益 ×1.5），普攻/反击/伤害技能可与暴击叠加（×1.5 ×1.5）' },
  graze: { name: '穿隙', desc: '对手选择格挡时触发（包括完全格挡与势均力敌）：实际伤害 = 溢出伤害 + 四舍五入(被格挡部分 × 穿透率)。初始穿透 20%，每次触发 +3 个百分点且攻击力 +3（最多 6 层，最高 38%）；未格挡不触发也不叠层' },
  arcane: { name: '奥术专注', desc: '每释放一次技能，后续技能效果（伤害与技能治疗）永久 +5%（最多 6 层，+30%），不增幅通用「恢复」；技能另有 20% 暴击几率，每层奥术专注再 +4%（最多 44%）：伤害技能暴击 ×1.5 并可触发圣骑士的守护，治疗技能暴击同样称「效果超群」×1.5 且不触发守护' },
  frenzy: { name: '狂怒', desc: '每累计损失初始生命的 10%：暴击率 +2%、暴击倍率 +0.04（永久，最多 20 层）' },
  grace: { name: '圣疗', desc: '每次成功治疗（恢复或治疗技能），后续治疗永久 +8%（最多 5 层，+40%）' },
  deadly: { name: '致命', desc: '攻击力 +10%（基础、装备、祈福都乘）' },
};

const HERO_BASE = [
  { name: '圣骑士', health: 1200, attack_power: 85, trait: 'guard' },
  { name: '游侠', health: 1000, attack_power: 100, trait: 'graze' },
  { name: '法师', health: 900, attack_power: 120, trait: 'arcane' },
  { name: '狂战士', health: 1100, attack_power: 90, trait: 'frenzy' },
  { name: '牧师', health: 1050, attack_power: 95, trait: 'grace' },
  { name: '刺客', health: 950, attack_power: 120, trait: 'deadly' },
  { name: '战士', health: 1300, attack_power: 80, trait: 'ironwall' },
];

export const HERO_POOL = HERO_BASE.map((h) => ({
  ...h,
  trait_name: HERO_TRAITS[h.trait].name,
  trait_desc: HERO_TRAITS[h.trait].desc,
}));

export const SKILL_LIST = [
  { name: '火球术', damage: 160, heal: 0, cool_down: 2 },
  { name: '雷霆击', damage: 160, heal: 0, cool_down: 3 },
  { name: '毁灭斩', damage: 200, heal: 0, cool_down: 5 },
  { name: '冰爆', damage: 120, heal: 0, cool_down: 1 },
  { name: '旋风斩', damage: 180, heal: 0, cool_down: 4 },
  { name: '沐浴神光', damage: 0, heal: 220, cool_down: 3 },
];

// 装备阶梯：攻击可分段投入；1100 金神装需要祈福凑钱，并都承担一部分生存能力。
export const EQUIPMENT_POOL = [
  { name: '匕首', attack_bonus: 10, health_bonus: 0, price: 120 },
  { name: '布甲', attack_bonus: 0, health_bonus: 120, price: 100 },
  { name: '长剑', attack_bonus: 26, health_bonus: 0, price: 300 },
  { name: '铁甲', attack_bonus: 0, health_bonus: 600, price: 440 },
  // 刺客（120 攻，致命 ×1.1）持剑为 215 攻；再加一把匕首仍只有 226 攻，避免快速叠穿格挡。
  { name: '命运圣剑', attack_bonus: 75, health_bonus: 0, price: 700 },
  // 巨斧 560 + 铁甲 440 = 1000，正好可用初始金币组成一攻一血。
  { name: '巨斧', attack_bonus: 58, health_bonus: 0, price: 560 },
  { name: '泰坦之心', attack_bonus: 0, health_bonus: 2400, price: 1100 },
  { name: '荆棘护盾', attack_bonus: 80, health_bonus: 1600, price: 1100 },
  { name: '板甲', attack_bonus: 0, health_bonus: 1200, price: 800 },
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
  constructor(name, health, attackPower, skill, trait = null) {
    this.name = name;
    this.initialHealth = health; // 初始生命：仅用于 30 回合比例判定与特性，不是上限
    this.health = health;
    this.healthLost = 0; // 累计已损失生命：只增不减，回血/加装不会清除
    this.attackPower = attackPower; // 基础 + 装备 + 祈福（未计特性修正）
    this.trait = trait && HERO_TRAITS[trait] ? trait : null;
    this.traitStacks = 0; // 特性层数：铁壁/守护/穿隙/奥术专注/圣疗各自含义见 traitView
    this.guardBlessed = false; // 守护庇佑：使下一次行动必定「效果超群」
    this.guardBlessingActive = false; // 回合开始时启用，避免同回合新获得的庇佑提前生效
    this.guardRoundActive = false;
    this.gold = START_GOLD;
    this.num = 0; // 技能已使用次数，每使用一次冷却 +1
    this.coolDown = 0;
    this.skill = { ...skill };
    this.isBlocking = false;
    this.wasAttacked = false;
    this.currentAction = null;
    // 可观测量：仅用于模型观测与复盘，不参与任何规则数值结算。
    this.skillIndex = SKILL_LIST.findIndex((item) => item.name === this.skill.name);
    this.actionHistory = []; // 已完成回合的行动名（按时间顺序）
    this.actionCounts = new Array(ACTIONS.length).fill(0); // 按 ACTIONS 下标的累计行动次数
    this.skillReadyRounds = 0; // 回合开始时技能可释放（冷却为 0）的累计回合数
    this.purchases = new Array(EQUIPMENT_POOL.length).fill(0); // 各装备累计购买件数
  }

  /** 实际攻击力（含特性修正） */
  getAttack() {
    let atk = this.attackPower;
    if (this.trait === 'deadly') {
      atk = Math.round(atk * TRAIT_PARAMS.deadly.attackMultiplier);
    }
    return atk;
  }

  /** 当前格挡值 */
  getBlockValue() {
    if (this.trait === 'ironwall') {
      const p = TRAIT_PARAMS.ironwall;
      return p.startBlock + p.stepBlock * Math.min(this.traitStacks, p.maxStacks);
    }
    return BASE_BLOCK;
  }

  /** 狂怒层数：每累计损失初始生命的 10% 1 层；永久保留，最多 20 层 */
  getFrenzyLayers() {
    if (this.initialHealth <= 0) return 0;
    const lost = Math.max(0, this.healthLost / this.initialHealth);
    return Math.min(TRAIT_PARAMS.frenzy.maxStacks, Math.floor(lost * 10 + 1e-9));
  }

  /** 当前暴击档案 { chance, mult }（只与自身特性有关，守护减免在命中目标时另算） */
  getCritProfile() {
    let chance = CRIT_CHANCE;
    let mult = CRIT_MULT;
    if (this.trait === 'frenzy') {
      const layers = this.getFrenzyLayers();
      chance += TRAIT_PARAMS.frenzy.chanceStep * layers;
      mult += TRAIT_PARAMS.frenzy.multStep * layers;
    }
    return { chance, mult };
  }

  /** 奥术专注加成（小数） */
  getArcaneBonus() {
    if (this.trait !== 'arcane') return 0;
    return TRAIT_PARAMS.arcane.skillStep * Math.min(this.traitStacks, TRAIT_PARAMS.arcane.maxStacks);
  }

  /** 技能暴击率：只有法师的「奥术专注」提供，基础 20%，每层 +4%（最多 44%） */
  getSkillCritChance() {
    if (this.trait !== 'arcane') return 0;
    const p = TRAIT_PARAMS.arcane;
    const stacks = Math.min(this.traitStacks, p.maxStacks);
    return p.skillCritChance + p.skillCritChanceStep * stacks;
  }

  /** 圣疗加成（小数） */
  getGraceBonus() {
    if (this.trait !== 'grace') return 0;
    return TRAIT_PARAMS.grace.healStep * Math.min(this.traitStacks, TRAIT_PARAMS.grace.maxStacks);
  }

  /** 穿隙当前穿透率（百分点）：初始 20%，每层 +3，最多 6 层（38%） */
  getGrazePenetrationPct() {
    if (this.trait !== 'graze') return 0;
    const p = TRAIT_PARAMS.graze;
    return p.basePenetrationPct + p.penetrationStepPct * Math.min(this.traitStacks, p.maxStacks);
  }

  /** 特性状态（给前端展示与客户端状态同步） */
  traitView() {
    if (!this.trait) return null;
    const def = HERO_TRAITS[this.trait];
    const p = TRAIT_PARAMS[this.trait];
    let stacks = this.traitStacks;
    let note = '';
    if (this.trait === 'ironwall') {
      note = `格挡 ${this.getBlockValue()}`;
    } else if (this.trait === 'guard') {
      const k = Math.min(stacks + 1, p.maxStacks);
      const reduction = Math.min(p.maxReduction, p.baseReduction + p.stepReduction * (k - 1));
      const nextMult = Math.max(1, CRIT_MULT - reduction);
      const guardNote = nextMult <= 1 ? '免疫暴击' : `受暴击降为${fmtNumber(nextMult)}`;
      note = this.guardBlessed || this.guardBlessingActive ? `庇佑待发：下一次行动必定效果超群 · ${guardNote}` : guardNote;
    } else if (this.trait === 'graze') {
      note = `穿透 ${this.getGrazePenetrationPct()}% · 攻击 +${stacks * p.attackStep}`;
    } else if (this.trait === 'arcane') {
      note = `技能 +${Math.round(p.skillStep * stacks * 100)}% · 技能暴击 ${Math.round(this.getSkillCritChance() * 100)}%`;
    } else if (this.trait === 'frenzy') {
      stacks = this.getFrenzyLayers();
      const prof = this.getCritProfile();
      note = `暴击 ${fmtNumber(prof.chance * 100)}% ×${fmtNumber(prof.mult, 3)}`;
    } else if (this.trait === 'grace') {
      note = `治疗 +${Math.round(p.healStep * stacks * 100)}%`;
    } else if (this.trait === 'deadly') {
      note = `攻击 ×${p.attackMultiplier}`;
    }
    return {
      id: this.trait,
      name: def.name,
      desc: def.desc,
      stacks,
      max_stacks: p.maxStacks,
      note,
      blessed: this.trait === 'guard' && (this.guardBlessed || this.guardBlessingActive),
    };
  }

  /** 发给客户端的公开视图 */
  toView() {
    return {
      name: this.name,
      health: Math.max(0, this.health),
      initial_health: this.initialHealth,
      health_lost: this.healthLost,
      attack_power: this.getAttack(),
      gold: this.gold,
      skill: { ...this.skill },
      cool_down: this.coolDown,
      num: this.num,
      trait: this.traitView(),
    };
  }

  /** 购买装备；不消耗行动，不限购买次数 */
  buy(index) {
    if (!Number.isInteger(index) || index < 0 || index >= EQUIPMENT_POOL.length) {
      return { ok: false, error: '没有这件装备' };
    }
    const item = EQUIPMENT_POOL[index];
    if (this.gold < item.price) return { ok: false, error: '金币不足' };
    this.gold -= item.price;
    this.attackPower += item.attack_bonus;
    if (item.health_bonus) this.health += item.health_bonus;
    this.purchases[index] += 1;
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
  const fighter = new Fighter(h.name, h.health, h.attack_power, s, h.trait);
  fighter.skillIndex = skillIndex;
  return fighter;
}

function randInt(min, max, rng) {
  return Math.floor(rng() * (max - min + 1)) + min;
}

function fmtNumber(n, digits = 2) {
  return String(Number(n.toFixed(digits)));
}

/** 圣骑士是否有可用的「庇佑」：回合开始时启用的庇佑，或回合外直接设置的待发庇佑 */
function hasBlessing(f) {
  if (f.trait !== 'guard') return false;
  if (f.guardBlessingActive) return true;
  return !f.guardRoundActive && f.guardBlessed;
}

/** 消耗庇佑：返回本次行动是否因此触发「效果超群」（收益 ×1.5） */
function consumeBlessing(f) {
  if (!hasBlessing(f)) return false;
  if (f.guardBlessingActive) f.guardBlessingActive = false;
  else f.guardBlessed = false;
  return true;
}

/** 计算一次普攻的原始伤害与暴击结果（不处理格挡；守护的层数在伤害真正命中后再累加） */
function rollBasicAttack(attacker, defender, rng) {
  const atk = attacker.getAttack();
  const lo = Math.ceil(atk * ATTACK_MIN_RATE);
  let damage = randInt(Math.min(lo, atk), atk, rng);
  const profile = attacker.getCritProfile();
  // 庇佑不改变暴击判定，只让本次普攻/格挡反击必定「效果超群」并与暴击叠加
  const superEffective = consumeBlessing(attacker);
  const critRoll = rng() < profile.chance;
  let crit = false;
  let critImmune = false;
  let critMult = 1;
  let guardK = 0;

  if (critRoll) {
    if (defender && defender.trait === 'guard') {
      const gp = TRAIT_PARAMS.guard;
      guardK = Math.min(defender.traitStacks + 1, gp.maxStacks);
      const reduction = Math.min(gp.maxReduction, gp.baseReduction + gp.stepReduction * (guardK - 1));
      critMult = Math.max(1, profile.mult - reduction);
      if (critMult > 1) crit = true;
      else critImmune = true;
    } else {
      critMult = profile.mult;
      crit = true;
    }
  }
  const mult = (crit ? critMult : 1) * (superEffective ? SUPER_EFFECTIVE_MULT : 1);
  if (mult !== 1) damage = Math.round(damage * mult);
  return { damage, crit, critImmune, critMult, guardK, superEffective };
}

/** 伤害技能的暴击判定：只有法师有技能暴击率；暴击倍率可被圣骑士的守护削弱；庇佑使本次必定效果超群 */
function rollSkillAttack(attacker, defender, rng, chance) {
  const base = Math.round(attacker.skill.damage * (1 + attacker.getArcaneBonus()));
  const superEffective = consumeBlessing(attacker);
  const roll = { damage: base, crit: false, critImmune: false, critMult: 1, guardK: 0, superEffective };
  // 没有技能暴击率的英雄不掷骰，随机序列与其他英雄保持一致
  if (chance > 0 && rng() < chance) {
    if (defender && defender.trait === 'guard') {
      const gp = TRAIT_PARAMS.guard;
      roll.guardK = Math.min(defender.traitStacks + 1, gp.maxStacks);
      const reduction = Math.min(gp.maxReduction, gp.baseReduction + gp.stepReduction * (roll.guardK - 1));
      roll.critMult = Math.max(1, CRIT_MULT - reduction);
      if (roll.critMult > 1) roll.crit = true;
      else roll.critImmune = true;
    } else {
      roll.critMult = CRIT_MULT;
      roll.crit = true;
    }
  }
  const mult = (roll.crit ? roll.critMult : 1) * (superEffective ? SUPER_EFFECTIVE_MULT : 1);
  if (mult !== 1) roll.damage = Math.round(base * mult);
  return roll;
}

/** 暴击战报后缀 */
function critNoteOf(roll) {
  if (roll.crit) {
    if (roll.guardK) return `（⚡ 暴击 ×${fmtNumber(roll.critMult)}，守护削弱）`;
    return '（⚡ 暴击）';
  }
  if (roll.critImmune) return '（守护免疫暴击）';
  return '';
}

/** 「效果超群」战报后缀 */
function superNoteOf(roll) {
  return roll.superEffective ? `（✨ 效果超群 ×${fmtNumber(SUPER_EFFECTIVE_MULT)}）` : '';
}

/** 圣骑士受到暴击命中后累加守护层数，并获得一次可在后续回合使用的庇佑 */
function addGuardStack(defender, roll) {
  if (roll.guardK && defender.trait === 'guard') {
    defender.traitStacks = Math.min(TRAIT_PARAMS.guard.maxStacks, defender.traitStacks + 1);
    // 庇佑是待触发的强化状态，不叠加次数；已有可用的庇佑时不会额外储存第二层。
    if (!defender.guardBlessingActive) defender.guardBlessed = true;
    return true;
  }
  return false;
}

function guardBlessingNote(gained) {
  return gained ? '；获得「庇佑」，下一次行动必定「效果超群」（收益 ×1.5）' : '';
}

function guardAttackEventFields(roll, gainedBlessing = false) {
  const fields = {};
  if (roll.guardK || gainedBlessing) {
    fields.critMult = roll.critMult;
    fields.guardBlessed = gainedBlessing;
  }
  if (roll.superEffective) fields.superEffective = true;
  return fields;
}

/** 游侠每次实际触发穿隙后累加层数 */
function addGrazeStack(attacker) {
  if (attacker.trait !== 'graze') return null;
  const p = TRAIT_PARAMS.graze;
  const beforeStacks = attacker.traitStacks;
  const beforePct = attacker.getGrazePenetrationPct();
  const beforeAttack = attacker.getAttack();
  if (attacker.traitStacks < p.maxStacks) {
    attacker.traitStacks += 1;
    attacker.attackPower += p.attackStep;
  }
  const afterStacks = attacker.traitStacks;
  const afterPct = attacker.getGrazePenetrationPct();
  const afterAttack = attacker.getAttack();
  return {
    increased: afterStacks > beforeStacks,
    beforeStacks,
    afterStacks,
    maxStacks: p.maxStacks,
    beforePct,
    afterPct,
    beforeAttack,
    afterAttack,
    attackGain: afterAttack - beforeAttack,
  };
}

/** 把穿隙的叠层结果写进战报，明确区分本次穿透率与触发后的后续穿透率 */
function grazeGrowthNote(growth) {
  if (!growth) return '';
  if (growth.increased) {
    const attack = growth.attackGain > 0 ? `，攻击力 +${growth.attackGain}` : '';
    return `；「穿隙」叠至 ${growth.afterStacks}/${growth.maxStacks} 层${attack}，后续穿透率 ${growth.beforePct}% → ${growth.afterPct}%`;
  }
  return `；「穿隙」已达 ${growth.maxStacks} 层上限（穿透率维持 ${growth.afterPct}%，攻击力不再增加）`;
}

/** 穿隙伤害拆解：未被格挡的溢出部分 + 被格挡部分按当前穿透率四舍五入取整 */
function computeGrazeDamage(attacker, damage, blockValue) {
  const blocked = Math.min(damage, blockValue);
  const overflow = Math.max(0, damage - blockValue);
  const penetrationPct = attacker.getGrazePenetrationPct();
  const penetrated = Math.round(blocked * penetrationPct / 100);
  return { blocked, overflow, penetrated, penetrationPct, effective: overflow + penetrated };
}

/** 治疗量计算：奥术专注只增幅技能（含沐浴神光回血），不增幅通用恢复；圣疗同时增幅恢复与技能治疗 */
function healAmount(fighter, base, isSkill = false) {
  let mult = 1;
  if (fighter.trait === 'grace') mult += fighter.getGraceBonus();
  else if (isSkill && fighter.trait === 'arcane') mult += fighter.getArcaneBonus();
  return Math.round(base * mult);
}

/** 施加治疗；游戏没有生命上限，直接加到当前生命并返回回复量 */
function applyHeal(fighter, amount) {
  const healed = Math.max(0, amount);
  fighter.health += healed;
  return healed;
}

/** 结算实际扣血并累计已损失生命；回血与加装不会减少该累计值 */
function applyDamage(fighter, amount) {
  const damage = Math.max(0, amount);
  fighter.health -= damage;
  fighter.healthLost += damage;
  return damage;
}

/**
 * 结算一回合（双方行动已写入 currentAction），同时产出：
 *   - lines: 战报文本（复盘 / 日志用）
 *   - events: 结构化事件（前端像素战斗舞台按顺序演出用）
 * 事件里 actor / target 为玩家下标（0 = a，1 = b）。
 * @param {Fighter} a 玩家0
 * @param {Fighter} b 玩家1
 * @param {() => number} rng 可注入随机源，便于测试
 * @param {[string, string]} [labels] 战报中可区分的双方称呼，默认使用英雄名
 */
export function resolveRoundDetailed(a, b, rng = Math.random, labels = []) {
  const lines = [];
  const events = [];
  const pairs = [
    [a, b, 0, 1],
    [b, a, 1, 0],
  ];
  const labelOf = (fighter, idx) => labels?.[idx] || fighter.name;

  // 1. 回合开始时确定「是否被攻击」和格挡状态（只有普攻或伤害技能会打断祈福/恢复）
  for (const f of [a, b]) {
    const act = f.currentAction;
    const actIndex = ACTIONS.indexOf(act);
    if (actIndex >= 0) {
      if (f.coolDown <= 0) f.skillReadyRounds += 1;
      f.actionHistory.push(act);
      f.actionCounts[actIndex] += 1;
    }
  }
  for (const pair of pairs) pair[0].wasAttacked = false;
  for (const f of [a, b]) {
    f.guardBlessingActive = f.trait === 'guard' && f.guardBlessed;
    f.guardRoundActive = true;
    // 本回合新获得的庇佑只进入待发状态，不能反过来强化同回合已经选定的行动。
    f.guardBlessed = false;
  }
  for (const [me, opp] of pairs) {
    me.isBlocking = me.currentAction === 'block';
    const oppUsesDamagingSkill = opp.currentAction === 'skill' && opp.skill.damage > 0;
    if (opp.currentAction === 'attack' || oppUsesDamagingSkill) {
      me.wasAttacked = true;
    }
  }

  /** 格挡成功后的反击：格挡者立刻打出一记普攻（不可再被格挡） */
  function counterAttack(blocker, originalAttacker, blockerIdx, attackerIdx) {
    const blockerLabel = labelOf(blocker, blockerIdx);
    const attackerLabel = labelOf(originalAttacker, attackerIdx);
    const roll = rollBasicAttack(blocker, originalAttacker, rng);
    // 战士「铁壁」：每层使自己的格挡反击伤害 +15%
    let counterNote = '';
    if (blocker.trait === 'ironwall') {
      const p = TRAIT_PARAMS.ironwall;
      const stacks = Math.min(blocker.traitStacks, p.maxStacks);
      if (stacks > 0) {
        const bonus = p.counterDamageStep * stacks;
        roll.damage = Math.round(roll.damage * (1 + bonus));
        counterNote = `（铁壁 ${stacks} 层：反击伤害 +${Math.round(bonus * 100)}%）`;
      }
    }
    const gainedBlessing = addGuardStack(originalAttacker, roll);
    applyDamage(originalAttacker, roll.damage);
    const note = critNoteOf(roll) + superNoteOf(roll);
    lines.push(`⚔️ ${blockerLabel} 格挡反击，对 ${attackerLabel} 造成 ${roll.damage} 点伤害${note}${counterNote}${guardBlessingNote(gainedBlessing)}`);
    events.push({
      type: 'attack',
      actor: blockerIdx,
      target: attackerIdx,
      damage: roll.damage,
      crit: roll.crit,
      outcome: 'counter',
      ...guardAttackEventFields(roll, gainedBlessing),
    });
  }

  // 2. 依次结算双方行动
  for (const [me, opp, meIdx, oppIdx] of pairs) {
    const act = me.currentAction;
    const meLabel = labelOf(me, meIdx);
    const oppLabel = labelOf(opp, oppIdx);

    if (act === 'attack') {
      const roll = rollBasicAttack(me, opp, rng);
      const note = critNoteOf(roll) + superNoteOf(roll);

      if (opp.isBlocking) {
        const bv = opp.getBlockValue();
        if (roll.damage < bv) {
          lines.push(`🗡️ ${meLabel} 攻击 ${oppLabel}，攻击威力 ${roll.damage} 点${note}`);
          if (me.trait === 'graze') {
            const graze = computeGrazeDamage(me, roll.damage, bv);
            const gainedBlessing = addGuardStack(opp, roll);
            const growth = addGrazeStack(me);
            applyDamage(opp, graze.effective);
            lines.push(`🛡️ ${oppLabel} 的格挡值为 ${bv}，挡下 ${graze.blocked} 点；${meLabel} 的「穿隙」以 ${graze.penetrationPct}% 穿透 ${graze.penetrated} 点，最终对 ${oppLabel} 造成 ${graze.effective} 点伤害${grazeGrowthNote(growth)}${guardBlessingNote(gainedBlessing)}`);
            events.push({
              type: 'attack', actor: meIdx, target: oppIdx, damage: roll.damage, crit: roll.crit,
              outcome: 'graze', fullBlock: true, block: bv, blocked: graze.blocked, overflow: graze.overflow,
              penetrated: graze.penetrated, penetrationPct: graze.penetrationPct, effective: graze.effective,
              grazeGrowth: growth,
              ...guardAttackEventFields(roll, gainedBlessing),
            });
          } else {
            // 完全格挡成功：对方攻击触发了暴击判定时，圣骑士同样叠加守护并获得庇佑
            const gainedBlessing = addGuardStack(opp, roll);
            lines.push(`🛡️ ${oppLabel} 完全格挡，实际受到 0 点伤害${guardBlessingNote(gainedBlessing)}`);
            events.push({
              type: 'attack', actor: meIdx, target: oppIdx, damage: roll.damage, crit: roll.crit,
              outcome: 'fullBlock', block: bv,
              ...guardAttackEventFields(roll, gainedBlessing),
            });
          }

          // 战士「铁壁」：完全格挡后格挡值成长
          if (opp.trait === 'ironwall') {
            const p = TRAIT_PARAMS.ironwall;
            if (opp.traitStacks < p.maxStacks) {
              opp.traitStacks += 1;
              lines.push(`🧱 ${oppLabel} 的「铁壁」更坚固：格挡值提升至 ${opp.getBlockValue()}`);
            }
          }
          // 格挡者立刻造成一次普攻
          counterAttack(opp, me, oppIdx, meIdx);
        } else if (roll.damage === bv) {
          lines.push(`🗡️ ${meLabel} 攻击 ${oppLabel}，攻击威力 ${roll.damage} 点${note}`);
          if (me.trait === 'graze') {
            const graze = computeGrazeDamage(me, roll.damage, bv);
            const gainedBlessing = addGuardStack(opp, roll);
            const growth = addGrazeStack(me);
            applyDamage(opp, graze.effective);
            lines.push(`⚖️ ${meLabel} 的攻击威力与 ${oppLabel} 的格挡势均力敌：不触发格挡反击；但「穿隙」以 ${graze.penetrationPct}% 穿透 ${graze.penetrated} 点，最终对 ${oppLabel} 造成 ${graze.effective} 点伤害${grazeGrowthNote(growth)}${guardBlessingNote(gainedBlessing)}`);
            events.push({
              type: 'attack', actor: meIdx, target: oppIdx, damage: roll.damage, crit: roll.crit,
              outcome: 'graze', tie: true, block: bv, blocked: graze.blocked, overflow: graze.overflow,
              penetrated: graze.penetrated, penetrationPct: graze.penetrationPct, effective: graze.effective,
              grazeGrowth: growth,
              ...guardAttackEventFields(roll, gainedBlessing),
            });
          } else {
            lines.push(`⚖️ ${meLabel} 的攻击威力 ${roll.damage} 点${note}，与 ${oppLabel} 的格挡势均力敌：实际受到 0 点伤害，也没有格挡反击`);
            events.push({
              type: 'attack', actor: meIdx, target: oppIdx, damage: roll.damage, crit: roll.crit,
              outcome: 'tie', block: bv, effective: 0,
              ...guardAttackEventFields(roll),
            });
          }
        } else {
          const graze = me.trait === 'graze' ? computeGrazeDamage(me, roll.damage, bv) : null;
          const gainedBlessing = addGuardStack(opp, roll);
          const growth = graze ? addGrazeStack(me) : null;
          const eff = graze ? graze.effective : roll.damage - bv;
          applyDamage(opp, eff);
          lines.push(`🗡️ ${meLabel} 攻击 ${oppLabel}，攻击威力 ${roll.damage} 点${note}`);
          if (graze) {
            lines.push(`🛡️ ${oppLabel} 的格挡值为 ${bv}，挡下 ${graze.blocked} 点；${meLabel} 的「穿隙」以 ${graze.penetrationPct}% 穿透 ${graze.penetrated} 点，加上溢出 ${graze.overflow} 点，最终对 ${oppLabel} 造成 ${eff} 点伤害${grazeGrowthNote(growth)}${guardBlessingNote(gainedBlessing)}`);
            events.push({
              type: 'attack', actor: meIdx, target: oppIdx, damage: roll.damage, crit: roll.crit,
              outcome: 'graze', block: bv, blocked: graze.blocked, overflow: graze.overflow,
              penetrated: graze.penetrated, penetrationPct: graze.penetrationPct, effective: eff,
              grazeGrowth: growth,
              ...guardAttackEventFields(roll, gainedBlessing),
            });
          } else {
            lines.push(`🛡️ ${oppLabel} 格挡了 ${bv} 点伤害，实际受到 ${eff} 点伤害${guardBlessingNote(gainedBlessing)}`);
            events.push({
              type: 'attack', actor: meIdx, target: oppIdx, damage: roll.damage, crit: roll.crit,
              outcome: 'pierce', block: bv, effective: eff,
              ...guardAttackEventFields(roll, gainedBlessing),
            });
          }
        }
      } else {
        const gainedBlessing = addGuardStack(opp, roll);
        applyDamage(opp, roll.damage);
        lines.push(`🗡️ ${meLabel} 攻击 ${oppLabel}，造成 ${roll.damage} 点伤害${note}${guardBlessingNote(gainedBlessing)}`);
        events.push({
          type: 'attack', actor: meIdx, target: oppIdx, damage: roll.damage, crit: roll.crit,
          outcome: 'hit',
          ...guardAttackEventFields(roll, gainedBlessing),
        });
      }
    } else if (act === 'skill') {
      // 使用技能：基础冷却 + 已使用次数（上限 SKILL_COOLDOWN_CAP），之后回合末统一 -1
      me.coolDown = Math.min(SKILL_COOLDOWN_CAP, me.skill.cool_down + me.num);
      me.num += 1;
      const arcaneBonus = me.getArcaneBonus();
      const skillNote = arcaneBonus > 0 ? `（奥术专注 +${Math.round(arcaneBonus * 100)}%）` : '';
      const skillCritChance = me.getSkillCritChance();

      if (me.skill.heal > 0) {
        // 治疗技能：法师暴击或圣骑士庇佑使本次治疗必定「效果超群」×1.5；不触发圣骑士的守护
        let amount = healAmount(me, me.skill.heal, true);
        const blessedSuper = consumeBlessing(me);
        const superEffective = blessedSuper || (skillCritChance > 0 && rng() < skillCritChance);
        if (superEffective) amount = Math.round(amount * SUPER_EFFECTIVE_MULT);
        const healed = applyHeal(me, amount);
        const critNote = superEffective ? `（✨ 效果超群 ×${fmtNumber(SUPER_EFFECTIVE_MULT)}）` : '';
        lines.push(`💖 ${meLabel} 使用【${me.skill.name}】，回复 ${healed} 点生命${skillNote}${critNote}`);
        events.push({
          type: 'skill', actor: meIdx, target: meIdx, skill: me.skill.name,
          damage: 0, heal: healed, superEffective,
        });
        if (me.trait === 'arcane' && me.traitStacks < TRAIT_PARAMS.arcane.maxStacks) me.traitStacks += 1;
        if (me.trait === 'grace' && me.traitStacks < TRAIT_PARAMS.grace.maxStacks) me.traitStacks += 1;
      } else {
        // 伤害技能：法师有技能暴击判定，暴击倍率会被圣骑士的守护削弱，并可触发守护；
        // 庇佑使本次必定「效果超群」×1.5，可与暴击叠加（×1.5 ×1.5）
        const roll = rollSkillAttack(me, opp, rng, skillCritChance);
        const gainedBlessing = addGuardStack(opp, roll);
        applyDamage(opp, roll.damage);
        const critNote = critNoteOf(roll) + superNoteOf(roll);
        lines.push(`🎇 ${meLabel} 使用【${me.skill.name}】，对 ${oppLabel} 造成 ${roll.damage} 点伤害${skillNote}${critNote}${guardBlessingNote(gainedBlessing)}`);
        events.push({
          type: 'skill', actor: meIdx, target: oppIdx, skill: me.skill.name, damage: roll.damage,
          crit: roll.crit, critMult: roll.critMult, superEffective: roll.superEffective,
          guardBlessed: gainedBlessing,
        });
        if (me.trait === 'arcane' && me.traitStacks < TRAIT_PARAMS.arcane.maxStacks) me.traitStacks += 1;
      }
    } else if (act === 'pray') {
      if (me.wasAttacked) {
        lines.push(`🍀 ${meLabel} 的祈福被打断！`);
        events.push({ type: 'pray', actor: meIdx, success: false });
      } else {
        const superEffective = consumeBlessing(me);
        const mult = superEffective ? SUPER_EFFECTIVE_MULT : 1;
        const superNote = superEffective ? `（✨ 效果超群 ×${fmtNumber(SUPER_EFFECTIVE_MULT)}）` : '';
        const gold = Math.round(100 * mult);
        me.gold += gold;
        if (rng() < 0.5) {
          const attackGain = Math.round(10 * mult);
          me.attackPower += attackGain;
          lines.push(`🍀 ${meLabel} 祈福成功：金币 +${gold}，攻击 +${attackGain}${superNote}`);
          events.push({
            type: 'pray', actor: meIdx, success: true, gold, bonus: 'attack', attack: attackGain,
            ...(superEffective ? { superEffective: true } : {}),
          });
        } else {
          const healthGain = Math.round(150 * mult);
          me.health += healthGain;
          lines.push(`🍀 ${meLabel} 祈福成功：金币 +${gold}，生命 +${healthGain}${superNote}`);
          events.push({
            type: 'pray', actor: meIdx, success: true, gold, bonus: 'health', health: healthGain,
            ...(superEffective ? { superEffective: true } : {}),
          });
        }
      }
    } else if (act === 'heal') {
      if (me.wasAttacked) {
        lines.push(`💔 ${meLabel} 的恢复被打断！`);
        events.push({ type: 'heal', actor: meIdx, success: false });
      } else {
        const superEffective = consumeBlessing(me);
        let amount = healAmount(me, HEAL_ACTION, false);
        if (superEffective) amount = Math.round(amount * SUPER_EFFECTIVE_MULT);
        const healed = applyHeal(me, amount);
        const superNote = superEffective ? `（✨ 效果超群 ×${fmtNumber(SUPER_EFFECTIVE_MULT)}）` : '';
        lines.push(`💖 ${meLabel} 恢复 ${healed} 点生命${superNote}`);
        events.push({
          type: 'heal', actor: meIdx, success: true, value: healed,
          ...(superEffective ? { superEffective: true } : {}),
        });
        if (me.trait === 'grace' && me.traitStacks < TRAIT_PARAMS.grace.maxStacks) me.traitStacks += 1;
      }
    } else if (act === 'block') {
      lines.push(`🛡️ ${meLabel} 摆出了防御姿态`);
      events.push({ type: 'block', actor: meIdx });
    }
  }

  // 3. 回合结束清理
  for (const f of [a, b]) {
    f.wasAttacked = false;
    f.isBlocking = false;
    f.currentAction = null;
    f.coolDown = Math.max(0, f.coolDown - 1);
    if (f.trait === 'guard' && f.guardBlessingActive) f.guardBlessed = true;
    f.guardBlessingActive = false;
    f.guardRoundActive = false;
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
 * labels 可选 [座位0称呼, 座位1称呼]（与 resolveRoundDetailed 一致，通常为「玩家名（英雄）」），
 * 这样双方英雄同名时播报不会混淆「狂战士 击败了 狂战士」。
 * 返回 { type: 'win' | 'draw' | 'mutual', winner?: 'a' | 'b', reason: string }
 */
export function judgeRound(a, b, round, labels = []) {
  const labelOf = (fighter, seat) => labels?.[seat] || fighter.name;
  const aLabel = labelOf(a, 0);
  const bLabel = labelOf(b, 1);
  const aDead = a.health <= 0;
  const bDead = b.health <= 0;
  if (aDead && bDead) {
    return { type: 'mutual', reason: '双方同归于尽，玉石俱焚' };
  }
  if (aDead) return { type: 'win', winner: 'b', reason: `${bLabel} 击败了 ${aLabel}` };
  if (bDead) return { type: 'win', winner: 'a', reason: `${aLabel} 击败了 ${bLabel}` };
  if (round >= MAX_ROUNDS) {
    const ra = Math.max(0, a.health) / Math.max(1, a.initialHealth);
    const rb = Math.max(0, b.health) / Math.max(1, b.initialHealth);
    if (ra > rb + 1e-9) {
      return { type: 'win', winner: 'a', reason: `${MAX_ROUNDS} 回合结束，${aLabel} 以血量比例优势获胜` };
    }
    if (rb > ra + 1e-9) {
      return { type: 'win', winner: 'b', reason: `${MAX_ROUNDS} 回合结束，${bLabel} 以血量比例优势获胜` };
    }
    return { type: 'draw', reason: `${MAX_ROUNDS} 回合结束，双方血量比例相同，平局` };
  }
  return null;
}

export const RULES_TEXT = [
  '每回合双方同时秘密选择一项行动：攻击 / 技能 / 祈福 / 恢复 / 格挡，双方都提交后一起结算。',
  '攻击：造成 [攻击力×80%（向上取整）, 攻击力] 的随机伤害，有 30% 基础暴击率（伤害 ×1.5）。',
  '技能：伤害技能造成固定伤害并无视格挡；治疗技能「沐浴神光」回复 220 生命，不打断对手的祈福或恢复。使用后进入冷却，每多用一次冷却 +1（冷却上限 5 回合，达到上限后不再增加）。除法师外技能不会暴击；法师的技能另有暴击判定：基础 20%，每层「奥术专注」再 +4%（最高 44%）。伤害技能暴击时伤害 ×1.5，暴击倍率会被圣骑士的守护削弱，并可触发圣骑士的守护与庇佑；治疗技能暴击称「效果超群」，治疗量 ×1.5，且不触发圣骑士的守护。圣骑士的「庇佑」会让下一次行动（包括技能）也必定「效果超群」。',
  '祈福：金币 +100，并有 50% 概率攻击 +10、50% 概率生命 +150；恢复：回复 250 生命。二者只有被对手选择普攻或伤害技能时才会被打断，纯治疗技能不会打断。游戏没有生命上限，治疗可以超过初始生命。「效果超群」时祈福收益 ×1.5（金币 +150、攻击 +15 或生命 +225），恢复 ×1.5（回复 375）。',
  '格挡：抵挡最多 225 点普攻伤害（战士「铁壁」更高）；伤害低于格挡值时，被攻击方完全格挡，格挡者立刻打出一次普攻反击；伤害恰好等于格挡值时称为「势均力敌」，被攻击方不扣血且不触发反击；伤害高于格挡值时，被攻击方只承受超出部分。完全格挡成功且对方的攻击触发了暴击判定时，圣骑士同样叠加守护并获得「庇佑」。',
  '购买装备：花费金币永久提升攻击 / 生命，不消耗行动、不限购买次数，战斗中随时可买。',
  '英雄特性（可成长）：铁壁每次完全格挡 +1 层（最多 3 层），每层使格挡值 +10（245 起，最高 275）且自己的格挡反击伤害 +15%；守护受到命中暴击（含法师的技能暴击）后获得「庇佑」并叠加守护：每层所受暴击倍率 −0.25，最多 4 层（累计 −0.25、−0.50、−0.75、−1.00），最终按 max(1, 攻击者当前暴击倍率 − 守护减免) 结算；完全格挡成功且敌方攻击触发暴击判定时同样叠加守护并获得庇佑；庇佑会保留到后续回合，使下一次行动必定「效果超群」（对普攻/格挡反击、伤害或治疗技能、恢复、祈福都生效，被打断的祈福/恢复不消耗庇佑）：该次收益 ×1.5，普攻/反击/伤害技能的效果超群可与暴击叠加（×1.5 ×1.5）；穿隙在对手选择格挡时触发（包括完全格挡与势均力敌），实际伤害 = 溢出部分 + 四舍五入(被格挡部分 × 当前穿透率)，初始穿透 20%，每次触发 +3 个百分点且攻击力 +3（最多 6 层，最高穿透 38%）；未格挡不触发也不叠层；奥术专注每次施法提高后续技能效果（含技能治疗，不含通用恢复），同时技能获得 20% 暴击几率、每层再 +4%（最高 44%）；狂怒按累计已损失生命 / 初始生命叠层（每 10% 一层，永久保留，最多 20 层，每层暴击率 +2%、暴击倍率 +0.04）；圣疗每次成功治疗提高后续治疗（恢复与治疗技能都生效）；致命攻击力 +10%。',
  '30 回合仍未分胜负则按「当前生命 / 初始生命」的比例判定；血量归零则落败，双方同时归零为「玉石俱焚」。',
];
