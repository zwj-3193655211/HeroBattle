// server.mjs - 英雄对决 · 本机房主服务（Node.js 内置模块，零依赖）
// 作用：托管网页客户端 + 房间管理 + 服务端权威对局判定（HTTP 接口 + SSE 推送）
// 启动：node server.mjs   （或 PORT=9000 node server.mjs）

import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import crypto from 'node:crypto';
import { spawn } from 'node:child_process';
import { fileURLToPath, pathToFileURL } from 'node:url';
import {
  MAX_ROUNDS,
  HERO_POOL,
  SKILL_LIST,
  EQUIPMENT_POOL,
  RULES_TEXT,
  TRAIT_PARAMS,
  ACTIONS,
  createFighter,
  resolveRoundDetailed,
  judgeRound,
} from './game.mjs';
import { appendMatch, appendHumanTraining, listMatches, getMatch, newMatchId } from './store.mjs';
import {
  AI_DIFFICULTIES,
  AI_DIFFICULTY_ORDER,
  UNIFIED_AI_NAME,
  RULE_AI_LOADOUT,
  chooseUnifiedAiDifficulty,
  chooseAiLoadout,
  chooseAiMove,
  createRuleAiState,
  isRuleAiPolicyId,
  loadAiPolicy,
  updateRuleAiState,
} from './ai.mjs';
import { FEATURE_NAMES, buildFeatures } from './sim/hb-env.mjs';
import {
  DEFAULT_SELFPLAY_INTERVAL_MS,
  createSelfPlayWorker,
} from './selfplay.mjs';

const __filename = fileURLToPath(import.meta.url);
const ROOT_DIR = path.dirname(__filename);
const PUBLIC_DIR = path.join(ROOT_DIR, 'public');

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.ico': 'image/x-icon',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
};

const STATIC_FILES = {
  '/': path.join(PUBLIC_DIR, 'index.html'),
  '/index.html': path.join(PUBLIC_DIR, 'index.html'),
  '/app.js': path.join(PUBLIC_DIR, 'app.js'),
  '/stage.js': path.join(PUBLIC_DIR, 'stage.js'),
  '/heroes.js': path.join(PUBLIC_DIR, 'heroes.js'),
  '/heroes.png': path.join(PUBLIC_DIR, 'heroes.png'),
  '/title-duel.png': path.join(PUBLIC_DIR, 'title-duel.png'),
  '/title.png': path.join(PUBLIC_DIR, 'title.png'),
  '/bluff.png': path.join(PUBLIC_DIR, 'bluff.png'),
  '/valley.png': path.join(PUBLIC_DIR, 'valley.png'),
  '/icons.png': path.join(PUBLIC_DIR, 'icons.png'),
  '/crest.png': path.join(PUBLIC_DIR, 'crest.png'),
  '/style.css': path.join(PUBLIC_DIR, 'style.css'),
  '/favicon.ico': path.join(ROOT_DIR, 'favicon.ico'),
};

// ─────────────── 内网穿透（cpolar，可选）────────────────
// 查找顺序：--cpolar / CPOLAR_PATH 显式指定 → 项目内 tools/cpolar/ → 旧默认路径 → PATH。
// 找不到时只提示安装方式，服务继续以局域网模式运行。
const LEGACY_CPOLAR = 'D:\\tools\\cpolar\\cpolar.exe';
const CPOLAR_BINARY = process.platform === 'win32' ? 'cpolar.exe' : 'cpolar';
const PROJECT_CPOLAR = path.join(ROOT_DIR, 'tools', 'cpolar', CPOLAR_BINARY);

export function resolveCpolarPath(explicit = null, options = {}) {
  if (explicit) return explicit;
  const binary = options.binary || CPOLAR_BINARY;
  const candidates = options.candidates || [
    PROJECT_CPOLAR,
    LEGACY_CPOLAR,
    ...(process.platform === 'win32'
      ? ['C:\\Program Files\\cpolar\\cpolar.exe']
      : ['/usr/local/bin/cpolar', '/usr/bin/cpolar']),
  ];
  for (const candidate of candidates) {
    if (candidate && fs.existsSync(candidate)) return candidate;
  }
  const pathEnv = options.pathEnv ?? process.env.PATH ?? '';
  for (const dir of pathEnv.split(path.delimiter)) {
    if (!dir) continue;
    const candidate = path.join(dir, binary);
    if (fs.existsSync(candidate)) return candidate;
  }
  return options.fallback || PROJECT_CPOLAR;
}

/** 隧道状态：整个进程共享，供网页端读取 */
const tunnel = {
  status: 'off', // off | starting | ready | error
  publicUrl: null,
  error: null,
  exe: null,
  child: null,
};

/** 运行时信息（端口等），供网页端展示；Electron 桌面版嵌入启动时也会写入实际端口 */
export const runtime = { port: null };

/** 从 cpolar 的输出行里提取公网地址 */
function parsePublicUrl(line) {
  let m = line.match(/Tunnel established at (https?:\/\/[^\s"]+)/);
  if (m) return m[1];
  m = line.match(/"PublicUrl":"(https?:\/\/[^"]+)"/);
  if (m) return m[1];
  return null;
}
/** 启动中的隧道 Promise（避免并发重复拉起 cpolar） */
let tunnelStartPromise = null;

/** cpolar 需要直连自己的服务器；外部 shell 里的 HTTP(S)_PROXY 会让它连到本地代理而超时 */
export function cpolarProcessEnv(env = process.env) {
  const cleaned = { ...env };
  for (const key of ['HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy']) {
    delete cleaned[key];
  }
  return cleaned;
}

function killTunnelChild(child) {
  if (!child || child.killed) return;
  try {
    if (process.platform === 'win32') {
      spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' });
    } else {
      child.kill('SIGTERM');
    }
  } catch { /* ignore */ }
}
/**
 * 启动 cpolar http 隧道，返回 { publicUrl, error }。
 * cpolar 的原始输出会包含 authtoken 等敏感信息，因此只在内存里解析，绝不打印。
 */
/** 单次尝试：启动 cpolar 并等待公网地址；失败时清理子进程以便重试 */
function runCpolarAttempt(exe, port, timeoutMs) {
  return new Promise((resolve) => {
    let child;
    try {
      child = spawn(exe, ['http', '-log=stdout', String(port)], {
        windowsHide: true,
        stdio: ['ignore', 'pipe', 'pipe'],
        env: cpolarProcessEnv(),
      });
    } catch (e) {
      tunnel.status = 'error';
      tunnel.error = `无法启动 cpolar：${e.message}`;
      return resolve({ publicUrl: null, error: tunnel.error });
    }

    tunnel.child = child;
    tunnel.exe = exe;
    tunnel.status = 'starting';

    let settled = false;
    let httpUrl = null;
    let httpsUrl = null;
    let preferTimer = null;

    const finish = (url) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (preferTimer) clearTimeout(preferTimer);
      tunnel.status = 'ready';
      tunnel.publicUrl = url;
      tunnel.error = null;
      resolve({ publicUrl: url, error: null });
    };

    const timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      killTunnelChild(child);
      tunnel.child = null;
      tunnel.status = 'error';
      tunnel.error = `等待 cpolar 公网地址超时（单次已等待 ${Math.round(timeoutMs / 1000)} 秒；可能是网络波动或 cpolar 账号问题）`;
      resolve({ publicUrl: null, error: tunnel.error });
    }, timeoutMs);

    const onLine = (line) => {
      const url = parsePublicUrl(line);
      if (!url) return;
      if (url.startsWith('https://')) {
        httpsUrl = url;
        finish(httpsUrl);
        return;
      }
      httpUrl = url;
      // cpolar 会先后给出 http / https 两条地址，优先等 https（更安全、手机浏览器更友好）
      if (!preferTimer) {
        preferTimer = setTimeout(() => finish(httpsUrl || httpUrl), 6000);
      }
    };

    child.stdout.on('data', (buf) => {
      for (const line of buf.toString('utf8').split(/\r?\n/)) onLine(line);
    });
    child.stderr.on('data', () => { /* 丢弃原始输出，避免泄露 authtoken */ });
    child.on('error', (e) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      killTunnelChild(child);
      tunnel.child = null;
      tunnel.status = 'error';
      tunnel.error = `cpolar 启动失败：${e.message}`;
      resolve({ publicUrl: null, error: tunnel.error });
    });
    child.on('exit', (code) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      tunnel.child = null;
      tunnel.status = 'error';
      tunnel.error = `cpolar 已退出（代码 ${code}）`;
      resolve({ publicUrl: httpsUrl || httpUrl, error: tunnel.error });
    });
  });
}

