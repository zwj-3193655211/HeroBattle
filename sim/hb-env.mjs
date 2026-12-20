// sim/hb-env.mjs - HeroBattle 无界面训练环境（复用 game.mjs 的权威规则，零第三方依赖）
//
// 设计：
//   - 双座位同时选动作：step([seat0动作, seat1动作])，两个动作都写好后一起进入
//     resolveRoundDetailed 结算（与网页对战完全同一套规则代码）。
//   - 每个动作可以是 'attack' | 'skill' | 'pray' | 'heal' | 'block'（或 0..4 下标），
//     也可以是对象 { action, buy: 0, buys: [0, 0] }：
//     买装备不消耗行动，在回合结算前按顺序购买，支持同一件重复买（不限购）。
//   - reset/step 都支持传入固定 seed，便于用固定种子做可复现的评估。
//
// 用法（Node 内直接引用）：
//   import { HeroBattleEnv, ACTIONS, FEATURE_NAMES } from './sim/hb-env.mjs';
//   const env = new HeroBattleEnv();
//   const obs = env.reset({ heroes: [2, 5], skills: [0, 2], seed: 42 });
//   const out = env.step(['attack', 'block']);
//
// 用法（作为 Python 训练进程的子进程 worker）：
//   node sim/hb-env.mjs --worker
//   stdin 每行一个 JSON 命令，stdout 每行一个 JSON 响应：
//     {"cmd":"reset","heroes":[2,5],"skills":[0,2],"seed":42}
//     {"cmd":"step","actions":["attack",{"action":"block","buys":[0]}],"compact":true}
//     {"cmd":"vec_reset","seeds":[1,2,3]}
//     {"cmd":"vec_reset","indices":[0],"seeds":[99],"heroes":[[2,5]],"skills":[[0,2]]}
//     {"cmd":"vec_step","actions":[["attack","block"],["skill","pray"]]}
//   compact 响应包含：done, round, winner, result, rewards, obs[2][41], mask[2][5], buyMask[2][NUM_ITEMS], events
//   加 "compact": false 可得到完整快照（self/opp/lines）。

import readline from 'node:readline';
import { fileURLToPath } from 'node:url';
import {
  ACTIONS,
  HERO_POOL,
  SKILL_LIST,
  EQUIPMENT_POOL,
  HERO_TRAITS,
  TRAIT_PARAMS,
  MAX_ROUNDS,
  createFighter,
  resolveRoundDetailed,
  judgeRound,
} from '../game.mjs';

// 仅用于隔离规则实验；生产服务不加载本模块，未设置环境变量时继续使用 game.mjs 原值。
const TITAN_HEALTH_ENV = 'HB_SIM_TITAN_HEALTH';
const ruleOverrides = {};
function applySimRuleOverrides() {
  const raw = process.env[TITAN_HEALTH_ENV];
  if (raw === undefined || raw === '') return;
  const value = Number(raw);
  if (!Number.isInteger(value) || value <= 0) {
    throw new Error(`${TITAN_HEALTH_ENV} 必须是正整数，收到：${raw}`);
  }
  const titan = EQUIPMENT_POOL.find((item) => item.name === '泰坦之心');
  if (!titan) throw new Error('game.mjs 中找不到泰坦之心');
  titan.health_bonus = value;
  ruleOverrides.titan_health = value;
}
applySimRuleOverrides();

export const ACTION_LIST = [...ACTIONS];
export const ACTION_INDEX = Object.fromEntries(ACTIONS.map((a, i) => [a, i]));
export const NUM_ACTIONS = ACTIONS.length;
export const NUM_ITEMS = EQUIPMENT_POOL.length;
export const TRAIT_IDS = Object.keys(HERO_TRAITS);
export const RULE_OVERRIDES = Object.freeze({ ...ruleOverrides });

/** 线性同余随机源：reset 传入同一 seed 时整局完全可复现 */
export function makeRng(seed) {
  let s = (Number(seed) >>> 0) || 0x9e3779b9;
  return () => {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    return s / 4294967296;
  };
}

