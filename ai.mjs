// ai.mjs - 服务端零依赖 JS 推理（与 Python 训练共用特征与动作掩码）

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { ACTIONS, EQUIPMENT_POOL, HERO_POOL, SKILL_LIST } from './game.mjs';
import {
  BUY_SLOT_FEATURE_INDEX,
  FEATURE_NAMES,
  FEATURE_SIZE,
  LEGACY_FEATURE_NAMES,
  MAX_BUYS_PER_ROUND,
  V41_FEATURE_NAMES,
  buildActionMask,
  buildFeatures,
} from './sim/hb-env.mjs';

const ROOT_DIR = path.dirname(fileURLToPath(import.meta.url));
export const AI_WEIGHTS_DIR = path.join(ROOT_DIR, 'sim', 'weights');

export const RULE_AI_ID = 'berserker-rule';
export const RULE_AI_POLICY_FORMAT = 'herobattle-rule-v1';
export const RULE_AI_LOADOUT = Object.freeze({
  heroIndex: HERO_POOL.findIndex((hero) => hero.name === '狂战士'),
  skillIndex: SKILL_LIST.findIndex((skill) => skill.name === '沐浴神光'),
});

if (RULE_AI_LOADOUT.heroIndex < 0 || RULE_AI_LOADOUT.skillIndex < 0) {
  throw new Error('狂战士规则模型找不到狂战士或沐浴神光');
}

const RULE_AI_POLICY = Object.freeze({
  version: 1,
  format: RULE_AI_POLICY_FORMAT,
  id: RULE_AI_ID,
  label: '狂战士规则',
  name: 'AI·狂战士规则',
  description: '开局购买巨斧与铁甲；技能就绪必放治疗技能；格挡压力会提高祈福倾向，祈福成功购买布甲',
  inference: {
    temperature: 0,
    random_action_rate: 0,
    random_buy_rate: 0,
  },
});

export const AI_DIFFICULTIES = {
  easy: {
    id: 'easy',
    label: '简单',
    name: 'AI·简单',
    description: '随性出招，偶尔凭本能行动，适合初次上手',
  },
  normal: {
    id: 'normal',
    label: '一般',
    name: 'AI·一般',
    description: '会利用技能、祈福与装备，偶尔出现失误',
  },
  hard: {
    id: 'hard',
    label: '困难',
    name: 'AI·困难',
    description: '经多阶段对手池精修，出招紧凑且几乎不失误',
  },
  research: {
    id: 'research',
    label: '实验980',
    name: 'AI·实验980',
    description: 'update 980 研究候选（温度 1.0），用于真人陪练与决策数据采集，尚不代表正式部署档位',
  },
  counter: {
    id: 'counter',
    label: '反打研究',
    name: 'AI·反打研究',
    description: '用真人观察构造的反打规则教师预训练，再经 PPO 精修的研究候选',
  },
  tactician: {
    id: 'tactician',
    label: '共演化战术家',
    name: 'AI·共演化战术家',
    description: '256×256 多模型共演化 update 120，显式感知双方技能冷却，温度 1.0',
  },
  [RULE_AI_ID]: RULE_AI_POLICY,
};

export const AI_DIFFICULTY_ORDER = ['easy', 'normal', 'hard', 'research'];
export const LEGACY_UNIFIED_AI_POLICY_ORDER = [
  'easy', 'normal', 'hard', 'research', 'counter', 'tactician', RULE_AI_ID,
];
export const UNIFIED_AI_NAME = 'AI·未知对手';

/** 读出当前精英池 manifest 中的训练模型 id；没有 manifest 时回退旧六模型顺序。 */
export function unifiedAiPolicyOrder(weightsDir = AI_WEIGHTS_DIR) {
  let selected = [];
  try {
    const manifest = JSON.parse(
      fs.readFileSync(path.join(weightsDir, 'pool', 'manifest.json'), 'utf8'),
    );
    const models = Array.isArray(manifest.models) ? manifest.models : [];
    const specialists = Array.isArray(manifest.specialists) ? manifest.specialists : [];
    selected = [...models, ...specialists]
      .map((item) => (typeof item === 'string' ? item : item?.id))
      .filter((id) => typeof id === 'string' && id.length > 0);
  } catch {
    selected = [];
  }
  const base = selected.length ? selected : LEGACY_UNIFIED_AI_POLICY_ORDER;
  return base.includes(RULE_AI_ID) ? [...base] : [...base, RULE_AI_ID];
}