/**
 * 启动 cpolar http 隧道，返回 { publicUrl, error }。
 * cpolar 的原始输出会包含 authtoken 等敏感信息，因此只在内存里解析，绝不打印。
 * cpolar 免费节点偶发握手超时，因此默认单次 40 秒、失败自动重试（最多 3 次）。
 */
export function startCpolar(exe, port, timeoutMs = 40000, attempts = 3) {
  if (tunnel.status === 'ready' && tunnel.publicUrl) {
    return Promise.resolve({ publicUrl: tunnel.publicUrl, error: null });
  }
  if (tunnelStartPromise) return tunnelStartPromise;
  tunnelStartPromise = (async () => {
    let lastError = '等待 cpolar 公网地址超时';
    for (let attempt = 1; attempt <= attempts; attempt++) {
      if (attempt > 1) {
        tunnel.status = 'starting';
        await new Promise((r) => setTimeout(r, 1500));
      }
      const result = await runCpolarAttempt(exe, port, timeoutMs);
      if (result.publicUrl) return result;
      lastError = result.error || lastError;
    }
    tunnel.status = 'error';
    tunnel.error = lastError;
    return { publicUrl: null, error: lastError };
  })().finally(() => {
    tunnelStartPromise = null;
  });
  return tunnelStartPromise;
}

/** 关闭隧道子进程 */
export function stopCpolar() {
  killTunnelChild(tunnel.child);
  tunnel.child = null;
  tunnel.status = 'off';
  tunnel.publicUrl = null;
  tunnel.error = null;
  tunnelStartPromise = null;
}

class ApiError extends Error {
  constructor(message, status = 400) {
    super(message);
    this.status = status;
  }
}

function sendJson(res, status, obj) {
  const data = Buffer.from(JSON.stringify(obj), 'utf8');
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': data.length,
    'Cache-Control': 'no-store',
  });
  res.end(data);
}

function readJson(req, limit = 100 * 1024) {
  return new Promise((resolve) => {
    const chunks = [];
    let size = 0;
    req.on('data', (c) => {
      size += c.length;
      if (size <= limit) chunks.push(c);
    });
    req.on('end', () => {
      try {
        const raw = Buffer.concat(chunks).toString('utf8').trim();
        const parsed = raw ? JSON.parse(raw) : {};
        resolve(parsed && typeof parsed === 'object' ? parsed : {});
      } catch {
        resolve({});
      }
    });
    req.on('error', () => resolve({}));
  });
}

function cleanName(raw) {
  const name = String(raw ?? '').trim().replace(/\s+/g, ' ');
  if (!name) throw new ApiError('请输入昵称');
  if ([...name].length > 12) throw new ApiError('昵称最多 12 个字');
  return name;
}

function otherIndex(idx) {
  return 1 - idx;
}

/**
 * 创建游戏服务实例（房间状态封装在闭包内，方便测试与多实例）。
 */
