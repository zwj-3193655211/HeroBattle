// selfplay.mjs - 后台模型互搏与结构化训练素材采集（零第三方依赖）

import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

import {
  ACTIONS,
  EQUIPMENT_POOL,
  HERO_POOL,
  RULES_TEXT,
  SKILL_LIST,
  TRAIT_PARAMS,
} from './game.mjs';
import {
  AI_WEIGHTS_DIR,
  RULE_AI_LOADOUT,
  aiPolicyExists,
  chooseAiMove,
  createRuleAiState,
  isRuleAiPolicy,
  isRuleAiPolicyId,
  loadAiPolicy,
  specialistHeroIndex,
  unifiedAiPolicyOrder,
  updateRuleAiState,
} from './ai.mjs';
import {
  FEATURE_NAMES,
  HeroBattleEnv,
  makeRng,
} from './sim/hb-env.mjs';
import {
  SELFPLAY_TRAINING_FILE,
  appendSelfplayTraining,
} from './store.mjs';

export const SELFPLAY_SCHEMA = 'herobattle-selfplay-v1';
export const DEFAULT_SELFPLAY_INTERVAL_MS = 30000;

const policyMetaCache = new WeakMap();

function formatLocalTime(now) {
  const pad = (n) => String(n).padStart(2, '0');
  return (
    `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ` +
    `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`
  );
}

