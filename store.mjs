// store.mjs - 对局历史存档（JSON 文件，零依赖）
import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import { fileURLToPath } from 'node:url';

const ROOT_DIR = path.dirname(fileURLToPath(import.meta.url));

/** 存档目录：默认项目下的 data/，可用环境变量 HEROBATTLE_DATA_DIR 覆盖（测试用） */
export const DATA_DIR = process.env.HEROBATTLE_DATA_DIR || path.join(ROOT_DIR, 'data');
export const HISTORY_FILE = path.join(DATA_DIR, 'history.json');
export const HUMAN_TRAINING_FILE = path.join(DATA_DIR, 'human-decisions.jsonl');
export const SELFPLAY_TRAINING_FILE = path.join(DATA_DIR, 'selfplay-decisions.jsonl.gz');

/** 最多保留的局数，超出后丢弃最旧的 */
const MAX_RECORDS = 500;

let humanTrainingCache = { stamp: '', byId: new Map() };

function compactAiModel(policy) {
  if (!policy || !policy.id) return null;
  return {
    id: policy.id,
    label: policy.label || policy.id,
    update: Number.isFinite(policy.update) ? policy.update : null,
    temperature: Number.isFinite(policy.temperature) ? policy.temperature : null,
  };
}

/**
 * 真人素材保留了每场的真实 policy 与人类购买动作。
 * 按对局 id 建立只读索引，用于在不改写旧存档的情况下补齐模型型号和购买战报。
 */
function loadHumanTrainingIndex() {
  try {
    const stat = fs.statSync(HUMAN_TRAINING_FILE);
    const stamp = `${stat.mtimeMs}:${stat.size}`;
    if (humanTrainingCache.stamp === stamp) return humanTrainingCache.byId;
    const byId = new Map();
    for (const line of fs.readFileSync(HUMAN_TRAINING_FILE, 'utf8').split(/\r?\n/)) {
      if (!line.trim()) continue;
      try {
        const record = JSON.parse(line);
        const model = compactAiModel(record?.policy);
        const purchases = (Array.isArray(record?.decisions) ? record.decisions : [])
          .filter((decision) =>
            decision?.kind === 'human-buy'
            && Number.isInteger(decision.round)
            && decision.round > 0
            && Number.isInteger(decision.seat)
            && decision.chosen?.item)
          .map((decision) => ({
            round: decision.round,
            seat: decision.seat,
            item: decision.chosen.item,
          }));
        if (!model && !purchases.length) continue;
        const entry = { model, purchases };
        for (const key of new Set([record.id, record.matchId])) {
          if (key) byId.set(key, entry);
        }
      } catch {
        // 单行损坏不影响其余历史记录回填
      }
    }
    humanTrainingCache = { stamp, byId };
    return byId;
  } catch {
    return new Map();
  }
}

function aiModelForMatch(record) {
  if (record?.mode !== 'ai') return null;
  return compactAiModel(record.aiModel) || loadHumanTrainingIndex().get(record.id)?.model || null;
}

/** 对局进行中隐藏型号用的占位名；历史/复盘展示时替换为真实模型型号。 */
const UNIFIED_AI_NAME = 'AI·未知对手';

function aiActorNames(record, model) {
  return {
    from: record?.players?.[1]?.name || UNIFIED_AI_NAME,
    to: model?.id || 'AI',
  };
}

function replaceAiActor(text, from, to) {
  if (typeof text !== 'string' || !text || !from || from === to) return text;
  return text.split(from).join(to);
}

function legacyWinnerIndex(record, players) {
  const winnerId = record?.result?.winnerId;
  if (winnerId !== undefined && winnerId !== null) {
    const idx = players.findIndex((p) => p?.id === winnerId);
    if (idx >= 0) return idx;
  }
  return -1;
}

/**
 * 旧版胜负原因只写英雄名（如「30 回合结束，狂战士 以血量比例优势获胜」
 * 或「狂战士 击败了 狂战士」），双方同名英雄时无法区分。展示时按座位称呼
 * （玩家名 / AI 模型型号 + 英雄名）重写；新格式已带称呼（含括号）不会命中。
 */