const clamp01 = (v) => Math.max(0, Math.min(1, v));

/**
 * 旧 39 维布局保持不动，兼容已经训练和导出的权重。
 * 新的技能可用标记追加在末尾：coolDown === 0 时为 1，否则为 0。
 */
const SIDE_FEATURE_NAMES = [
  'hp_ratio',
  'atk_norm',
  'max_hp_norm',
  'gold_norm',
  'skill_cd_norm',
  'skill_num_norm',
  'skill_dmg_norm',
  'skill_heal_norm',
  'block_norm',
  'crit_chance',
  'crit_mult_norm',
  'trait_stacks_norm',
  ...TRAIT_IDS.map((id) => `trait_${id}`),
];
export const LEGACY_FEATURE_NAMES = [
  ...SIDE_FEATURE_NAMES.map((n) => `self_${n}`),
  ...SIDE_FEATURE_NAMES.map((n) => `opp_${n}`),
  'round_norm',
];
/** 2026-12-20 最终规则调整前的 41 维布局，旧权重按特征名投影到当前布局。 */
export const V41_FEATURE_NAMES = [
  ...LEGACY_FEATURE_NAMES,
  'self_skill_ready',
  'opp_skill_ready',
];
/** 每回合模型最多连续决定的购买次数（游戏规则本身不限次数）。 */
export const MAX_BUYS_PER_ROUND = 4;
const SIDE_HISTORY_FEATURE_NAMES = [
  ...ACTIONS.map((a) => `last_action_${a}`),
  ...ACTIONS.map((a) => `action_rate_${a}`),
  'skill_cast_rate',
  ...EQUIPMENT_POOL.map((_, i) => `equip_${i}`),
  'buy_count_norm',
  ...SKILL_LIST.map((_, i) => `skill_${i}`),
];
export const FEATURE_NAMES = [
  ...V41_FEATURE_NAMES,
  ...SIDE_HISTORY_FEATURE_NAMES.map((n) => `self_${n}`),
  ...SIDE_HISTORY_FEATURE_NAMES.map((n) => `opp_${n}`),
  'self_buy_slot_norm',
];
export const FEATURE_SIZE = FEATURE_NAMES.length;
export const BUY_SLOT_FEATURE_INDEX = FEATURE_NAMES.indexOf('self_buy_slot_norm');

function traitStackNorm(f) {
  if (!f.trait) return 0;
  const p = TRAIT_PARAMS[f.trait];
  const stacks = f.trait === 'frenzy' ? f.getFrenzyLayers() : f.traitStacks;
  return p.maxStacks > 0 ? clamp01(stacks / p.maxStacks) : 0;
}

function sideFeatures(f) {
  const profile = f.getCritProfile();
  const trait = f.trait || '';
  return [
    Math.max(0, f.health / Math.max(1, f.initialHealth)),
    f.getAttack() / 300,
    // 兼容旧权重字段名：游戏已无生命上限，此槽改存当前生命的规模
    Math.max(0, f.health) / 2500,
    f.gold / 1500,
    Math.min(1, f.coolDown / 10),
    Math.min(1, f.num / 10),
    (f.skill.damage || 0) / 200,
    (f.skill.heal || 0) / 250,
    f.getBlockValue() / 300,
    profile.chance,
    profile.mult / 2,
    traitStackNorm(f),
    ...TRAIT_IDS.map((id) => (trait === id ? 1 : 0)),
  ];
}

function skillReady(f) {
  return f.coolDown <= 0 ? 1 : 0;
}

/**
 * 对手/自身历史特征（27 项/侧）：最近行动、累计行动占比、技能就绪释放率、
 * 已购装备件数、累计购买数、技能 one-hot。缺省时全部取 0，保持旧对象可兼容。
 */