/** 专精模型绑定的英雄下标；普通模型、规则模型或未知英雄返回 -1。 */
export function specialistHeroIndex(policy) {
  const name = typeof policy?.specialist_hero === 'string' ? policy.specialist_hero : '';
  if (!name) return -1;
  return HERO_POOL.findIndex((hero) => hero.name === name);
}

/**
 * 人机 AI 的阵容：规则模型固定狂战士+沐浴神光；专精模型固定绑定英雄、技能随机；
 * 普通模型英雄与技能都随机。
 */
export function chooseAiLoadout(difficulty, rng = Math.random, weightsDir = AI_WEIGHTS_DIR) {
  if (isRuleAiPolicyId(difficulty)) {
    return {
      heroIndex: RULE_AI_LOADOUT.heroIndex,
      skillIndex: RULE_AI_LOADOUT.skillIndex,
    };
  }
  let boundHero = -1;
  try {
    boundHero = specialistHeroIndex(loadAiPolicy(difficulty, weightsDir));
  } catch {
    boundHero = -1;
  }
  const heroIndex =
    boundHero >= 0
      ? boundHero
      : Math.min(HERO_POOL.length - 1, Math.floor(rng() * HERO_POOL.length));
  const skillIndex = Math.min(SKILL_LIST.length - 1, Math.floor(rng() * SKILL_LIST.length));
  return { heroIndex, skillIndex };
}

/** 权重文件路径：优先按当前精英池 manifest 的 pool 目录查找，其次兼容旧槽位文件。 */
export function aiPolicyFile(id, weightsDir = AI_WEIGHTS_DIR) {
  const pooled = path.join(weightsDir, 'pool', `${id}.json`);
  if (fs.existsSync(pooled)) return pooled;
  return path.join(weightsDir, `${id}.json`);
}

export function aiPolicyExists(id, weightsDir = AI_WEIGHTS_DIR) {
  return isRuleAiPolicyId(id) || fs.existsSync(aiPolicyFile(id, weightsDir));
}

export const UNIFIED_AI_POLICY_ORDER = unifiedAiPolicyOrder();

const policyCache = new Map();
const LEGACY_NEW_ITEM_BIAS = -20;

export function isRuleAiPolicyId(id) {
  return id === RULE_AI_ID;
}

export function isRuleAiPolicy(policy) {
  return policy?.format === RULE_AI_POLICY_FORMAT && policy?.id === RULE_AI_ID;
}

export function createRuleAiState() {
  return {
    prayerChancePct: 0,
    openingPurchaseDone: false,
    pendingArmorPurchase: false,
  };
}

/**
 * 用本回合的权威事件更新狂战士规则模型。
 * - 自身普攻被完全格挡：祈福概率 +20 个百分点；
 * - 自身普攻没有被完全格挡：视为成功攻击，祈福概率 -15 个百分点；
 * - 祈福成功：下一回合购买一件布甲；
 * 技能不改变祈福概率。
 */
export function updateRuleAiState(state, events, seat) {
  const ruleState = state || createRuleAiState();
  for (const event of events || []) {
    if (!event || event.actor !== seat) continue;
    if (event.type === 'pray' && event.success === true) {
      ruleState.pendingArmorPurchase = true;
    } else if (event.type === 'attack') {
      const delta = event.outcome === 'fullBlock' ? 20 : -15;
      ruleState.prayerChancePct = Math.max(
        0,
        Math.min(100, ruleState.prayerChancePct + delta),
      );
    }
  }
  return ruleState;
}

function sameArray(a, b) {
  return Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((v, i) => v === b[i]);
}

/**
 * 让新增装备前导出的旧权重继续可运行。
 * 旧装备按名称映射到当前位置；模型从未训练过的新装备初始化为强负偏置，保持“不买”，
 * 等待下一次训练后再学习它的价值。真正缺少旧装备或行数损坏时仍交给严格校验报错。
 */