export function createHeroServer(options = {}) {
  /** @type {Map<string, any>} */
  const rooms = new Map();
  const selfplayWorker = options.selfplay || null;

  for (const difficulty of AI_DIFFICULTY_ORDER) {
    try {
      loadAiPolicy(difficulty);
    } catch (e) {
      console.warn(`[AI] 无法加载 ${difficulty} 权重：${e.message}`);
    }
  }

  function formatLocalTime(now = new Date()) {
    const pad = (n) => String(n).padStart(2, '0');
    return (
      `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ` +
      `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`
    );
  }

  function actionMaskFor(fighter) {
    return ACTIONS.map((action) => (action === 'skill' && fighter.coolDown > 0 ? 0 : 1));
  }

  function buyChoiceMaskFor(fighter) {
    return [1, ...EQUIPMENT_POOL.map((item) => (fighter.gold >= item.price ? 1 : 0))];
  }

  function trainingFighterSnapshot(slot, equipment = null) {
    const h = slot.hero;
    const traitView = h.traitView();
    const crit = h.getCritProfile();
    return {
      name: slot.name,
      hero: h.name,
      trait: h.trait,
      traitName: traitView?.name || null,
      traitNote: traitView?.note || '',
      traitStacks: traitView?.stacks ?? 0,
      guardBlessed: Boolean(traitView?.blessed),
      health: Math.max(0, h.health),
      initialHealth: h.initialHealth,
      healthLost: h.healthLost,
      attackPower: h.getAttack(),
      rawAttackPower: h.attackPower,
      gold: h.gold,
      coolDown: h.coolDown,
      skillUses: h.num,
      skill: h.skill.name,
      skillDamage: h.skill.damage || 0,
      skillHeal: h.skill.heal || 0,
      blockValue: h.getBlockValue(),
      critChance: crit.chance,
      critMult: crit.mult,
      equipment: equipment ? [...equipment] : new Array(EQUIPMENT_POOL.length).fill(0),
      actionMask: actionMaskFor(h),
      buyMask: buyChoiceMaskFor(h),
    };
  }

  function isHumanTrainingRoom(room) {
    return room.mode === 'ai';
  }

  function trainingPolicyMeta(difficulty) {
    try {
      const policy = loadAiPolicy(difficulty);
      const inference = policy.inference || {};
      return {
        id: policy.id,
        label: policy.label,
        description: policy.description,
        format: policy.format,
        temperature: Number.isFinite(inference.temperature) ? inference.temperature : null,
        randomActionRate: Number.isFinite(inference.random_action_rate) ? inference.random_action_rate : null,
        randomBuyRate: Number.isFinite(inference.random_buy_rate) ? inference.random_buy_rate : null,
        checkpoint: policy.source?.checkpoint || null,
        update: Number.isFinite(policy.source?.update) ? policy.source.update : null,
      };
    } catch {
      return {
        id: null,
        label: AI_DIFFICULTIES[difficulty]?.label || difficulty,
        description: '',
        format: null,
        temperature: null,
        randomActionRate: null,
        randomBuyRate: null,
        checkpoint: null,
        update: null,
      };
    }
  }

  /** 历史记录只保存可展示的型号信息，不暴露 checkpoint 路径等内部字段。 */
  function historyAiModelMeta(difficulty) {
    if (!difficulty) return null;
    const policy = trainingPolicyMeta(difficulty);
    return {
      id: policy.id || difficulty,
      label: policy.label || AI_DIFFICULTIES[difficulty]?.label || difficulty,
      update: policy.update,
      temperature: policy.temperature,
    };
  }

  function createTrainingState(room) {
    return {
      schema: 'herobattle-human-v1',
      id: room.battleId,
      startedAt: Date.now(),
      startedTime: formatLocalTime(),
      policy: trainingPolicyMeta(room.difficulty),
      rules: {
        actions: [...ACTIONS],
        items: EQUIPMENT_POOL.map((item) => ({ ...item })),
        skills: SKILL_LIST.map((skill) => ({ ...skill })),
        traits: Object.fromEntries(Object.entries(TRAIT_PARAMS).map(([id, params]) => [id, { ...params }])),
        featureNames: [...FEATURE_NAMES],
      },
      equipment: [
        new Array(EQUIPMENT_POOL.length).fill(0),
        new Array(EQUIPMENT_POOL.length).fill(0),
      ],
      rounds: [],
      decisions: [],
      currentRound: null,
    };
  }

  function beginTrainingRound(room, roundNo) {
    if (!room.training) return;
    const currentRound = {
      round: roundNo,
      start: [
        trainingFighterSnapshot(room.players[0], room.training.equipment[0]),
        trainingFighterSnapshot(room.players[1], room.training.equipment[1]),
      ],
      human: { buys: [], action: null },
      ai: null,
      events: [],
      end: null,
      terminal: null,
    };
    room.training.currentRound = currentRound;
    room.training.rounds.push(currentRound);
  }

  function trainingDecisionState(room, slot) {
    const opp = room.players[otherIndex(slot.id)];
    return {
      self: trainingFighterSnapshot(slot, room.training.equipment[slot.id]),
      opp: trainingFighterSnapshot(opp, room.training.equipment[opp.id]),
    };
  }

  function sampleHumanBuy(room, slot, index) {
    if (!room.training) return null;
    if (!Number.isInteger(index) || index < 0 || index >= EQUIPMENT_POOL.length) return null;
    const opp = room.players[otherIndex(slot.id)];
    return {
      kind: 'human-buy',
      round: room.round,
      seat: slot.id,
      features: buildFeatures(slot.hero, opp.hero, room.round),
      actionMask: actionMaskFor(slot.hero),
      buyMask: buyChoiceMaskFor(slot.hero),
      state: trainingDecisionState(room, slot),
      chosen: {
        buyChoice: index + 1,
        buyIndex: index,
        item: EQUIPMENT_POOL[index].name,
      },
    };
  }

  function commitHumanBuy(room, slot, sample) {
    if (!room.training || !sample) return;
    const { buyChoice, buyIndex, item } = sample.chosen;
    room.training.equipment[slot.id][buyIndex] += 1;
    room.training.decisions.push(sample);
    if (room.training.currentRound) {
      room.training.currentRound.human.buys.push({
        round: room.round,
        buyChoice,
        buyIndex,
        item,
      });
    }
  }

  function sampleHumanAction(room, slot, action) {
    if (!room.training) return null;
    const opp = room.players[otherIndex(slot.id)];
    const purchasesThisRound = room.training.currentRound
      ? room.training.currentRound.human.buys.map((entry) => entry.buyIndex)
      : [];
    return {
      kind: 'human-action',
      round: room.round,
      seat: slot.id,
      features: buildFeatures(slot.hero, opp.hero, room.round),
      actionMask: actionMaskFor(slot.hero),
      buyMask: buyChoiceMaskFor(slot.hero),
      state: trainingDecisionState(room, slot),
      chosen: {
        action,
        actionIndex: ACTIONS.indexOf(action),
        purchasesThisRound,
        noPurchaseThisRound: purchasesThisRound.length === 0,
      },
    };
  }

  function commitHumanAction(room, sample) {
    if (!room.training || !sample) return;
    room.training.decisions.push(sample);
    if (room.training.currentRound) {
      room.training.currentRound.human.action = { ...sample.chosen };
    }
  }

  function sampleAiDecision(room, ai, choice) {
    if (!room.training) return null;
    const human = room.players[0];
    const features = Array.isArray(choice.features)
      ? [...choice.features]
      : buildFeatures(ai.hero, human.hero, room.round);
    const actionMask = Array.isArray(choice.actionMask)
      ? [...choice.actionMask]
      : actionMaskFor(ai.hero);
    const buyMask = Array.isArray(choice.buyMask)
      ? [...choice.buyMask]
      : buyChoiceMaskFor(ai.hero);
    const buyIndices = Array.isArray(choice.buyIndices)
      ? [...choice.buyIndices]
      : choice.buyIndex >= 0 ? [choice.buyIndex] : [];
    return {
      kind: 'ai',
      round: room.round,
      seat: ai.id,
      features,
      actionMask,
      buyMask,
      state: trainingDecisionState(room, ai),
      chosen: {
        action: choice.action,
        actionIndex: choice.actionIndex,
        buyChoice: choice.buyChoice,
        buyIndex: choice.buyIndex,
        item: choice.buyIndex >= 0 ? EQUIPMENT_POOL[choice.buyIndex].name : null,
        buyIndices,
        items: buyIndices.map((index) => EQUIPMENT_POOL[index].name),
      },
      policyId: choice.policyId,
      fallback: !!choice.fallback,
      temperature: choice.temperature ?? null,
      randomActionRate: choice.randomActionRate ?? null,
      randomBuyRate: choice.randomBuyRate ?? null,
      actionProbabilities: choice.actionProbabilities || null,
      buyProbabilities: choice.buyProbabilities || null,
    };
  }

  function commitAiDecision(room, ai, sample, boughtIndices = []) {
    if (!room.training || !sample) return;
    const purchased = Array.isArray(boughtIndices) ? boughtIndices : [];
    for (const index of purchased) room.training.equipment[ai.id][index] += 1;
    const bought = purchased.length > 0;
    room.training.decisions.push(sample);
    if (room.training.currentRound) {
      room.training.currentRound.ai = {
        ...sample.chosen,
        bought,
        boughtIndices: [...purchased],
        policyId: sample.policyId,
        fallback: sample.fallback,
        temperature: sample.temperature,
      };
    }
  }

  function finishTrainingRound(room, actions, events, verdict) {
    if (!room.training?.currentRound) return;
    const currentRound = room.training.currentRound;
    currentRound.actions = [...actions];
    currentRound.events = events;
    currentRound.end = [
      trainingFighterSnapshot(room.players[0], room.training.equipment[0]),
      trainingFighterSnapshot(room.players[1], room.training.equipment[1]),
    ];
    currentRound.terminal = verdict
      ? { type: verdict.type, winner: verdict.winner, reason: verdict.reason }
      : null;
  }

  function buildHumanTrainingRecord(room, matchRecord) {
    const training = room.training;
    const result = room.result;
    const outcomeFor = (seat) => {
      if (result.type !== 'win') return result.type;
      return result.winnerId === seat ? 'win' : 'lose';
    };
    const players = room.players.map((slot) => {
      const fighter = slot.hero;
      const traitView = fighter.traitView();
      return {
        seat: slot.id,
        role: slot.isAI ? 'ai' : 'human',
        name: slot.name,
        heroIndex: HERO_POOL.findIndex((hero) => hero.name === fighter.name),
        hero: fighter.name,
        trait: fighter.trait,
        traitName: traitView?.name || null,
        skillIndex: SKILL_LIST.findIndex((skill) => skill.name === fighter.skill.name),
        skill: fighter.skill.name,
        outcome: outcomeFor(slot.id),
        final: trainingFighterSnapshot(slot, training.equipment[slot.id]),
      };
    });
    return {
      schema: training.schema,
      id: training.id,
      ts: Date.now(),
      time: formatLocalTime(),
      startedAt: training.startedAt,
      startedTime: training.startedTime,
      matchId: matchRecord?.id || null,
      room: room.code,
      mode: room.mode,
      difficulty: room.difficulty,
      policy: training.policy,
      rules: training.rules,
      players,
      result: {
        type: result.type,
        winnerSeat: result.winnerId,
        winnerName: result.winnerName,
        reason: result.reason,
        rounds: matchRecord?.rounds ?? room.round,
      },
      rounds: training.rounds,
      decisions: training.decisions,
    };
  }

  // ---------- 房间基础操作 ----------

  function newSlot(idx, name, opts = {}) {
    return {
      id: idx,
      token: crypto.randomUUID(),
      name,
      hero: null,
      selected: false,
      submittedAction: null,
      clients: new Set(), // SSE 响应对象
      isAI: false,
      difficulty: null,
      aiState: null,
      ...opts,
    };
  }

  function newRoom(code, opts = {}) {
    return {
      code,
      createdAt: Date.now(),
      touchedAt: Date.now(),
      phase: 'waiting', // waiting | selecting | playing | finished
      round: 1,
      log: [], // [{ round: number, lines: string[], actions?: [a0, a1], events?: object[] }]
      result: null, // { type, winnerId, winnerName, reason }
      rematchVotes: new Set(),
      players: [null, null],
      mode: opts.mode || 'pvp', // pvp | duel | ai
      // 决斗隐藏规则：PvP 决斗为 mode='duel'；人机决斗为 mode='ai' + duel=true（AI 内部仍读取完整信息）
      duel: opts.duel === true || (opts.mode || 'pvp') === 'duel',
      difficulty: opts.difficulty || null,
      battleId: null,
      training: null,
    };
  }

  function sweepRooms() {
    const now = Date.now();
    for (const [code, room] of rooms) {
      const idle = now - room.touchedAt > 12 * 3600 * 1000;
      const empty = room.players.every((p) => !p);
      if (empty || (idle && room.players.every((p) => !p || p.clients.size === 0))) {
        for (const p of room.players) {
          if (p) for (const c of p.clients) { try { c.end(); } catch { /* ignore */ } }
        }
        rooms.delete(code);
      }
    }
  }

  function createRoom(name, opts = {}) {
    sweepRooms();
    let code;
    do {
      code = String(Math.floor(1000 + Math.random() * 9000));
    } while (rooms.has(code));
    const room = newRoom(code, opts);
    room.players[0] = newSlot(0, name);
    rooms.set(code, room);
    return room;
  }

  function locate(body) {
    const code = String(body.room ?? '').trim();
    const token = String(body.token ?? '');
    const room = rooms.get(code);
    if (!room) throw new ApiError('房间不存在', 404);
    const idx = room.players.findIndex((p) => p && p.token === token);
    if (idx === -1) throw new ApiError('身份已失效，请重新加入', 403);
    return { room, idx, slot: room.players[idx] };
  }

  function resetSlot(slot) {
    slot.hero = null;
    slot.selected = false;
    slot.submittedAction = null;
    slot.aiState = slot.isAI ? createRuleAiState() : null;
  }

  function startSelecting(room) {
    room.phase = 'selecting';
    room.round = 1;
    room.log = [];
    room.roundLogNotes = [];
    room.result = null;
    room.battleId = null;
    room.training = null;
    room.rematchVotes.clear();
    for (const p of room.players) if (p) resetSlot(p);
  }

  function resetToWaiting(room) {
    room.phase = 'waiting';
    room.round = 1;
    room.log = [];
    room.roundLogNotes = [];
    room.result = null;
    room.battleId = null;
    room.training = null;
    room.rematchVotes.clear();
    for (const p of room.players) if (p) resetSlot(p);
  }

  function battleLogActor(slot) {
    if (!slot) return '—';
    return slot.hero?.name ? `${slot.name}（${slot.hero.name}）` : slot.name;
  }

  function purchaseLogLine(slot, itemName) {
    return `🛒 ${battleLogActor(slot)} 购买了「${itemName}」`;
  }

  function startBattle(room) {
    const [p0, p1] = room.players;
    room.phase = 'playing';
    room.round = 1;
    room.result = null;
    room.rematchVotes.clear();
    room.battleId = newMatchId();
    room.training = null;
    room.roundLogNotes = [];
    room.log = [
      {
        round: 0,
        lines: [
          `⚔️ 战斗开始：${p0.name}（${p0.hero.name} · ${p0.hero.skill.name}） 对阵 ${p1.name}（${p1.hero.name} · ${p1.hero.skill.name}）`,
        ],
      },
    ];
    if (isHumanTrainingRoom(room)) {
      room.training = createTrainingState(room);
      beginTrainingRound(room, room.round);
    }
  }

  function resolveRoomRound(room, preLines = []) {
    const [p0, p1] = room.players;
    const roundNo = room.round;
    const actions = [p0.submittedAction, p1.submittedAction];
    p0.hero.currentAction = actions[0];
    p1.hero.currentAction = actions[1];

    const roundNotes = room.roundLogNotes || [];
    room.roundLogNotes = [];
    const { lines, events } = resolveRoundDetailed(
      p0.hero,
      p1.hero,
      Math.random,
      [battleLogActor(p0), battleLogActor(p1)],
    );
    if (room.mode === 'ai' && isRuleAiPolicyId(room.difficulty)) {
      const ai = room.players.find((player) => player?.isAI);
      if (ai) {
        ai.aiState ||= createRuleAiState();
        updateRuleAiState(ai.aiState, events, ai.id);
      }
    }
    room.log.push({
      round: roundNo,
      lines: [...roundNotes.map((note) => note.line), ...preLines, ...lines],
      actions,
      events,
      notes: roundNotes,
      logVersion: 3,
    });
    p0.submittedAction = null;
    p1.submittedAction = null;

    const verdict = judgeRound(p0.hero, p1.hero, roundNo, [battleLogActor(p0), battleLogActor(p1)]);
    finishTrainingRound(room, actions, events, verdict);
    if (verdict) {
      const winnerId = verdict.winner === 'a' ? p0.id : verdict.winner === 'b' ? p1.id : null;
      const winnerName = verdict.winner === 'a' ? p0.name : verdict.winner === 'b' ? p1.name : null;
      room.result = {
        type: verdict.type,
        winnerId,
        winnerName,
        reason: verdict.reason,
        recordId: null,
      };
      room.phase = 'finished';
      room.log.push({ round: 0, lines: [`🏁 ${verdict.reason}`], events: [] });

      // 存档本局，供之后查看战绩与复盘
      let savedRecord = null;
      try {
        const record = buildRecord(room);
        appendMatch(record);
        room.result.recordId = record.id;
        savedRecord = record;
      } catch (e) {
        console.error('存档失败：', e.message);
      }
      if (room.training) {
        try {
          appendHumanTraining(buildHumanTrainingRecord(room, savedRecord));
        } catch (e) {
          console.error('真人决策记录保存失败：', e.message);
        }
        room.training = null;
      }
    } else {
      room.round = roundNo + 1;
      beginTrainingRound(room, room.round);
    }
  }

  /** 人机房间：AI 在玩家确认阵容后选择英雄与技能（专精模型固定其英雄，技能仍随机） */
  function selectAiFighter(room) {
    const ai = room.players.find((p) => p && p.isAI);
    if (!ai || ai.selected) return;
    const useRuleLoadout = isRuleAiPolicyId(room.difficulty);
    const loadout = chooseAiLoadout(room.difficulty);
    if (useRuleLoadout) ai.aiState ||= createRuleAiState();
    ai.hero = createFighter(loadout.heroIndex, loadout.skillIndex);
    ai.selected = true;
  }

  /** 人机房间：AI 选择本回合行动，并在结算前最多购买一件装备 */
  function prepareAiMove(room) {
    const human = room.players[0];
    const ai = room.players[1];
    if (!ai || !ai.isAI || !ai.hero || !human || !human.hero) {
      throw new ApiError('人机对战状态异常', 500);
    }
    const choice = chooseAiMove({
      difficulty: room.difficulty,
      self: ai.hero,
      opp: human.hero,
      round: room.round,
      state: ai.aiState,
    });
    const trainingSample = sampleAiDecision(room, ai, choice);
    const notes = [];
    const buyIndices = Array.isArray(choice.buyIndices)
      ? choice.buyIndices
      : choice.buyIndex >= 0 ? [choice.buyIndex] : [];
    const boughtIndices = [];
    for (const index of buyIndices) {
      const bought = ai.hero.buy(index);
      if (bought.ok) {
        boughtIndices.push(index);
        notes.push(purchaseLogLine(ai, bought.item.name));
      }
    }
    commitAiDecision(room, ai, trainingSample, boughtIndices);
    ai.submittedAction = choice.action;
    return notes;
  }

  function resolveAiRound(room) {
    const notes = prepareAiMove(room);
    resolveRoomRound(room, notes);
  }

  /** 把一局对局整理成可存档、可复盘的记录 */
  function buildRecord(room) {
    const now = new Date();
    const time = formatLocalTime(now);
    const mk = (slot) => ({
      id: slot.id,
      name: slot.name,
      hero: slot.hero.toView(),
      gold: slot.hero.gold,
      finalHp: Math.max(0, slot.hero.health),
      result:
        room.result.type === 'win'
          ? room.result.winnerId === slot.id ? 'win' : 'lose'
          : room.result.type,
    });
    return {
      id: room.battleId || newMatchId(),
      ts: now.getTime(),
      time,
      room: room.code,
      rounds: room.round,
      result: {
        type: room.result.type,
        winnerId: room.result.winnerId,
        winnerName: room.result.winnerName,
        reason: room.result.reason,
      },
      players: room.players.map(mk),
      mode: room.mode,
      duel: !!room.duel,
      // 对局进行中不公开型号；结束后的历史记录通过 aiModel 记录本局真实对手。
      aiModel: room.mode === 'ai' ? historyAiModelMeta(room.difficulty) : null,
      difficulty: room.mode === 'ai' ? 'unified' : null,
      log: room.log,
    };
  }

  const DUEL_ACTION_LABEL = {
    attack: '普攻',
    skill: '技能',
    pray: '祈福',
    heal: '恢复',
    block: '格挡',
  };

  /**
   * 决斗模式进行中：公开双方英雄、技能以及每回合行动、伤害、治疗与格挡结果；
   * 只隐藏对手当前生命/攻击/金币/血条与购买记录。
   * 回合战报按「你 / 对手」署名重建，避免同英雄对局时战报无法区分双方。
   */
  function duelPublicLog(room, viewerSlotId) {
    const who = (idx) => {
      const p = room.players[idx];
      return p && p.id === viewerSlotId ? '你' : '对手';
    };
    const superNote = (ev) => (ev.superEffective ? '（✨ 效果超群）' : '');
    const critNote = (ev) => `${ev.crit ? '（暴击）' : ''}${superNote(ev)}`;
    const grazeGrowthNote = (ev) => {
      const growth = ev.grazeGrowth;
      if (!growth) return '';
      if (growth.increased) {
        const attack = growth.attackGain > 0 ? `，攻击力 +${growth.attackGain}` : '';
        return `；「穿隙」叠至 ${growth.afterStacks}/${growth.maxStacks} 层${attack}，后续穿透率 ${growth.beforePct}% → ${growth.afterPct}%`;
      }
      return `；「穿隙」已达 ${growth.maxStacks} 层上限（穿透率维持 ${growth.afterPct}%，攻击力不再增加）`;
    };
    return room.log.map((block) => {
      if (block.round <= 0) {
        return {
          round: 0,
          lines: Array.isArray(block.lines) && block.lines.length
            ? block.lines
            : ['⚔️ 决斗开始：双方英雄与技能公开；当前生命、攻击、金币与血条在结算前保持隐藏，每回合行动与伤害/治疗结果照常公开。'],
          events: [],
        };
      }
      const lines = [];
      for (const note of block.notes || []) {
        if (note.actor === viewerSlotId) lines.push(note.line);
      }
      if (Array.isArray(block.actions)) {
        const actionLabel = (idx) => {
          const act = block.actions[idx];
          const label = DUEL_ACTION_LABEL[act] || '—';
          const player = room.players[idx];
          const skill = player && player.hero && player.hero.skill && player.hero.skill.name;
          return act === 'skill' && skill ? `${label}「${skill}」` : label;
        };
        lines.push(`📋 本回合行动：你【${actionLabel(viewerSlotId)}】｜对手【${actionLabel(1 - viewerSlotId)}】`);
      }
      for (const ev of block.events || []) {
        const me = who(ev.actor);
        const opp = ev.target !== undefined ? who(ev.target) : '';
        if (ev.type === 'attack') {
          if (ev.outcome === 'counter') {
            lines.push(`⚔️ ${me} 格挡反击，对 ${opp} 造成 ${ev.damage} 点伤害${critNote(ev)}`);
          } else if (ev.outcome === 'hit') {
            lines.push(`🗡️ ${me} 攻击 ${opp}，造成 ${ev.damage} 点伤害${critNote(ev)}`);
          } else {
            lines.push(`🗡️ ${me} 攻击 ${opp}，攻击威力 ${ev.damage} 点${critNote(ev)}`);
            if (ev.outcome === 'tie') {
              lines.push('⚖️ 势均力敌：实际受到 0 点伤害，也没有格挡反击');
            } else if (ev.outcome === 'fullBlock') {
              lines.push(`🛡️ ${opp} 完全格挡，实际受到 0 点伤害`);
            } else if (ev.outcome === 'pierce') {
              lines.push(`🛡️ ${opp} 格挡了 ${ev.block} 点伤害，实际受到 ${ev.effective} 点伤害`);
            } else if (ev.outcome === 'graze') {
              if (ev.tie) {
                lines.push(`⚖️ 势均力敌：不触发格挡反击；但「穿隙」以 ${ev.penetrationPct}% 穿透 ${ev.penetrated} 点，最终对 ${opp} 造成 ${ev.effective} 点伤害${grazeGrowthNote(ev)}`);
              } else if (ev.fullBlock) {
                lines.push(`🛡️ ${opp} 的格挡值为 ${ev.block}，挡下 ${ev.blocked} 点；${me} 的「穿隙」以 ${ev.penetrationPct}% 穿透 ${ev.penetrated} 点，最终对 ${opp} 造成 ${ev.effective} 点伤害${grazeGrowthNote(ev)}`);
              } else {
                lines.push(`🛡️ ${opp} 的格挡值为 ${ev.block}，挡下 ${ev.blocked} 点；${me} 的「穿隙」以 ${ev.penetrationPct}% 穿透 ${ev.penetrated} 点，加上溢出 ${ev.overflow} 点，最终对 ${opp} 造成 ${ev.effective} 点伤害${grazeGrowthNote(ev)}`);
              }
            }
          }
        } else if (ev.type === 'skill') {
          const skillName = ev.skill ? `「${ev.skill}」` : '';
          if (ev.heal > 0) {
            lines.push(`💖 ${me} 使用技能${skillName}，回复 ${ev.heal} 点生命${ev.superEffective ? '（✨ 效果超群）' : ''}`);
          } else {
            lines.push(`🎇 ${me} 使用技能${skillName}，对 ${opp} 造成 ${ev.damage} 点伤害${ev.crit ? '（⚡ 技能暴击）' : ''}${superNote(ev)}`);
          }
        } else if (ev.type === 'pray') {
          if (!ev.success) {
            lines.push(`🍀 ${me} 的祈福被打断！`);
          } else if (ev.bonus === 'attack') {
            lines.push(`🍀 ${me} 祈福成功：金币 +${ev.gold ?? 100}，攻击 +${ev.attack ?? 10}${superNote(ev)}`);
          } else {
            lines.push(`🍀 ${me} 祈福成功：金币 +${ev.gold ?? 100}，生命 +${ev.health ?? 150}${superNote(ev)}`);
          }
        } else if (ev.type === 'heal') {
          if (!ev.success) {
            lines.push(`💔 ${me} 的恢复被打断！`);
          } else {
            lines.push(`💖 ${me} 恢复 ${ev.value} 点生命${superNote(ev)}`);
          }
        } else if (ev.type === 'block') {
          lines.push(`🛡️ ${me} 摆出了防御姿态`);
        }
      }
      return {
        round: block.round,
        actions: block.actions,
        lines,
        events: (block.events || []).map((ev) => ({ ...ev })),
      };
    });
  }

  // ---------- 推送 ----------

  function stateFor(room, slot) {
    const oppIdx = otherIndex(slot.id);
    const opp = room.players[oppIdx];
    const duelBlind = room.duel && room.phase === 'playing';
    const showOppHero = !duelBlind && (room.phase === 'playing' || room.phase === 'finished');
    // 决斗进行中只公开对手已选的英雄与技能；当前生命、攻击、金币、冷却等仍在 hero 中隐藏
    const oppIdentity = duelBlind && opp && opp.hero
      ? { name: opp.hero.name, skill: opp.hero.skill.name }
      : null;
    const logNotes = (room.roundLogNotes || [])
      .filter((note) => !duelBlind || note.actor === slot.id)
      .map((note) => note.line);

    let result = null;
    if (room.result) {
      const r = room.result;
      const outcome =
        r.type === 'win' ? (r.winnerId === slot.id ? 'win' : 'lose') : r.type; // draw | mutual
      result = {
        outcome,
        reason: r.reason,
        winnerName: r.winnerName,
        round: room.round,
        recordId: r.recordId || null,
      };
    }

    return {
      v: 1,
      room: room.code,
      mode: room.mode,
      duel: !!room.duel,
      // 对外不暴露本轮随机抽到的内部模型；真实编号只写入内部训练记录。
      difficulty: room.mode === 'ai' ? 'unified' : null,
      difficultyLabel: null,
      phase: room.phase,
      round: room.round,
      you: {
        id: slot.id,
        seat: slot.id, // 0 / 1，对应 log 里 events 的 actor、target
        name: slot.name,
        hero: slot.hero ? slot.hero.toView() : null,
        selected: slot.selected,
        submitted: slot.submittedAction !== null,
        submittedAction: slot.submittedAction,
        rematch: room.rematchVotes.has(slot.id),
        connected: slot.clients.size > 0,
      },
      opponent: opp
        ? {
            id: opp.id,
            name: opp.name,
            connected: opp.isAI ? true : opp.clients.size > 0,
            selected: opp.selected,
            submitted: opp.submittedAction !== null,
            rematch: room.rematchVotes.has(opp.id),
            isAI: !!opp.isAI,
            difficulty: null,
            hero: showOppHero && opp.hero ? opp.hero.toView() : null,
            heroIdentity: oppIdentity,
          }
        : null,
      log: duelBlind ? duelPublicLog(room, slot.id) : room.log,
      logNotes,
      result,
      server: {
        port: runtime.port,
        lan: lanAddresses(),
        public: tunnel.publicUrl,
        tunnelStatus: tunnel.status,
        tunnelError: tunnel.error,
      },
      meta: {
        heroes: HERO_POOL,
        skills: SKILL_LIST,
        shop: EQUIPMENT_POOL,
        maxRounds: MAX_ROUNDS,
        rules: RULES_TEXT,
      },
    };
  }

  function broadcast(room, onlySlotId = null) {
    room.touchedAt = Date.now();
    for (const slot of room.players) {
      if (!slot) continue;
      if (onlySlotId !== null && slot.id !== onlySlotId) continue;
      for (const res of [...slot.clients]) {
        try {
          res.write(`data: ${JSON.stringify(stateFor(room, slot))}\n\n`);
        } catch {
          slot.clients.delete(res);
        }
      }
    }
  }

  // ---------- 接口处理 ----------

  async function handleApi(req, res, url) {
    const pathname = url.pathname;

    if (req.method === 'GET' && pathname === '/api/history') {
      const limit = Number(url.searchParams.get('limit') || 50);
      return sendJson(res, 200, { ok: true, list: listMatches(limit) });
    }

    if (req.method === 'GET' && pathname.startsWith('/api/history/')) {
      const id = decodeURIComponent(pathname.slice('/api/history/'.length));
      const match = getMatch(id);
      if (!match) throw new ApiError('找不到这条对局记录', 404);
      return sendJson(res, 200, { ok: true, match });
    }

    if (req.method === 'GET' && pathname === '/api/info') {
      return sendJson(res, 200, {
        ok: true,
        info: {
          heroes: HERO_POOL,
          port: runtime.port,
          lan: lanAddresses(),
          public: tunnel.publicUrl,
          tunnelStatus: tunnel.status,
          tunnelError: tunnel.error,
        },
      });
    }

    if (req.method === 'GET' && pathname === '/api/selfplay') {
      return sendJson(res, 200, {
        ok: true,
        selfplay: selfplayWorker ? selfplayWorker.status() : { enabled: false },
      });
    }

    if (req.method === 'GET' && pathname === '/api/state') {
      const code = String(url.searchParams.get('room') ?? '').trim();
      const token = String(url.searchParams.get('token') ?? '');
      const room = rooms.get(code);
      const slot = room?.players.find((p) => p && p.token === token);
      if (!room || !slot) throw new ApiError('房间不存在或身份已失效', 404);
      return sendJson(res, 200, { ok: true, state: stateFor(room, slot) });
    }

    if (req.method !== 'POST') throw new ApiError('不支持的请求方式', 405);
    const body = await readJson(req);

    switch (pathname) {
      case '/api/tunnel': {
        // 仅允许本机调用：给桌面版配套脚本 / 本机命令行开关穿透用（局域网玩家不能远程开关）
        const remote = String(req.socket?.remoteAddress || '');
        const isLocal = remote === '127.0.0.1' || remote === '::1' || remote === '::ffff:127.0.0.1';
        if (!isLocal) throw new ApiError('内网穿透开关只允许在本机操作', 403);
        const action = String(body.action || 'status').toLowerCase();
        if (action === 'status') {
          return sendJson(res, 200, {
            ok: true,
            status: tunnel.status,
            publicUrl: tunnel.publicUrl,
            error: tunnel.error,
          });
        }
        if (action === 'stop') {
          stopCpolar();
          return sendJson(res, 200, { ok: true, status: tunnel.status, publicUrl: null, error: null });
        }
        if (action !== 'start') throw new ApiError('未知操作，需为 start / stop / status');
        const explicit = String(body.cpolar || process.env.CPOLAR_PATH || '').trim() || null;
        const exe = resolveCpolarPath(explicit);
        if (!fs.existsSync(exe)) {
          throw new ApiError('未找到 cpolar.exe：请先安装（install-cpolar.ps1）或设置 CPOLAR_PATH', 400);
        }
        const port = runtime.port || server.address()?.port;
        if (!port) throw new ApiError('服务端口尚未就绪', 500);
        const result = await startCpolar(exe, port);
        return sendJson(res, 200, {
          ok: !!result.publicUrl,
          status: tunnel.status,
          publicUrl: result.publicUrl,
          error: result.error,
        });
      }
      case '/api/create': {
        const name = cleanName(body.name);
        const mode = body.mode === 'ai' ? 'ai' : body.mode === 'duel' ? 'duel' : 'pvp';
        const isAi = mode === 'ai';
        const duel = mode === 'duel' || (isAi && body.duel === true);
        let difficulty = null;
        if (isAi) {
          // 每次开局均匀随机分配一个内部模型；请求里传入的 difficulty 会被忽略。
          difficulty = chooseUnifiedAiDifficulty();
        }
        const room = createRoom(name, { mode, difficulty, duel });
        if (isAi) {
          room.players[1] = newSlot(1, UNIFIED_AI_NAME, {
            token: null,
            isAI: true,
            difficulty,
          });
          startSelecting(room);
        }
        const slot = room.players[0];
        return sendJson(res, 200, {
          ok: true,
          room: room.code,
          token: slot.token,
          playerId: slot.id,
          mode: room.mode,
          duel: !!room.duel,
        });
      }

      case '/api/join': {
        const name = cleanName(body.name);
        const room = rooms.get(String(body.room ?? '').trim());
        if (!room) throw new ApiError('房间不存在，请检查房间号', 404);
        const idx = room.players.findIndex((p) => !p);
        if (idx === -1) throw new ApiError('房间已满', 409);
        const slot = newSlot(idx, name);
        room.players[idx] = slot;
        if (room.players.every((p) => p)) {
          startSelecting(room);
        } else {
          resetToWaiting(room);
        }
        broadcast(room);
        return sendJson(res, 200, { ok: true, room: room.code, token: slot.token, playerId: slot.id });
      }

      case '/api/select': {
        const { room, slot } = locate(body);
        if (room.phase !== 'selecting') throw new ApiError('当前不在选择阶段');
        if (slot.selected) throw new ApiError('你已经选好了，等待对手');
        const heroIndex = Number(body.heroIndex);
        const skillIndex = Number(body.skillIndex);
        let fighter;
        try {
          fighter = createFighter(heroIndex, skillIndex);
        } catch (e) {
          throw new ApiError(e.message);
        }
        slot.hero = fighter;
        slot.selected = true;
        if (room.mode === 'ai') selectAiFighter(room);
        if (room.players.every((p) => p && p.selected)) startBattle(room);
        broadcast(room);
        return sendJson(res, 200, { ok: true });
      }

      case '/api/action': {
        const { room, slot } = locate(body);
        if (room.phase !== 'playing') throw new ApiError('当前不在战斗阶段');
        if (slot.submittedAction !== null) throw new ApiError('你已提交本回合行动', 409);
        const action = String(body.action ?? '');
        if (!ACTIONS.includes(action)) throw new ApiError('未知的行动');
        if (action === 'skill' && slot.hero.coolDown > 0) {
          throw new ApiError(`技能冷却中（还需 ${slot.hero.coolDown} 回合）`);
        }
        const trainingSample = sampleHumanAction(room, slot, action);
        slot.submittedAction = action;
        commitHumanAction(room, trainingSample);
        if (room.mode === 'ai') {
          resolveAiRound(room);
        } else {
          const [p0, p1] = room.players;
          if (p0.submittedAction !== null && p1.submittedAction !== null) {
            resolveRoomRound(room);
          }
        }
        broadcast(room);
        return sendJson(res, 200, { ok: true });
      }

      case '/api/buy': {
        const { room, slot } = locate(body);
        if (room.phase !== 'playing') throw new ApiError('战斗开始后才能购买装备');
        const index = Number(body.index);
        const trainingSample = sampleHumanBuy(room, slot, index);
        const r = slot.hero.buy(index);
        if (!r.ok) throw new ApiError(r.error);
        commitHumanBuy(room, slot, trainingSample);
        if (!Array.isArray(room.roundLogNotes)) room.roundLogNotes = [];
        room.roundLogNotes.push({
          actor: slot.id,
          line: purchaseLogLine(slot, r.item.name),
        });
        // 决斗模式中购买只推送给购买者，避免用 SSE 推送时机推测对手是否在攒钱
        broadcast(room, room.duel ? slot.id : null);
        return sendJson(res, 200, { ok: true, item: r.item });
      }

      case '/api/rematch': {
        const { room, slot } = locate(body);
        if (room.phase !== 'finished') throw new ApiError('当前对局尚未结束');
        if (room.mode === 'ai') {
          room.difficulty = chooseUnifiedAiDifficulty();
          const ai = room.players.find((p) => p && p.isAI);
          if (ai) {
            ai.difficulty = room.difficulty;
            ai.name = UNIFIED_AI_NAME;
          }
          startSelecting(room);
          broadcast(room);
          return sendJson(res, 200, { ok: true });
        }
        room.rematchVotes.add(slot.id);
        if (room.players.every((p) => p && room.rematchVotes.has(p.id))) {
          startSelecting(room);
        }
        broadcast(room);
        return sendJson(res, 200, { ok: true });
      }

      case '/api/leave': {
        const { room, idx, slot } = locate(body);
        for (const c of [...slot.clients]) {
          try { c.end(); } catch { /* ignore */ }
        }
        slot.clients.clear();
        room.players[idx] = null;
        if (room.mode === 'ai' || room.players.every((p) => !p)) {
          rooms.delete(room.code);
        } else {
          resetToWaiting(room);
          broadcast(room);
        }
        return sendJson(res, 200, { ok: true });
      }

      default:
        throw new ApiError('接口不存在', 404);
    }
  }

  function handleEvents(req, res, url) {
    const code = String(url.searchParams.get('room') ?? '').trim();
    const token = String(url.searchParams.get('token') ?? '');
    const room = rooms.get(code);
    const slot = room?.players.find((p) => p && p.token === token);
    if (!room || !slot) {
      return sendJson(res, 404, { ok: false, error: '房间不存在或身份已失效' });
    }

    req.socket.setTimeout(0);
    req.socket.setNoDelay(true);
    res.writeHead(200, {
      'Content-Type': 'text/event-stream; charset=utf-8',
      'Cache-Control': 'no-cache, no-transform',
      Connection: 'keep-alive',
      'X-Accel-Buffering': 'no',
    });
    res.write('retry: 2000\n\n');
    res.write(`data: ${JSON.stringify(stateFor(room, slot))}\n\n`);

    slot.clients.add(res);
    room.touchedAt = Date.now();

    const ping = setInterval(() => {
      try {
        res.write(': ping\n\n');
      } catch {
        /* 连接断开时由 close 兜底 */
      }
    }, 15000);

    let closed = false;
    const cleanup = () => {
      if (closed) return;
      closed = true;
      clearInterval(ping);
      slot.clients.delete(res);
      // 通知对手「已断线」（若房间仍存在且该座位仍是原玩家）
      if (rooms.get(room.code) === room && room.players[slot.id] === slot) {
        broadcast(room);
      }
    };
    res.on('close', cleanup);
    res.on('error', cleanup);

    // 通知对手「已上线」
    broadcast(room);
  }

  function serveStatic(req, res, url) {
    const filePath = STATIC_FILES[url.pathname];
    if (!filePath) {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      return res.end('404 Not Found');
    }
    fs.readFile(filePath, (err, data) => {
      if (err) {
        res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
        return res.end('404 Not Found');
      }
      const ext = path.extname(filePath);
      res.writeHead(200, {
        'Content-Type': MIME[ext] || 'application/octet-stream',
        'Content-Length': data.length,
        'Cache-Control': 'no-cache',
      });
      if (req.method === 'HEAD') return res.end();
      res.end(data);
    });
  }

  const server = http.createServer(async (req, res) => {
    let url;
    try {
      url = new URL(req.url, 'http://localhost');
    } catch {
      res.writeHead(400);
      return res.end();
    }

    try {
      if (url.pathname === '/api/events') {
        return handleEvents(req, res, url);
      }
      if (url.pathname.startsWith('/api/')) {
        return await handleApi(req, res, url);
      }
      if (req.method !== 'GET' && req.method !== 'HEAD') throw new ApiError('不支持的请求方式', 405);
      return serveStatic(req, res, url);
    } catch (e) {
      if (res.headersSent) {
        try { res.end(); } catch { /* ignore */ }
        return;
      }
      if (e instanceof ApiError) return sendJson(res, e.status, { ok: false, error: e.message });
      console.error('[server error]', e);
      return sendJson(res, 500, { ok: false, error: '服务器内部错误' });
    }
  });

  server.on('clientError', (err, socket) => {
    try { socket.end('HTTP/1.1 400 Bad Request\r\n\r\n'); } catch { /* ignore */ }
  });

  return server;
}