function newSelfplayId(now) {
  const pad = (n, w = 2) => String(n).padStart(w, '0');
  const stamp =
    `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}` +
    `-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
  return `sp-${stamp}-${crypto.randomBytes(3).toString('hex')}`;
}

function policyFingerprint(policy) {
  return crypto.createHash('sha256').update(JSON.stringify(policy)).digest('hex').slice(0, 16);
}

/** 写入样本的紧凑模型身份；fingerprint 用于区分同名但权重已变化的文件。 */
export function selfplayPolicyMeta(policy) {
  if (policyMetaCache.has(policy)) return policyMetaCache.get(policy);
  const inference = policy.inference || {};
  const meta = {
    id: policy.id,
    label: policy.label || policy.id,
    format: policy.format || null,
    update: Number.isFinite(policy.source?.update) ? policy.source.update : null,
    checkpoint: policy.source?.checkpoint || null,
    temperature: Number.isFinite(inference.temperature) ? inference.temperature : null,
    randomActionRate: Number.isFinite(inference.random_action_rate)
      ? inference.random_action_rate
      : null,
    randomBuyRate: Number.isFinite(inference.random_buy_rate)
      ? inference.random_buy_rate
      : null,
    fingerprint: policyFingerprint(policy),
  };
  policyMetaCache.set(policy, meta);
  return meta;
}

function rulesSnapshot() {
  return {
    actions: [...ACTIONS],
    items: EQUIPMENT_POOL.map((item) => ({ ...item })),
    skills: SKILL_LIST.map((skill) => ({ ...skill })),
    traits: Object.fromEntries(
      Object.entries(TRAIT_PARAMS).map(([id, params]) => [id, { ...params }]),
    ),
    featureNames: [...FEATURE_NAMES],
    rulesText: RULES_TEXT,
  };
}

function snapshot(seatView, equipment) {
  return {
    ...seatView.self,
    equipment: [...equipment],
  };
}

function decisionRecord(choice, seat, policy, round) {
  const buyIndices = Array.isArray(choice.buyIndices)
    ? [...choice.buyIndices]
    : choice.buyIndex >= 0 ? [choice.buyIndex] : [];
  return {
    kind: 'ai-policy',
    seat,
    round,
    policyId: policy.id,
    features: [...choice.features],
    actionMask: [...choice.actionMask],
    buyMask: [...choice.buyMask],
    chosen: {
      action: choice.action,
      actionIndex: choice.actionIndex,
      buyChoice: choice.buyChoice,
      buyIndex: choice.buyIndex,
      item: choice.buyIndex >= 0 ? EQUIPMENT_POOL[choice.buyIndex].name : null,
      buyIndices,
      items: buyIndices.map((index) => EQUIPMENT_POOL[index].name),
      bought: choice.buyIndex >= 0,
    },
    actionProbabilities: choice.actionProbabilities ? [...choice.actionProbabilities] : null,
    buyProbabilities: choice.buyProbabilities ? [...choice.buyProbabilities] : null,
    actionBehaviorProbability: choice.actionBehaviorProbability ?? null,
    buyBehaviorProbability: choice.buyBehaviorProbability ?? null,
    actionLogits: choice.actionLogits ? [...choice.actionLogits] : null,
    buyLogits: choice.buyLogits ? [...choice.buyLogits] : null,
    value: choice.value ?? null,
    temperature: choice.temperature ?? null,
    randomActionRate: choice.randomActionRate ?? null,
    randomBuyRate: choice.randomBuyRate ?? null,
    actionRandomized: !!choice.actionRandomized,
    buyRandomized: !!choice.buyRandomized,
    fallback: !!choice.fallback,
    ruleState: Number.isFinite(choice.prayerChancePct)
      ? { prayerChancePct: choice.prayerChancePct }
      : null,
  };
}

/** 从模型池中无放回抽两个有序模型；只有一个模型时才退化为自对弈。 */
export function chooseSelfplayPolicyPair(policies, rng = Math.random) {
  if (!Array.isArray(policies) || !policies.length) throw new Error('没有可用于互搏的模型');
  if (policies.length === 1) return [policies[0], policies[0]];
  const first = Math.min(policies.length - 1, Math.floor(rng() * policies.length));
  let second = Math.min(policies.length - 2, Math.floor(rng() * (policies.length - 1)));
  if (second >= first) second += 1;
  return [policies[first], policies[second]];
}

/**
 * 用线上同一套规则和 JS 推理跑完一局模型互搏，返回可直接 JSONL 落盘的完整轨迹。
 * 样本不写入玩家历史与服务器房间。
 */
export function runSelfplayMatch({
  policies,
  rng = Math.random,
  seed,
  now = Date.now(),
  id,
} = {}) {
  if (!Array.isArray(policies) || policies.length !== 2) {
    throw new Error('模型互搏需要恰好两个已加载模型');
  }
  const random = seed !== undefined ? makeRng(seed) : rng;
  const timestamp = Number.isFinite(now) ? now : Date.now();
  const date = new Date(timestamp);
  const env = new HeroBattleEnv();
  const heroes = [0, 1].map((seat) => {
    const policy = policies[seat];
    if (isRuleAiPolicy(policy)) return RULE_AI_LOADOUT.heroIndex;
    const boundHero = specialistHeroIndex(policy);
    return boundHero >= 0 ? boundHero : Math.floor(random() * HERO_POOL.length);
  });
  const skills = [0, 1].map((seat) =>
    isRuleAiPolicy(policies[seat])
      ? RULE_AI_LOADOUT.skillIndex
      : Math.floor(random() * SKILL_LIST.length),
  );
  env.reset({ rng: random, heroes, skills });

  const equipment = [
    new Array(EQUIPMENT_POOL.length).fill(0),
    new Array(EQUIPMENT_POOL.length).fill(0),
  ];
  const ruleStates = policies.map((policy) =>
    isRuleAiPolicy(policy) ? createRuleAiState() : null,
  );
  const rounds = [];
  let guard = 0;

  while (!env.done && guard++ < 30) {
    const round = env.round;
    const before = env.observation();
    const start = [0, 1].map((seat) => snapshot(before.seats[seat], equipment[seat]));
    const choices = [];
    const decisions = [];
    const entries = [];

    for (let seat = 0; seat < 2; seat += 1) {
      const policy = policies[seat];
      const choice = chooseAiMove({
        difficulty: policy.id,
        self: env.fighters[seat],
        opp: env.fighters[1 - seat],
        round,
        rng: random,
        policy,
        state: ruleStates[seat],
      });
      choices.push(choice);
      decisions.push(decisionRecord(choice, seat, policy, round));
      const buyIndices = Array.isArray(choice.buyIndices)
        ? choice.buyIndices
        : choice.buyIndex >= 0 ? [choice.buyIndex] : [];
      entries.push(buyIndices.length
        ? { action: choice.action, buys: [...buyIndices] }
        : { action: choice.action });
    }

    const out = env.step(entries);
    for (let seat = 0; seat < 2; seat += 1) {
      const buyIndices = Array.isArray(choices[seat].buyIndices)
        ? choices[seat].buyIndices
        : choices[seat].buyIndex >= 0 ? [choices[seat].buyIndex] : [];
      for (const index of buyIndices) equipment[seat][index] += 1;
      if (isRuleAiPolicy(policies[seat])) {
        updateRuleAiState(ruleStates[seat], out.events, seat);
      }
    }
    const after = out.observation;
    const end = [0, 1].map((seat) => snapshot(after.seats[seat], equipment[seat]));
    const terminal = out.done
      ? {
          type: out.result.type,
          winnerSeat: out.result.winner,
          reason: out.result.reason,
          returns: [...out.rewards],
        }
      : null;
    rounds.push({
      round,
      start,
      decisions,
      actions: entries.map((entry) => entry.action),
      events: out.events,
      end,
      terminal,
    });
  }

  if (!env.done) throw new Error('模型互搏在安全回合上限内未结束');
  const finalObservation = env.observation();
  const policyMeta = policies.map(selfplayPolicyMeta);
  const winnerSeat = env.result.winner;
  const players = [0, 1].map((seat) => {
    const fighter = env.fighters[seat];
    const trait = fighter.traitView();
    return {
      seat,
      role: 'model',
      policyId: policies[seat].id,
      heroIndex: env.heroes[seat],
      hero: fighter.name,
      trait: fighter.trait,
      traitName: trait?.name || null,
      skillIndex: env.skills[seat],
      skill: fighter.skill.name,
      outcome:
        winnerSeat === null
          ? env.result.type
          : winnerSeat === seat ? 'win' : 'lose',
      final: snapshot(finalObservation.seats[seat], equipment[seat]),
    };
  });

  return {
    schema: SELFPLAY_SCHEMA,
    id: id || newSelfplayId(date),
    ts: timestamp,
    time: formatLocalTime(date),
    rules: rulesSnapshot(),
    policies: policyMeta,
    players,
    result: {
      type: env.result.type,
      winnerSeat,
      winnerPolicyId: winnerSeat === null ? null : policies[winnerSeat].id,
      reason: env.result.reason,
      rounds: rounds.length,
      returns: winnerSeat === null ? [0, 0] : [winnerSeat === 0 ? 1 : -1, winnerSeat === 1 ? 1 : -1],
    },
    rounds,
  };
}

/** 加载现有统一模型池；单个损坏权重不会阻止其他模型继续互搏。 */
export function loadSelfplayPolicies({
  weightsDir = AI_WEIGHTS_DIR,
  order = null,
} = {}) {
  const policies = [];
  const errors = [];
  for (const id of order || unifiedAiPolicyOrder(weightsDir)) {
    if (!aiPolicyExists(id, weightsDir)) continue;
    try {
      policies.push(loadAiPolicy(id, weightsDir));
    } catch (error) {
      errors.push({ id, error: error.message });
    }
  }
  return { policies, errors };
}

/**
 * 常驻后台互搏器。默认每 30 秒打一局，启动后先立即跑一局。
 * 计时器使用 unref，不会阻止服务正常退出。
 */
export function createSelfPlayWorker({
  intervalMs = DEFAULT_SELFPLAY_INTERVAL_MS,
  initialDelayMs = 250,
  weightsDir = AI_WEIGHTS_DIR,
  order = null,
  rng = Math.random,
  now = () => Date.now(),
  dataFile = SELFPLAY_TRAINING_FILE,
  append = appendSelfplayTraining,
} = {}) {
  const safeInterval = Math.max(1000, Number(intervalMs) || DEFAULT_SELFPLAY_INTERVAL_MS);
  let policies = [];
  let policyErrors = [];
  let active = false;
  let timer = null;
  let matchesCompleted = 0;
  let failures = 0;
  let lastMatch = null;
  let lastMatchAt = null;
  let lastError = null;

  function ensurePolicies() {
    if (!policies.length) {
      const loaded = loadSelfplayPolicies({ weightsDir, order });
      policies = loaded.policies;
      policyErrors = loaded.errors;
    }
  }

  function runOnce() {
    ensurePolicies();
    if (!policies.length) {
      throw new Error(
        policyErrors.length
          ? `没有可用的互搏模型：${policyErrors.map((item) => item.id).join(', ')}`
          : '没有可用的互搏模型',
      );
    }
    const pair = chooseSelfplayPolicyPair(policies, rng);
    const timestamp = Number(now());
    const record = runSelfplayMatch({
      policies: pair,
      rng,
      now: Number.isFinite(timestamp) ? timestamp : Date.now(),
    });
    append(record);
    matchesCompleted += 1;
    lastMatchAt = record.ts;
    lastMatch = {
      id: record.id,
      ts: record.ts,
      policies: pair.map((policy) => policy.id),
      winnerPolicyId: record.result.winnerPolicyId,
      rounds: record.result.rounds,
      resultType: record.result.type,
    };
    lastError = null;
    return record;
  }

  function schedule(delay) {
    if (!active) return;
    timer = setTimeout(() => {
      timer = null;
      try {
        runOnce();
      } catch (error) {
        failures += 1;
        lastError = error.message;
      }
      schedule(safeInterval);
    }, Math.max(0, delay));
    timer.unref?.();
  }

  function start() {
    if (active) return;
    ensurePolicies();
    if (!policies.length) {
      failures += 1;
      lastError = '没有可用的互搏模型';
      return;
    }
    active = true;
    schedule(Math.max(0, Number(initialDelayMs) || 0));
  }

  function stop() {
    active = false;
    if (timer) clearTimeout(timer);
    timer = null;
  }

  function status() {
    return {
      enabled: true,
      active,
      intervalMs: safeInterval,
      dataFile,
      policyIds: policies.map((policy) => policy.id),
      policyErrors: policyErrors.map((item) => ({ ...item })),
      matchesCompleted,
      failures,
      lastMatch,
      lastMatchAt,
      lastError,
    };
  }

  return { start, stop, runOnce, status };
}