function adaptBuyHead(buy, oldItems, itemNames) {
  if (!Array.isArray(oldItems) || !Array.isArray(buy?.weight) || !Array.isArray(buy?.bias)) return null;
  if (buy.weight.length !== oldItems.length + 1 || buy.bias.length !== oldItems.length + 1) return null;
  if (new Set(oldItems).size !== oldItems.length || oldItems.some((name) => !itemNames.includes(name))) return null;

  const inputDim = Array.isArray(buy.weight[0]) ? buy.weight[0].length : -1;
  if (inputDim < 0 || buy.weight.some((row) => !Array.isArray(row) || row.length !== inputDim)) return null;

  const oldIndex = new Map(oldItems.map((name, index) => [name, index + 1]));
  const weight = [buy.weight[0]];
  const bias = [buy.bias[0]];
  for (const name of itemNames) {
    const index = oldIndex.get(name);
    if (index === undefined) {
      weight.push(new Array(inputDim).fill(0));
      bias.push(LEGACY_NEW_ITEM_BIAS);
    } else {
      weight.push(buy.weight[index]);
      bias.push(buy.bias[index]);
    }
  }
  return { ...buy, weight, bias };
}

function adaptPolicyToEquipment(policy) {
  const itemNames = EQUIPMENT_POOL.map((item) => item.name);
  if (!policy || sameArray(policy.items, itemNames)) return policy;
  const oldItems = policy.items;
  // MoE：每个专家各自带一个购买头，逐个按新装备表迁移
  if (Array.isArray(policy.experts)) {
    let changed = false;
    const experts = policy.experts.map((expert) => {
      const buy = adaptBuyHead(expert.buy, oldItems, itemNames);
      if (!buy) return expert;
      changed = true;
      return { ...expert, buy };
    });
    if (!changed) return policy;
    return { ...policy, items: itemNames, experts };
  }
  const buy = policy.heads?.buy;
  const adapted = adaptBuyHead(buy, oldItems, itemNames);
  if (!adapted) return policy;
  return {
    ...policy,
    items: itemNames,
    heads: {
      ...policy.heads,
      buy: adapted,
    },
  };
}

function assertLinear(layer, inDim, outDim, name) {
  const w = layer && layer.weight;
  const b = layer && layer.bias;
  if (!Array.isArray(w) || w.length !== outDim || !Array.isArray(b) || b.length !== outDim) {
    throw new Error(`AI 权重 ${name} 维度错误`);
  }
  for (let o = 0; o < outDim; o++) {
    if (!Array.isArray(w[o]) || w[o].length !== inDim || w[o].some((v) => !Number.isFinite(v))) {
      throw new Error(`AI 权重 ${name} 第 ${o} 行维度或数值错误`);
    }
  }
  if (b.some((v) => !Number.isFinite(v))) throw new Error(`AI 权重 ${name} 偏置数值错误`);
}

export function validateAiPolicy(policy) {
  if (!policy || policy.version !== 1 || policy.format !== 'herobattle-policy-v1') {
    throw new Error('AI 权重格式不受支持');
  }
  const currentFeatures = sameArray(policy.feature_names, FEATURE_NAMES);
  const v41Features = sameArray(policy.feature_names, V41_FEATURE_NAMES);
  const legacyFeatures = sameArray(policy.feature_names, LEGACY_FEATURE_NAMES);
  if (!currentFeatures && !v41Features && !legacyFeatures) {
    throw new Error('AI 权重特征顺序与当前环境不一致');
  }
  if (!sameArray(policy.actions, ACTIONS)) {
    throw new Error('AI 权重动作顺序与当前规则不一致');
  }
  const itemNames = EQUIPMENT_POOL.map((item) => item.name);
  if (!sameArray(policy.items, itemNames)) {
    throw new Error('AI 权重装备顺序与当前规则不一致');
  }
  const arch = policy.architecture || {};
  const hidden = arch.hidden_sizes || [];
  const inputDim = policy.feature_names.length;
  if (arch.input !== inputDim) {
    throw new Error(`AI 权重输入维度错误：architecture.input=${arch.input}，特征=${inputDim}`);
  }
  if (!Array.isArray(policy.trunk) || policy.trunk.length !== hidden.length) {
    throw new Error('AI 权重隐藏层数量错误');
  }
  let prev = inputDim;
  for (let i = 0; i < hidden.length; i++) {
    assertLinear(policy.trunk[i], prev, hidden[i], `trunk[${i}]`);
    prev = hidden[i];
  }
  if (arch.arch === 'moe') {
    // MoE：共享主干 + 每英雄一个专家，路由来自 self_trait one-hot
    const experts = policy.experts;
    if (!Array.isArray(experts) || experts.length === 0) {
      throw new Error('AI 权重缺少 MoE 专家');
    }
    const traitIds = arch.trait_ids || [];
    if (traitIds.length !== experts.length) {
      throw new Error('AI 权重 MoE 的 trait_ids 与专家数量不一致');
    }
    const expertHidden = Number(arch.expert_hidden) || 0;
    for (let i = 0; i < experts.length; i++) {
      const expert = experts[i];
      assertLinear(expert.hidden, prev, expertHidden, `experts[${i}].hidden`);
      assertLinear(expert.action, expertHidden, ACTIONS.length, `experts[${i}].action`);
      assertLinear(expert.buy, expertHidden, EQUIPMENT_POOL.length + 1, `experts[${i}].buy`);
    }
    assertLinear(policy.heads?.value, prev, 1, 'value');
    return true;
  }
  assertLinear(policy.heads?.action, prev, ACTIONS.length, 'action');
  assertLinear(policy.heads?.buy, prev, EQUIPMENT_POOL.length + 1, 'buy');
  assertLinear(policy.heads?.value, prev, 1, 'value');
  return true;
}