function lanAddresses() {
  const list = [];
  const ifaces = os.networkInterfaces();
  for (const name of Object.keys(ifaces)) {
    for (const info of ifaces[name] || []) {
      // 过滤掉回环与 169.254.x.x 链路本地地址（没有实际访问价值）
      if (info.family === 'IPv4' && !info.internal && !info.address.startsWith('169.254.')) {
        list.push(info.address);
      }
    }
  }
  return [...new Set(list)];
}

function parseArgs(argv) {
  const envInterval = Number(process.env.HEROBATTLE_SELFPLAY_INTERVAL_MS);
  const args = {
    port: null,
    tunnel: true,
    cpolar: null,
    cpolarExplicit: false,
    selfplay: process.env.HEROBATTLE_SELFPLAY !== '0',
    selfplayInterval:
      Number.isFinite(envInterval) && envInterval >= 1000
        ? Math.floor(envInterval)
        : DEFAULT_SELFPLAY_INTERVAL_MS,
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--port' && argv[i + 1]) args.port = Number(argv[++i]);
    else if (a === '--no-tunnel') args.tunnel = false;
    else if (a === '--tunnel') args.tunnel = true;
    else if (a === '--cpolar' && argv[i + 1]) {
      args.cpolar = argv[++i];
      args.cpolarExplicit = true;
    }
    else if (a === '--no-selfplay') args.selfplay = false;
    else if (a === '--selfplay') args.selfplay = true;
    else if (a === '--selfplay-interval' && argv[i + 1]) {
      args.selfplayInterval = Number(argv[++i]);
    }
  }
  if (args.port == null && process.env.PORT) args.port = Number(process.env.PORT);
  if (!args.port) args.port = 8000;
  if (process.env.CPOLAR_PATH) {
    args.cpolar = process.env.CPOLAR_PATH;
    args.cpolarExplicit = true;
  }
  return args;
}