function upgradeLegacyReason(record, players, reason) {
  if (typeof reason !== 'string' || !Array.isArray(players) || players.length < 2) return reason;
  const heroNames = players.map((p) => p?.hero?.name);
  if (heroNames.some((name) => !name)) return reason;
  const labelOf = (index) => `${players[index].name}（${heroNames[index]}）`;
  let match = reason.match(/^(\d+) 回合结束，(.+) 以血量比例优势获胜$/);
  if (match) {
    const heroName = match[2];
    const sameHero = heroNames[0] === heroName && heroNames[1] === heroName;
    let index = heroNames[0] === heroName ? 0 : (heroNames[1] === heroName ? 1 : -1);
    if (index >= 0 && sameHero) index = legacyWinnerIndex(record, players);
    if (index >= 0) {
      return `${match[1]} 回合结束，${labelOf(index)} 以血量比例优势获胜`;
    }
  }
  match = reason.match(/^(.+) 击败了 (.+)$/);
  if (match) {
    const left = match[1];
    const right = match[2];
    const sameHero = heroNames[0] === heroNames[1];
    let winIndex = -1;
    if (left === heroNames[1] && right === heroNames[0]) winIndex = 1;
    else if (left === heroNames[0] && right === heroNames[1]) winIndex = 0;
    if (winIndex >= 0) {
      if (sameHero) winIndex = legacyWinnerIndex(record, players);
      if (winIndex >= 0) {
        return `${labelOf(winIndex)} 击败了 ${labelOf(1 - winIndex)}`;
      }
    }
  }
  return reason;
}

/** 历史/复盘呈现：AI 对手（1 号座位）显示模型型号；旧版同名英雄胜负原因补全称呼。 */
function presentRecord(record, model) {
  if (!record) return record;
  const isAi = record.mode === 'ai';
  let players = record.players;
  let result = record.result;
  if (isAi) {
    const { from, to } = aiActorNames(record, model);
    if (Array.isArray(record.players)) {
      players = record.players.map((p, index) => (index === 1 ? { ...p, name: to } : p));
    }
    if (result) {
      result = {
        ...result,
        winnerName: replaceAiActor(result.winnerName, from, to),
        reason: replaceAiActor(result.reason, from, to),
      };
    }
  }
  if (result && typeof result.reason === 'string') {
    const reason = upgradeLegacyReason(record, players, result.reason);
    if (reason !== result.reason) result = { ...result, reason };
  }
  return { ...record, players, result };
}

function purchaseLineFor(record, purchase) {
  const player = record.players?.[purchase.seat];
  const actor = player?.hero?.name
    ? `${player.name}（${player.hero.name}）`
    : player?.name || '玩家';
  return `🛒 ${actor} 购买了「${purchase.item}」`;
}

function normalizePurchaseLine(record, line) {
  if (!line.startsWith('🛒 ')) return line;
  for (const player of record.players || []) {
    const prefix = `🛒 ${player.name} 购买了`;
    if (line.startsWith(prefix)) {
      const actor = player.hero?.name ? `${player.name}（${player.hero.name}）` : player.name;
      return `🛒 ${actor} 购买了${line.slice(prefix.length)}`;
    }
  }
  return line;
}

function legacyGrazeGrowth(event) {
  if (event.grazeGrowth) return event.grazeGrowth;
  if (!Number.isFinite(event.penetrationPct)) return null;
  const beforePct = Math.max(15, Math.min(25, event.penetrationPct));
  const beforeStacks = beforePct - 15;
  const afterStacks = Math.min(10, beforeStacks + 1);
  return {
    increased: afterStacks > beforeStacks,
    beforeStacks,
    afterStacks,
    maxStacks: 10,
    beforePct,
    afterPct: 15 + afterStacks,
  };
}

function grazeGrowthText(growth) {
  if (!growth) return '';
  if (growth.increased) {
    return `；「穿隙」叠至 ${growth.afterStacks}/${growth.maxStacks} 层，后续穿透率 ${growth.beforePct}% → ${growth.afterPct}%`;
  }
  return `；「穿隙」已达 ${growth.maxStacks} 层上限（穿透率维持 ${growth.afterPct}%）`;
}

/**
 * 旧战报只有英雄名。用同回合已保存的结构化事件按座位重排文案，
 * 让同名英雄也能明确区分；新战报带 logVersion，不再重复处理。
 */