export function loadAiPolicy(difficulty, weightsDir = AI_WEIGHTS_DIR) {
  const cacheKey = `${weightsDir}::${difficulty}`;
  if (policyCache.has(cacheKey)) return policyCache.get(cacheKey);
  if (isRuleAiPolicyId(difficulty)) {
    policyCache.set(cacheKey, RULE_AI_POLICY);
    return RULE_AI_POLICY;
  }
  const file = aiPolicyFile(difficulty, weightsDir);
  const policy = adaptPolicyToEquipment(JSON.parse(fs.readFileSync(file, 'utf8')));
  validateAiPolicy(policy);
  if (policy.id !== difficulty) {
    throw new Error(`AI 权重 id 不匹配：期望 ${difficulty}，实际 ${policy.id}`);
  }
  policyCache.set(cacheKey, policy);
  return policy;
}

export function clearAiPolicyCache() {
  policyCache.clear();
}

/** 统一入口使用：只在权重实际存在的内部策略中等概率抽一个。 */
export function chooseUnifiedAiDifficulty(
  rng = Math.random,
  weightsDir = AI_WEIGHTS_DIR,
) {
  const available = unifiedAiPolicyOrder(weightsDir).filter((id) =>
    aiPolicyExists(id, weightsDir),
  );
  if (!available.length) return 'normal';
  const index = Math.min(available.length - 1, Math.floor(rng() * available.length));
  return available[index];
}

function affine(input, layer) {
  const { weight, bias } = layer;
  const out = new Array(bias.length);
  for (let o = 0; o < bias.length; o++) {
    const row = weight[o];
    let sum = bias[o];
    for (let i = 0; i < row.length; i++) sum += row[i] * input[i];
    out[o] = sum;
  }
  return out;
}

/**
 * MoE 路由：按观测里 self_trait_<id> 的 one-hot 选中对应英雄的专家。
 * 英雄与特性一一对应，因此不需要额外输入，也不会引入路由随机性。
 */
function pickMoeExpert(policy, features) {
  const experts = policy.experts || [];
  if (!experts.length) return null;
  const names = policy.feature_names || [];
  for (let i = 0; i < experts.length; i++) {
    const trait = experts[i].trait;
    const column = names.indexOf(`self_trait_${trait}`);
    if (column >= 0 && Math.abs(features[column]) > 0.5) return experts[i];
  }
  return experts[0];
}

