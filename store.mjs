// store.mjs - 对局历史存档（JSON 文件，零依赖）
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT_DIR = path.dirname(fileURLToPath(import.meta.url));

/** 存档目录：默认项目下的 data/，可用环境变量 HEROBATTLE_DATA_DIR 覆盖（测试用） */
export const DATA_DIR = process.env.HEROBATTLE_DATA_DIR || path.join(ROOT_DIR, 'data');
export const HISTORY_FILE = path.join(DATA_DIR, 'history.json');

/** 最多保留的局数，超出后丢弃最旧的 */
const MAX_RECORDS = 500;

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

/** 战绩摘要列表（不含完整战报，避免响应过大） */
export function listMatches(limit = 50) {
  const n = Math.max(1, Math.min(Number(limit) || 50, MAX_RECORDS));
  return loadHistory().slice(0, n).map((m) => ({
    id: m.id,
    ts: m.ts,
    time: m.time,
    room: m.room,
    rounds: m.rounds,
    reason: m.result?.reason || '',
    type: m.result?.type,
    players: (m.players || []).map((p) => ({
      name: p.name,
      hero: p.hero?.name || '—',
      skill: p.hero?.skill?.name || '—',
      result: p.result,
      finalHp: p.finalHp,
      attack: p.hero?.attack_power ?? 0,
      gold: p.gold ?? 0,
    })),
  }));
}

/** 完整记录（含逐回合战报），用于复盘 */
export function getMatch(id) {
  return loadHistory().find((m) => m.id === id) || null;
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