function legacyRoundLines(record, block) {
  const events = Array.isArray(block.events) ? block.events : [];
  if (!events.length) return block.lines;
  const label = (seat) => {
    const player = record.players?.[seat];
    if (!player) return `座位 ${seat + 1}`;
    return player.hero?.name ? `${player.name}（${player.hero.name}）` : player.name;
  };
  const critNote = (event) => {
    if (!event.crit) return '';
    return record.players?.[event.target]?.hero?.trait?.id === 'guard'
      ? '（⚡ 暴击，守护削弱）'
      : '（⚡ 暴击）';
  };
  const lines = [];
  for (const event of events) {
    const me = label(event.actor);
    const opp = event.target !== undefined ? label(event.target) : '';
    if (event.type === 'attack') {
      if (event.outcome === 'counter') {
        lines.push(`⚔️ ${me} 格挡反击，对 ${opp} 造成 ${event.damage} 点伤害${critNote(event)}`);
      } else if (event.outcome === 'hit') {
        lines.push(`🗡️ ${me} 攻击 ${opp}，造成 ${event.damage} 点伤害${critNote(event)}`);
      } else {
        lines.push(`🗡️ ${me} 攻击 ${opp}，攻击威力 ${event.damage} 点${critNote(event)}`);
        if (event.outcome === 'tie') {
          lines.push(`⚖️ ${me} 的攻击威力 ${event.damage} 点${critNote(event)}，与 ${opp} 的格挡势均力敌：实际受到 0 点伤害，也没有格挡反击`);
        } else if (event.outcome === 'fullBlock') {
          lines.push(`🛡️ ${opp} 完全格挡，实际受到 0 点伤害`);
        } else if (event.outcome === 'pierce') {
          lines.push(`🛡️ ${opp} 格挡了 ${event.block} 点伤害，实际受到 ${event.effective} 点伤害`);
        } else if (event.outcome === 'graze') {
          const growth = legacyGrazeGrowth(event);
          if (event.tie) {
            lines.push(`⚖️ ${me} 的攻击威力 ${event.damage} 点${critNote(event)}，与 ${opp} 的格挡势均力敌：不触发格挡反击；但「穿隙」以 ${event.penetrationPct}% 穿透 ${event.penetrated} 点伤害，对 ${opp} 造成 ${event.effective} 点伤害${grazeGrowthText(growth)}`);
          } else if (event.damage < event.block) {
            lines.push(`🌀 ${opp} 完全格挡，但 ${me} 的「穿隙」以 ${event.penetrationPct}% 穿透 ${event.penetrated} 点伤害，最终造成 ${event.effective} 点伤害（格挡者仍可反击）${grazeGrowthText(growth)}`);
          } else {
            lines.push(`🛡️ ${opp} 格挡了 ${event.block} 点；${me} 的「穿隙」以 ${event.penetrationPct}% 穿透 ${event.penetrated} 点，加上溢出 ${event.overflow} 点，最终对 ${opp} 造成 ${event.effective} 点伤害${grazeGrowthText(growth)}`);
          }
        }
        if (
          ['fullBlock', 'graze'].includes(event.outcome)
          && event.damage < event.block
          && event.block < 300
          && record.players?.[event.target]?.hero?.trait?.id === 'ironwall'
        ) {
          lines.push(`🧱 ${opp} 的「铁壁」更坚固：格挡值提升至 ${Math.min(300, event.block + 5)}`);
        }
      }
    } else if (event.type === 'skill') {
      lines.push(event.heal > 0
        ? `💖 ${me} 使用【${event.skill}】，回复 ${event.heal} 点生命${event.superEffective ? '（✨ 效果超群）' : ''}`
        : `🎇 ${me} 使用【${event.skill}】，对 ${opp} 造成 ${event.damage} 点伤害${event.crit ? '（⚡ 技能暴击）' : ''}`);
    } else if (event.type === 'pray') {
      if (!event.success) {
        lines.push(`🍀 ${me} 的祈福被打断！`);
      } else if (event.bonus === 'attack') {
        lines.push(`🍀 ${me} 祈福成功：金币 +100，攻击 +10`);
      } else {
        lines.push(`🍀 ${me} 祈福成功：金币 +100，生命 +150`);
      }
    } else if (event.type === 'heal') {
      lines.push(event.success ? `💖 ${me} 恢复 ${event.value} 点生命` : `💔 ${me} 的恢复被打断！`);
    } else if (event.type === 'block') {
      lines.push(`🛡️ ${me} 摆出了防御姿态`);
    }
  }
  return lines;
}

/**
 * 旧版只记录了 AI 购买，人类购买虽已写入训练素材，却没有进入历史战报。
 * 读取复盘时按回合补齐，不修改磁盘存档，也不给已有购买文案重复追加。
 */