/** 前向推理，返回行动 / 购买 / 价值的原始 logits */
export function policyLogits(policy, features) {
  if (!Array.isArray(features)) {
    throw new Error(`AI 输入特征应为 ${FEATURE_SIZE} 维`);
  }
  let x = features;
  const expectedNames = policy.feature_names;
  if (!Array.isArray(expectedNames)) {
    throw new Error('AI 权重缺少特征名');
  }
  if (features.length !== expectedNames.length) {
    if (features.length !== FEATURE_SIZE) {
      throw new Error(`AI 输入特征应为 ${FEATURE_SIZE} 维`);
    }
    const currentIndex = new Map(FEATURE_NAMES.map((name, index) => [name, index]));
    if (expectedNames.some((name) => !currentIndex.has(name))) {
      throw new Error('AI 输入特征无法投影到该权重版本');
    }
    x = expectedNames.map((name) => features[currentIndex.get(name)]);
  }
  const isMoe = policy.architecture?.arch === 'moe';
  const expert = isMoe ? pickMoeExpert(policy, x) : null;
  for (const layer of policy.trunk) {
    x = affine(x, layer);
    for (let i = 0; i < x.length; i++) x[i] = Math.tanh(x[i]);
  }
  if (isMoe && expert) {
    const trunkOut = x;
    let hidden = affine(trunkOut, expert.hidden);
    for (let i = 0; i < hidden.length; i++) hidden[i] = Math.tanh(hidden[i]);
    return {
      action: affine(hidden, expert.action),
      buy: affine(hidden, expert.buy),
      value: affine(trunkOut, policy.heads.value)[0],
    };
  }
  return {
    action: affine(x, policy.heads.action),
    buy: affine(x, policy.heads.buy),
    value: affine(x, policy.heads.value)[0],
  };
}

function maskedProbabilities(logits, mask, temperature) {
  const valid = [];
  for (let i = 0; i < logits.length; i++) if (mask[i]) valid.push(i);
  if (!valid.length) return new Array(logits.length).fill(0);
  if (temperature <= 0.05) {
    let best = valid[0];
    for (const i of valid) if (logits[i] > logits[best]) best = i;
    const probs = new Array(logits.length).fill(0);
    probs[best] = 1;
    return probs;
  }
  const inv = 1 / Math.max(temperature, 1e-3);
  let maxScore = -Infinity;
  for (const i of valid) maxScore = Math.max(maxScore, logits[i] * inv);
  const probs = new Array(logits.length).fill(0);
  let sum = 0;
  for (const i of valid) {
    const v = Math.exp(logits[i] * inv - maxScore);
    probs[i] = v;
    sum += v;
  }
  for (const i of valid) probs[i] /= sum;
  return probs;
}

function sampleFromProbs(probs, rng) {
  let roll = rng();
  let acc = 0;
  let last = 0;
  for (let i = 0; i < probs.length; i++) {
    if (!probs[i]) continue;
    last = i;
    acc += probs[i];
    if (roll < acc) return i;
  }
  return last;
}

function randomFromMask(mask, rng) {
  const legal = [];
  for (let i = 0; i < mask.length; i++) if (mask[i]) legal.push(i);
  return legal[Math.min(legal.length - 1, Math.floor(rng() * legal.length))];
}