function sideHistoryFeatures(f) {
  const history = Array.isArray(f.actionHistory) ? f.actionHistory : [];
  const rounds = history.length;
  const denom = Math.max(1, rounds);
  const counts = Array.isArray(f.actionCounts) ? f.actionCounts : [];
  const last = rounds > 0 ? history[rounds - 1] : null;
  const purchases = Array.isArray(f.purchases) ? f.purchases : [];
  const totalBuys = purchases.reduce((sum, value) => sum + (value || 0), 0);
  const skillReadyRounds = Math.max(1, Number(f.skillReadyRounds) || 0);
  const skillIndex = Number.isInteger(f.skillIndex) && f.skillIndex >= 0
    ? f.skillIndex
    : SKILL_LIST.findIndex((item) => item.name === f.skill?.name);
  return [
    ...ACTIONS.map((action) => (last === action ? 1 : 0)),
    ...ACTIONS.map((_, i) => clamp01((counts[i] || 0) / denom)),
    clamp01((Number(f.num) || 0) / skillReadyRounds),
    ...EQUIPMENT_POOL.map((_, i) => clamp01((purchases[i] || 0) / 5)),
    clamp01(totalBuys / 5),
    ...SKILL_LIST.map((_, i) => (skillIndex === i ? 1 : 0)),
  ];
}

/**
 * 由两名 Fighter 直接构造某座位视角的特征向量（训练环境与服务端 AI 共用）。
 * buySlot 为购买序列当前槽位（0 = 本回合第一次购买决策），用于让购买头区分
 * “第一件”与“买过之后的下一件”；普通动作决策与对局观测始终为 0。
 */
export function buildFeatures(self, opp, round = 1, buySlot = 0) {
  const slotNorm = buySlot > 0
    ? clamp01(buySlot / Math.max(1, MAX_BUYS_PER_ROUND - 1))
    : 0;
  return [
    ...sideFeatures(self),
    ...sideFeatures(opp),
    round / MAX_ROUNDS,
    skillReady(self),
    skillReady(opp),
    ...sideHistoryFeatures(self),
    ...sideHistoryFeatures(opp),
    slotNorm,
  ];
}

/**
 * 模型动作掩码（训练环境与服务端 AI 共用）。
 * 最后两回合（第 29、30 回合）不再向模型开放祈福：这两回合里祈福的 +100 金币与
 * +10 攻击已几乎无后续价值（末回合按血量比例判定），而其生命分支只有 150，
 * 严格弱于恢复的 250；第 29 回合买下的装备同样来不及在末回合发挥。
 */
export function buildActionMask(fighter, round = 1) {
  return ACTIONS.map((action) => {
    if (action === 'skill' && fighter.coolDown > 0) return 0;
    if (action === 'pray' && round >= MAX_ROUNDS - 1) return 0;
    return 1;
  });
}

function actionName(v) {
  if (typeof v === 'number' && Number.isInteger(v)) {
    const action = ACTIONS[v];
    if (!action) throw new Error(`动作下标无效：${v}`);
    return action;
  }
  return v;
}

function normalizeEntry(entry) {
  if (typeof entry === 'number' && Number.isInteger(entry)) {
    return { action: actionName(entry), buys: [] };
  }
  if (typeof entry === 'string') return { action: entry, buys: [] };
  if (entry && typeof entry === 'object') {
    const buys = [];
    if (entry.buy !== undefined && entry.buy !== null) buys.push(entry.buy);
    if (Array.isArray(entry.buys)) buys.push(...entry.buys);
    return { action: actionName(entry.action), buys };
  }
  throw new Error('动作格式无效（应为动作名、下标或 { action, buy/buys }）');
}

export class HeroBattleEnv {
  constructor() {
    this.fighters = null;
    this.heroes = null;
    this.skills = null;
    this.rng = Math.random;
    this.round = 1;
    this.done = false;
    this.result = null; // { type, winner: 0|1|null, reason }
    this.lastLines = [];
    this.lastEvents = [];
  }

  /** 当前获胜座位（0/1），平局或未结束为 null */
  get winner() {
    return this.result && this.result.winner !== null ? this.result.winner : null;
  }