function enrichReplayLog(record, entry) {
  if (!Array.isArray(record?.log)) return record.log;
  const purchasesByRound = new Map();
  for (const purchase of entry?.purchases || []) {
    const line = purchaseLineFor(record, purchase);
    if (!purchasesByRound.has(purchase.round)) purchasesByRound.set(purchase.round, new Map());
    const counts = purchasesByRound.get(purchase.round);
    counts.set(line, (counts.get(line) || 0) + 1);
  }
  return record.log.map((block) => {
    const originalLines = Array.isArray(block.lines) ? block.lines : [];
    const shouldReflow = (block.logVersion || 0) < 2 && block.round > 0 && Array.isArray(block.events) && block.events.length > 0;
    const preservedPurchases = shouldReflow
      ? originalLines.filter((line) => line.startsWith('🛒 ')).map((line) => normalizePurchaseLine(record, line))
      : [];
    const lines = shouldReflow
      ? [...preservedPurchases, ...legacyRoundLines(record, block)]
      : originalLines;
    const expected = purchasesByRound.get(block.round);
    const present = new Map();
    for (const line of lines) present.set(line, (present.get(line) || 0) + 1);
    const missing = [];
    for (const [line, count] of expected || []) {
      const already = present.get(line) || 0;
      for (let i = already; i < count; i += 1) missing.push(line);
    }
    const nextLines = missing.length ? [...missing, ...lines] : lines;
    return nextLines !== originalLines ? { ...block, lines: nextLines } : block;
  });
}

export function loadHistory() {
  try {
    const raw = fs.readFileSync(HISTORY_FILE, 'utf8');
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

export function saveHistory(list) {
  fs.mkdirSync(DATA_DIR, { recursive: true });
  const tmp = `${HISTORY_FILE}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(list, null, 2), 'utf8');
  fs.renameSync(tmp, HISTORY_FILE); // 原子替换，避免写一半断电损坏存档
}

/** 新增一条对局记录（最新的排在最前） */
export function appendMatch(record) {
  const list = loadHistory();
  list.unshift(record);
  saveHistory(list.slice(0, MAX_RECORDS));
  return record;
}

/** 追加一条统一人机对局的真人训练素材记录（JSONL，一局一行） */
export function appendHumanTraining(record) {
  fs.mkdirSync(DATA_DIR, { recursive: true });
  fs.appendFileSync(HUMAN_TRAINING_FILE, `${JSON.stringify(record)}\n`, 'utf8');
  return record;
}

/**
 * 追加一局模型互搏训练素材。每局压成一个独立 gzip 成员并按行写入，
 * 多个成员拼接后仍是合法 gzip 文件；既节省长期占用，也便于单局原子追加。
 */
export function appendSelfplayTraining(record) {
  fs.mkdirSync(DATA_DIR, { recursive: true });
  const line = Buffer.from(`${JSON.stringify(record)}\n`, 'utf8');
  fs.appendFileSync(SELFPLAY_TRAINING_FILE, zlib.gzipSync(line));
  return record;
}

/** 战绩摘要列表（不含完整战报，避免响应过大） */
export function listMatches(limit = 50) {
  const n = Math.max(1, Math.min(Number(limit) || 50, MAX_RECORDS));
  return loadHistory().slice(0, n).map((m) => {
    const model = aiModelForMatch(m);
    const shown = presentRecord(m, model);
    return {
      id: m.id,
      ts: m.ts,
      time: m.time,
      room: m.room,
      rounds: m.rounds,
      reason: shown.result?.reason || '',
      type: m.result?.type,
      mode: m.mode || 'pvp',
      duel: m.duel === true || m.mode === 'duel',
      aiModel: model,
      players: (shown.players || []).map((p) => ({
        name: p.name,
        hero: p.hero?.name || '—',
        skill: p.hero?.skill?.name || '—',
        result: p.result,
        finalHp: p.finalHp,
        attack: p.hero?.attack_power ?? 0,
        gold: p.gold ?? 0,
      })),
    };
  });
}

/** 完整记录（含逐回合战报），用于复盘 */
export function getMatch(id) {
  const record = loadHistory().find((m) => m.id === id);
  if (!record) return null;
  const model = aiModelForMatch(record);
  const entry = loadHumanTrainingIndex().get(record.id);
  const shown = presentRecord(record, model);
  const names = record.mode === 'ai' ? aiActorNames(record, model) : null;
  const log = enrichReplayLog(record, entry).map((block) => {
    if (!names || !Array.isArray(block.lines)) return block;
    const lines = block.lines.map((line) => replaceAiActor(line, names.from, names.to));
    return lines.some((line, index) => line !== block.lines[index]) ? { ...block, lines } : block;
  });
  return {
    ...shown,
    aiModel: model,
    log,
  };
}

/** 生成一个可读且不易重复的记录 id */
export function newMatchId() {
  const d = new Date();
  const pad = (n, w = 2) => String(n).padStart(w, '0');
  const stamp =
    `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}` +
    `-${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
  const rand = Math.random().toString(36).slice(2, 6);
  return `${stamp}-${rand}`;
}