function chooseRuleAiMove({
  self,
  opp,
  round,
  rng,
  state,
  actionMask,
  buyMask,
}) {
  const ruleState = state || createRuleAiState();
  const attackIndex = ACTIONS.indexOf('attack');
  const skillIndex = ACTIONS.indexOf('skill');
  const prayIndex = ACTIONS.indexOf('pray');
  const actionProbabilities = new Array(ACTIONS.length).fill(0);
  let actionIndex;

  if (actionMask[skillIndex]) {
    actionIndex = skillIndex;
    actionProbabilities[actionIndex] = 1;
  } else if (actionMask[prayIndex] && ruleState.prayerChancePct > 0) {
    const prayerProbability = ruleState.prayerChancePct / 100;
    actionProbabilities[attackIndex] = 1 - prayerProbability;
    actionProbabilities[prayIndex] = prayerProbability;
    const roll = ruleState.prayerChancePct >= 100 ? 0 : rng();
    actionIndex = roll < prayerProbability ? prayIndex : attackIndex;
  } else {
    actionIndex = attackIndex;
    actionProbabilities[attackIndex] = 1;
  }

  const axeIndex = EQUIPMENT_POOL.findIndex((item) => item.name === '巨斧');
  const ironArmorIndex = EQUIPMENT_POOL.findIndex((item) => item.name === '铁甲');
  const clothArmorIndex = EQUIPMENT_POOL.findIndex((item) => item.name === '布甲');
  const buyIndices = [];

  if (ruleState.pendingArmorPurchase) {
    const clothArmor = EQUIPMENT_POOL[clothArmorIndex];
    if (clothArmor && self.gold >= clothArmor.price && buyMask[clothArmorIndex + 1]) {
      buyIndices.push(clothArmorIndex);
      ruleState.pendingArmorPurchase = false;
    }
  } else if (!ruleState.openingPurchaseDone && round === 1) {
    const opening = [axeIndex, ironArmorIndex];
    const openingCost = opening.reduce(
      (sum, index) => sum + (EQUIPMENT_POOL[index]?.price || 0),
      0,
    );
    if (
      opening.every((index) => index >= 0 && buyMask[index + 1])
      && openingCost <= self.gold
    ) {
      buyIndices.push(...opening);
      ruleState.openingPurchaseDone = true;
    }
  }

  const buyIndex = buyIndices[0] ?? -1;
  const buyChoice = buyIndex + 1;
  const buyProbabilities = new Array(EQUIPMENT_POOL.length + 1).fill(0);
  buyProbabilities[buyChoice] = 1;

  return {
    action: ACTIONS[actionIndex],
    actionIndex,
    buyIndex,
    buyChoice,
    buyIndices,
    policyId: RULE_AI_ID,
    fallback: false,
    features: [...buildFeatures(self, opp, round)],
    actionMask: [...actionMask],
    buyMask: [...buyMask],
    actionProbabilities,
    buyProbabilities,
    actionBehaviorProbability: actionProbabilities[actionIndex],
    buyBehaviorProbability: 1,
    actionLogits: null,
    buyLogits: null,
    value: null,
    temperature: 0,
    randomActionRate: 0,
    randomBuyRate: 0,
    actionRandomized: false,
    buyRandomized: false,
    prayerChancePct: ruleState.prayerChancePct,
  };
}

/**
 * 为一个人机座位选择本回合行动与购买。
 * 返回 buyIndex = -1 表示不购买，否则为 EQUIPMENT_POOL 下标。
 */