  /**
   * 重置一局。
   * @param {{heroes?: [number, number], skills?: [number, number], seed?: number|string, rng?: () => number}} opts
   *   heroes / skills 省略时用随机源随机选择；传 seed 时随机结果可复现。
   */
  reset(opts = {}) {
    this.rng = typeof opts.rng === 'function'
      ? opts.rng
      : (opts.seed !== undefined ? makeRng(opts.seed) : Math.random);
    const rndInt = (n) => Math.floor(this.rng() * n);

    let heroes = opts.heroes;
    let skills = opts.skills;
    if (!heroes) heroes = [rndInt(HERO_POOL.length), rndInt(HERO_POOL.length)];
    if (!skills) skills = [rndInt(SKILL_LIST.length), rndInt(SKILL_LIST.length)];
    if (!Array.isArray(heroes) || heroes.length !== 2 || !heroes.every((i) => Number.isInteger(i) && i >= 0 && i < HERO_POOL.length)) {
      throw new Error('heroes 应为两个合法的英雄下标');
    }
    if (!Array.isArray(skills) || skills.length !== 2 || !skills.every((i) => Number.isInteger(i) && i >= 0 && i < SKILL_LIST.length)) {
      throw new Error('skills 应为两个合法的技能下标');
    }

    this.heroes = [heroes[0], heroes[1]];
    this.skills = [skills[0], skills[1]];
    this.fighters = [
      createFighter(this.heroes[0], this.skills[0]),
      createFighter(this.heroes[1], this.skills[1]),
    ];
    this.round = 1;
    this.done = false;
    this.result = null;
    this.lastLines = [];
    this.lastEvents = [];
    return this.observation();
  }

  /** 某座位当前模型动作掩码（1 可用 / 0 不可用） */
  actionMask(seat) {
    return buildActionMask(this.fighters[seat], this.round);
  }

  /** 某座位当前买得起的装备掩码 */
  buyMask(seat) {
    const f = this.fighters[seat];
    return EQUIPMENT_POOL.map((item) => (f.gold >= item.price ? 1 : 0));
  }

  /** 某座位的 96 维特征向量 */
  features(seat) {
    const f = this.fighters[seat];
    const o = this.fighters[1 - seat];
    return buildFeatures(f, o, this.round);
  }

  /** 单个角色的公开快照（用于调试 / 完整观测） */
  snapshot(seatIdx) {
    const f = this.fighters[seatIdx];
    const tv = f.traitView();
    const profile = f.getCritProfile();
    return {
      heroIndex: this.heroes[seatIdx],
      hero: f.name,
      trait: f.trait,
      traitName: tv ? tv.name : null,
      traitNote: tv ? tv.note : null,
      traitStacks: tv ? tv.stacks : 0,
      guardBlessed: tv ? Boolean(tv.blessed) : false,
      health: Math.max(0, f.health),
      initialHealth: f.initialHealth,
      healthLost: f.healthLost,
      attackPower: f.getAttack(),
      rawAttackPower: f.attackPower,
      gold: f.gold,
      skillIndex: this.skills[seatIdx],
      skill: f.skill.name,
      skillDamage: f.skill.damage || 0,
      skillHeal: f.skill.heal || 0,
      coolDown: f.coolDown,
      num: f.num,
      blockValue: f.getBlockValue(),
      critChance: profile.chance,
      critMult: profile.mult,
    };
  }

  /** 完整观测（含两个座位视角） */
  observation() {
    return {
      done: this.done,
      round: this.round,
      winner: this.winner,
      result: this.result,
      seats: [this.seatView(0), this.seatView(1)],
    };
  }

  seatView(seat) {
    return {
      seat,
      self: this.snapshot(seat),
      opp: this.snapshot(1 - seat),
      actionMask: this.actionMask(seat),
      buyMask: this.buyMask(seat),
      features: this.features(seat),
    };
  }