function printBanner(port, extra = []) {
  const ips = lanAddresses();
  console.log('');
  console.log('  ⚔️  英雄对决 · 本机房主已启动');
  console.log('  ──────────────────────────────────────');
  console.log(`  本机打开：      http://localhost:${port}`);
  if (ips.length) {
    for (const ip of ips) console.log(`  同一 Wi-Fi/热点：http://${ip}:${port}`);
  } else {
    console.log('  未检测到局域网地址（连上 Wi-Fi 或手机热点后重启）');
  }
  console.log('  手机/其他电脑连同一个 Wi-Fi 或热点，用浏览器打开上面的地址即可');
  console.log('  首次启动若弹出 Windows 防火墙提示，请勾选「专用网络 + 公用网络」并允许');
  for (const line of extra) console.log(line);
  console.log('  按 Ctrl+C 停止服务');
  console.log('');
}

const isMain = process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href;

if (isMain) {
  const args = parseArgs(process.argv);
  const port = args.port;
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    console.error('端口号无效，请使用 --port 8000 这样的形式');
    process.exit(1);
  }
  if (!Number.isFinite(args.selfplayInterval) || args.selfplayInterval < 1000) {
    console.error('模型互搏间隔无效，请使用不小于 1000 的毫秒值');
    process.exit(1);
  }
  const selfplay = args.selfplay
    ? createSelfPlayWorker({ intervalMs: args.selfplayInterval })
    : null;
  const server = createHeroServer({ selfplay });
  if (selfplay) server.on('close', () => selfplay.stop());
  server.on('error', (e) => {
    if (e.code === 'EADDRINUSE') {
      console.error(`端口 ${port} 已被占用，请换一个端口：node server.mjs --port ${port + 1}`);
    } else {
      console.error('服务启动失败：', e.message);
    }
    process.exit(1);
  });

  server.listen(port, '0.0.0.0', async () => {
    runtime.port = port;
    selfplay?.start();
    const extra = selfplay
      ? [
          `  模型互搏：每 ${args.selfplayInterval / 1000} 秒随机运行一局，持续写入 data/selfplay-decisions.jsonl.gz`,
        ]
      : ['  模型互搏：已关闭'];
    printBanner(port, extra);

    if (!args.tunnel) {
      console.log('  🛜 已关闭自动内网穿透（--no-tunnel）');
      console.log('');
      return;
    }
    const cpolarExe = resolveCpolarPath(args.cpolarExplicit ? args.cpolar : null);
    if (!fs.existsSync(cpolarExe)) {
      console.log(`  🛜 未找到 cpolar：${cpolarExe}`);
      console.log('     内网穿透是可选的，不影响同一 Wi-Fi / 热点的局域网对战');
      console.log('     安装（Windows，免管理员）：powershell -ExecutionPolicy Bypass -File .\\install-cpolar.ps1');
      console.log('     或从 https://www.cpolar.com/download 下载后：node server.mjs --cpolar "C:\\path\\to\\cpolar.exe"');
      console.log('     仅局域网运行：node server.mjs --no-tunnel');
      console.log('');
      return;
    }

    console.log(`  🛜 正在启动 cpolar 内网穿透…（${cpolarExe}）`);
    const { publicUrl, error } = await startCpolar(cpolarExe, port);
    console.log('');
    if (publicUrl) {
      console.log('  🌐 公网地址：  ' + publicUrl);
      console.log('     手机不在同一 Wi-Fi（4G / 别人家的 Wi-Fi）时，用这个地址 + 房间号加入');
      console.log('     cpolar 免费版每次启动地址都会变化，属于正常现象');
    } else {
      console.log(`  ⚠️ 内网穿透未成功：${error}`);
      console.log('     局域网对战不受影响，继续用上面的局域网地址即可');
      console.log('     cpolar 免费节点偶发握手超时，可稍后重新运行 play.cmd 重试；');
      console.log('     若持续失败，请检查是否有其他 cpolar 进程占用同一账号，或本机代理环境变量是否干扰');
    }
    console.log('');
  });

  const shutdown = () => {
    selfplay?.stop();
    stopCpolar();
  };
  process.on('SIGINT', () => {
    shutdown();
    process.exit(0);
  });
  process.on('SIGTERM', () => {
    shutdown();
    process.exit(0);
  });
  process.on('exit', shutdown);
}