export function chooseAiMove({
  difficulty = 'normal',
  self,
  opp,
  round = 1,
  rng = Math.random,
  policy = null,
  state = null,
  weightsDir = AI_WEIGHTS_DIR,
}) {
  const meta = AI_DIFFICULTIES[difficulty] || AI_DIFFICULTIES.normal;
  const actionMask = buildActionMask(self, round);
  const buyMask = [1, ...EQUIPMENT_POOL.map((item) => (self.gold >= item.price ? 1 : 0))];

  let loaded = policy;
  let fallback = false;
  if (!loaded) {
    try {
      loaded = loadAiPolicy(difficulty, weightsDir);
    } catch {
      fallback = true;
    }
  }

  if (!loaded) {
    // 权重缺失时仍可开局：随机合法行动 + 小概率买得起就买一件
    const features = buildFeatures(self, opp, round);
    const actionIndex = randomFromMask(actionMask, rng);
    let buyChoice = 0;
    if (rng() < 0.25) {
      const affordable = [];
      for (let i = 1; i < buyMask.length; i++) if (buyMask[i]) affordable.push(i);
      if (affordable.length) buyChoice = affordable[Math.floor(rng() * affordable.length)];
    }
    return {
      action: ACTIONS[actionIndex],
      actionIndex,
      buyIndex: buyChoice === 0 ? -1 : buyChoice - 1,
      buyChoice,
      buyChoices: [buyChoice],
      buyIndices: buyChoice === 0 ? [] : [buyChoice - 1],
      policyId: null,
      fallback: true,
      features,
      actionMask: [...actionMask],
      buyMask: [...buyMask],
      actionProbabilities: null,
      buyProbabilities: null,
      actionBehaviorProbability: null,
      buyBehaviorProbability: null,
      actionLogits: null,
      buyLogits: null,
      value: null,
      temperature: null,
      randomActionRate: null,
      randomBuyRate: null,
      actionRandomized: false,
      buyRandomized: false,
    };
  }

  if (isRuleAiPolicy(loaded)) {
    return chooseRuleAiMove({
      self,
      opp,
      round,
      rng,
      state,
      actionMask,
      buyMask,
    });
  }

  const inference = loaded.inference || {};
  const temperature = Number.isFinite(inference.temperature) ? inference.temperature : meta.temperature ?? 0.5;
  const randomActionRate = Number.isFinite(inference.random_action_rate) ? inference.random_action_rate : 0;
  const randomBuyRate = Number.isFinite(inference.random_buy_rate) ? inference.random_buy_rate : 0;
  const features = buildFeatures(self, opp, round);
  const logits = policyLogits(loaded, features);
  const actionProbabilities = maskedProbabilities(logits.action, actionMask, temperature);
  const buyProbabilities = maskedProbabilities(logits.buy, buyMask, temperature);
  const buyMode = loaded.buy_mode === 'sequence' ? 'sequence' : 'single';
  const maxBuys = buyMode === 'sequence'
    ? Math.max(1, Math.min(MAX_BUYS_PER_ROUND, Number(loaded.max_buys) || MAX_BUYS_PER_ROUND))
    : 1;

  let actionIndex;
  let actionRandomized = false;
  if (rng() < randomActionRate) {
    actionRandomized = true;
    actionIndex = randomFromMask(actionMask, rng);
  } else {
    actionIndex = sampleFromProbs(actionProbabilities, rng);
  }

  // 购买序列：每个 token 从 0（停止/不买）或买得起的装备中选择；买下一件后按剩余金币收紧掩码，
  // 并把观测里的 self_buy_slot_norm 改成当前槽位，让购买头区分“第一件”和“下一件”。
  let remainingGold = Number.isFinite(self.gold) ? self.gold : null;
  let buyRandomized = false;
  let buyChoice = 0;
  const buyChoices = [];
  const buyIndices = [];
  const slotScale = Math.max(1, maxBuys - 1);
  for (let slot = 0; slot < maxBuys; slot += 1) {
    let slotMask = buyMask;
    if (slot > 0 && remainingGold !== null) {
      slotMask = [1, ...EQUIPMENT_POOL.map((item) => (remainingGold >= item.price ? 1 : 0))];
    }
    let slotBuyLogits = logits.buy;
    if (slot > 0 && buyMode === 'sequence' && BUY_SLOT_FEATURE_INDEX >= 0) {
      const slotFeatures = [...features];
      slotFeatures[BUY_SLOT_FEATURE_INDEX] = slot / slotScale;
      slotBuyLogits = policyLogits(loaded, slotFeatures).buy;
    }
    const slotProbabilities = slot === 0
      ? buyProbabilities
      : maskedProbabilities(slotBuyLogits, slotMask, temperature);
    let choice;
    if (slot === 0 && rng() < randomBuyRate) {
      buyRandomized = true;
      choice = randomFromMask(slotMask, rng);
    } else {
      choice = sampleFromProbs(slotProbabilities, rng);
    }
    if (slot === 0) buyChoice = choice;
    buyChoices.push(choice);
    if (choice === 0) break;
    const itemIndex = choice - 1;
    buyIndices.push(itemIndex);
    if (remainingGold !== null) {
      remainingGold -= EQUIPMENT_POOL[itemIndex].price;
    }
  }
  const legalActionCount = Math.max(1, actionMask.reduce((sum, value) => sum + (value ? 1 : 0), 0));
  const legalBuyCount = Math.max(1, buyMask.reduce((sum, value) => sum + (value ? 1 : 0), 0));
  const actionBehaviorProbability =
    (1 - randomActionRate) * actionProbabilities[actionIndex] + randomActionRate / legalActionCount;
  const buyBehaviorProbability =
    (1 - randomBuyRate) * buyProbabilities[buyChoice] + randomBuyRate / legalBuyCount;

  return {
    action: ACTIONS[actionIndex],
    actionIndex,
    buyIndex: buyChoice === 0 ? -1 : buyChoice - 1,
    buyChoice,
    buyChoices,
    buyIndices,
    policyId: loaded.id,
    fallback,
    features: [...features],
    actionMask: [...actionMask],
    buyMask: [...buyMask],
    actionProbabilities,
    buyProbabilities,
    actionBehaviorProbability,
    buyBehaviorProbability,
    actionLogits: [...logits.action],
    buyLogits: [...logits.buy],
    value: logits.value,
    temperature,
    randomActionRate,
    randomBuyRate,
    actionRandomized,
    buyRandomized,
  };
}