  /**
   * 双座位同时提交动作并结算一回合。
   * @param {Array<string|number|{action: string, buy?: number, buys?: number[]}>} actions [seat0动作, seat1动作]
   * @param {{compact?: boolean}} opts compact=true 时省略 self/opp/lines，适合训练循环
   */
  step(actions, opts = {}) {
    if (!this.fighters) throw new Error('请先 reset()');
    if (this.done) throw new Error('对局已结束，请先 reset()');
    if (!Array.isArray(actions) || actions.length !== 2) {
      throw new Error('step(actions) 需要 [seat0动作, seat1动作]');
    }

    // 先完整校验两边，避免一边合法另一边非法时把状态改到一半
    const parsed = [normalizeEntry(actions[0]), normalizeEntry(actions[1])];
    for (let s = 0; s < 2; s++) {
      const { action, buys } = parsed[s];
      if (!ACTIONS.includes(action)) throw new Error(`座位 ${s} 动作无效：${action}`);
      const f = this.fighters[s];
      if (action === 'skill' && f.coolDown > 0) throw new Error(`座位 ${s} 技能冷却中（还需 ${f.coolDown} 回合）`);
      let gold = f.gold;
      for (const idx of buys) {
        if (!Number.isInteger(idx) || idx < 0 || idx >= EQUIPMENT_POOL.length) {
          throw new Error(`座位 ${s} 装备下标无效：${idx}`);
        }
        const item = EQUIPMENT_POOL[idx];
        if (gold < item.price) throw new Error(`座位 ${s} 金币不足，买不起 ${item.name}`);
        gold -= item.price;
      }
    }

    // 买装备（不消耗行动，可连续买多件）→ 写入行动 → 同时结算
    for (let s = 0; s < 2; s++) {
      const f = this.fighters[s];
      for (const idx of parsed[s].buys) {
        const r = f.buy(idx);
        if (!r.ok) throw new Error(`座位 ${s} 购买失败：${r.error}`);
      }
      f.currentAction = parsed[s].action;
    }

    const playedRound = this.round;
    const { lines, events } = resolveRoundDetailed(this.fighters[0], this.fighters[1], this.rng);
    this.lastLines = lines;
    this.lastEvents = events;

    const verdict = judgeRound(this.fighters[0], this.fighters[1], playedRound);
    let rewards = [0, 0];
    if (verdict) {
      this.done = true;
      this.result = {
        type: verdict.type,
        winner: verdict.winner === 'a' ? 0 : verdict.winner === 'b' ? 1 : null,
        reason: verdict.reason,
      };
      if (this.result.winner === 0) rewards = [1, -1];
      else if (this.result.winner === 1) rewards = [-1, 1];
    } else {
      this.round = playedRound + 1;
    }

    const out = {
      round: playedRound,
      nextRound: this.round,
      done: this.done,
      winner: this.winner,
      result: this.result,
      rewards,
    };
    if (opts.compact) {
      out.obs = [this.features(0), this.features(1)];
      out.mask = [this.actionMask(0), this.actionMask(1)];
      out.buyMask = [this.buyMask(0), this.buyMask(1)];
      out.gold = [this.fighters[0].gold, this.fighters[1].gold];
    } else {
      out.lines = lines;
      out.events = events;
      out.observation = this.observation();
    }
    return out;
  }
}

/** 紧凑返回格式（worker 默认用） */
function compactResult(env, extra = {}) {
  return {
    done: env.done,
    round: env.round,
    winner: env.winner,
    result: env.result,
    obs: [env.features(0), env.features(1)],
    mask: [env.actionMask(0), env.actionMask(1)],
    buyMask: [env.buyMask(0), env.buyMask(1)],
    gold: [env.fighters[0].gold, env.fighters[1].gold],
    ...extra,
  };
}

// ───────────────────────── JSON 行 worker 模式 ─────────────────────────

function startWorker() {
  const envs = [];
  const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });

  const makeEnv = (msg, k) => {
    const env = new HeroBattleEnv();
    const seed = Array.isArray(msg.seeds) ? msg.seeds[k] : (msg.seed !== undefined ? msg.seed + k : undefined);
    let heroes;
    let skills;
    if (Array.isArray(msg.heroes) && msg.heroes.length) {
      heroes = Array.isArray(msg.heroes[0]) ? msg.heroes[k] : msg.heroes;
    }
    if (Array.isArray(msg.skills) && msg.skills.length) {
      skills = Array.isArray(msg.skills[0]) ? msg.skills[k] : msg.skills;
    }
    env.reset({ heroes, skills, seed });
    return env;
  };

  const handle = (msg) => {
    const cmd = msg && msg.cmd;
    if (cmd === 'meta') {
      return {
        ok: true,
        feature_names: FEATURE_NAMES,
        feature_size: FEATURE_SIZE,
        actions: [...ACTIONS],
        num_actions: NUM_ACTIONS,
        num_items: NUM_ITEMS,
        max_buys_per_round: MAX_BUYS_PER_ROUND,
        items: EQUIPMENT_POOL.map((item) => item.name),
        equipment: EQUIPMENT_POOL.map(({ name, attack_bonus, health_bonus, price }) => ({
          name,
          attack_bonus,
          health_bonus,
          price,
        })),
        rule_overrides: RULE_OVERRIDES,
        heroes: HERO_POOL.map((hero) => hero.name),
        // 英雄与特性一一对应，MoE 用它把 self_trait one-hot 映射到英雄专家
        hero_traits: HERO_POOL.map((hero) => hero.trait),
        skills: SKILL_LIST.map((skill) => skill.name),
        max_rounds: MAX_ROUNDS,
      };
    }
    if (cmd === 'reset') {
      envs[0] = makeEnv(msg, 0);
      return msg.compact === false
        ? { ok: true, ...envs[0].observation() }
        : { ok: true, ...compactResult(envs[0]) };
    }
    if (cmd === 'step') {
      if (!envs[0]) throw new Error('还没有 reset');
      const out = envs[0].step(msg.actions, { compact: true });
      const env = envs[0];
      const res = compactResult(env, { rewards: out.rewards, playedRound: out.round });
      if (msg.events !== false) res.events = env.lastEvents;
      if (msg.lines) res.lines = env.lastLines;
      if (msg.compact === false) {
        res.observation = env.observation();
        res.events = env.lastEvents;
        res.lines = env.lastLines;
      }
      return { ok: true, ...res };
    }
    if (cmd === 'vec_reset') {
      if (Array.isArray(msg.indices)) {
        const results = msg.indices.map((idx, k) => {
          envs[idx] = makeEnv(msg, k);
          return compactResult(envs[idx]);
        });
        return { ok: true, results };
      }
      const count = Array.isArray(msg.seeds) ? msg.seeds.length : (msg.count || 0);
      envs.length = 0;
      for (let k = 0; k < count; k++) envs.push(makeEnv(msg, k));
      return { ok: true, results: envs.map((e) => compactResult(e)) };
    }
    if (cmd === 'vec_step') {
      const actionsList = msg.actions;
      if (!Array.isArray(actionsList)) throw new Error('vec_step 需要 actions 数组');
      const results = actionsList.map((actions, i) => {
        const env = envs[i];
        if (!env) throw new Error(`vec_step：环境 ${i} 不存在`);
        const out = env.step(actions, { compact: true });
        const r = compactResult(env, { rewards: out.rewards, playedRound: out.round });
        if (msg.events) r.events = env.lastEvents;
        return r;
      });
      return { ok: true, results };
    }
    if (cmd === 'close') return { ok: true, closing: true };
    throw new Error(`未知命令：${cmd}`);
  };

  rl.on('line', (line) => {
    const text = String(line || '').trim();
    if (!text) return;
    let msg;
    try {
      msg = JSON.parse(text);
      const res = handle(msg);
      process.stdout.write(JSON.stringify(res) + '\n');
      if (msg.cmd === 'close') rl.close();
    } catch (e) {
      process.stdout.write(JSON.stringify({ ok: false, error: e.message || String(e) }) + '\n');
    }
  });
}

const isMain = process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1];
if (isMain && process.argv.includes('--worker')) {
  startWorker();
}
