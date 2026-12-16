// server.mjs - 英雄对战 · 本机房主服务（Node.js 内置模块，零依赖）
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
  ACTIONS,
  createFighter,
  resolveRoundDetailed,
  judgeRound,
} from './game.mjs';
import { appendMatch, listMatches, getMatch, newMatchId } from './store.mjs';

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
  '/title.png': path.join(PUBLIC_DIR, 'title.png'),
  '/bluff.png': path.join(PUBLIC_DIR, 'bluff.png'),
  '/valley.png': path.join(PUBLIC_DIR, 'valley.png'),
  '/icons.png': path.join(PUBLIC_DIR, 'icons.png'),
  '/crest.png': path.join(PUBLIC_DIR, 'crest.png'),
  '/style.css': path.join(PUBLIC_DIR, 'style.css'),
  '/favicon.ico': path.join(ROOT_DIR, 'favicon.ico'),
};

// ─────────────── 内网穿透（cpolar）────────────────
const DEFAULT_CPOLAR = 'D:\\tools\\cpolar\\cpolar.exe';

/** 隧道状态：整个进程共享，供网页端读取 */
const tunnel = {
  status: 'off', // off | starting | ready | error
  publicUrl: null,
  error: null,
  exe: null,
  child: null,
};

/** 运行时信息（端口等），供网页端展示 */
const runtime = { port: null };

/** 从 cpolar 的输出行里提取公网地址 */
function parsePublicUrl(line) {
  let m = line.match(/Tunnel established at (https?:\/\/[^\s"]+)/);
  if (m) return m[1];
  m = line.match(/"PublicUrl":"(https?:\/\/[^"]+)"/);
  if (m) return m[1];
  return null;
}
/**
 * 启动 cpolar http 隧道，返回 { publicUrl, error }。
 * cpolar 的原始输出会包含 authtoken 等敏感信息，因此只在内存里解析，绝不打印。
 */
function startCpolar(exe, port, timeoutMs = 40000) {
  return new Promise((resolve) => {
    let child;
    try {
      child = spawn(exe, ['http', '-log=stdout', String(port)], {
        windowsHide: true,
        stdio: ['ignore', 'pipe', 'pipe'],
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
      tunnel.status = 'error';
      tunnel.error = '等待 cpolar 公网地址超时（可能是网络或账号问题）';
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
      tunnel.status = 'error';
      tunnel.error = `cpolar 启动失败：${e.message}`;
      resolve({ publicUrl: null, error: tunnel.error });
    });
    child.on('exit', (code) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      tunnel.status = 'error';
      tunnel.error = `cpolar 已退出（代码 ${code}）`;
      resolve({ publicUrl: httpsUrl || httpUrl, error: tunnel.error });
    });
  });
}

/** 关闭隧道子进程 */
function stopCpolar() {
  const child = tunnel.child;
  if (!child || child.killed) return;
  try {
    if (process.platform === 'win32') {
      spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' });
    } else {
      child.kill('SIGTERM');
    }
  } catch { /* ignore */ }
  tunnel.child = null;
  tunnel.status = 'off';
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
export function createHeroServer() {
  /** @type {Map<string, any>} */
  const rooms = new Map();

  // ---------- 房间基础操作 ----------

  function newSlot(idx, name) {
    return {
      id: idx,
      token: crypto.randomUUID(),
      name,
      hero: null,
      selected: false,
      submittedAction: null,
      clients: new Set(), // SSE 响应对象
    };
  }

  function newRoom(code) {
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

  function createRoom(name) {
    sweepRooms();
    let code;
    do {
      code = String(Math.floor(1000 + Math.random() * 9000));
    } while (rooms.has(code));
    const room = newRoom(code);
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
  }

  function startSelecting(room) {
    room.phase = 'selecting';
    room.round = 1;
    room.log = [];
    room.result = null;
    room.rematchVotes.clear();
    for (const p of room.players) if (p) resetSlot(p);
  }

  function resetToWaiting(room) {
    room.phase = 'waiting';
    room.round = 1;
    room.log = [];
    room.result = null;
    room.rematchVotes.clear();
    for (const p of room.players) if (p) resetSlot(p);
  }

  function startBattle(room) {
    const [p0, p1] = room.players;
    room.phase = 'playing';
    room.round = 1;
    room.result = null;
    room.rematchVotes.clear();
    room.log = [
      {
        round: 0,
        lines: [
          `⚔️ 战斗开始：${p0.name}（${p0.hero.name} · ${p0.hero.skill.name}） 对阵 ${p1.name}（${p1.hero.name} · ${p1.hero.skill.name}）`,
        ],
      },
    ];
  }

  function resolveRoomRound(room) {
    const [p0, p1] = room.players;
    const roundNo = room.round;
    const actions = [p0.submittedAction, p1.submittedAction];
    p0.hero.currentAction = actions[0];
    p1.hero.currentAction = actions[1];

    const { lines, events } = resolveRoundDetailed(p0.hero, p1.hero);
    room.log.push({ round: roundNo, lines, actions, events });
    p0.submittedAction = null;
    p1.submittedAction = null;

    const verdict = judgeRound(p0.hero, p1.hero, roundNo);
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
      try {
        const record = buildRecord(room);
        appendMatch(record);
        room.result.recordId = record.id;
      } catch (e) {
        console.error('存档失败：', e.message);
      }
    } else {
      room.round = roundNo + 1;
    }
  }

  /** 把一局对局整理成可存档、可复盘的记录 */
  function buildRecord(room) {
    const now = new Date();
    const pad = (n) => String(n).padStart(2, '0');
    const time =
      `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ` +
      `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`;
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
      id: newMatchId(),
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
      log: room.log,
    };
  }

  // ---------- 推送 ----------

  function stateFor(room, slot) {
    const oppIdx = otherIndex(slot.id);
    const opp = room.players[oppIdx];
    const showOppHero = room.phase === 'playing' || room.phase === 'finished';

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
            connected: opp.clients.size > 0,
            selected: opp.selected,
            submitted: opp.submittedAction !== null,
            rematch: room.rematchVotes.has(opp.id),
            hero: showOppHero && opp.hero ? opp.hero.toView() : null,
          }
        : null,
      log: room.log,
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

  function broadcast(room) {
    room.touchedAt = Date.now();
    for (const slot of room.players) {
      if (!slot) continue;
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
      case '/api/create': {
        const name = cleanName(body.name);
        const room = createRoom(name);
        const slot = room.players[0];
        return sendJson(res, 200, { ok: true, room: room.code, token: slot.token, playerId: slot.id });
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
        slot.submittedAction = action;
        const [p0, p1] = room.players;
        if (p0.submittedAction !== null && p1.submittedAction !== null) {
          resolveRoomRound(room);
        }
        broadcast(room);
        return sendJson(res, 200, { ok: true });
      }

      case '/api/buy': {
        const { room, slot } = locate(body);
        if (room.phase !== 'playing') throw new ApiError('战斗开始后才能购买装备');
        const r = slot.hero.buy(Number(body.index));
        if (!r.ok) throw new ApiError(r.error);
        broadcast(room);
        return sendJson(res, 200, { ok: true, item: r.item });
      }

      case '/api/rematch': {
        const { room, slot } = locate(body);
        if (room.phase !== 'finished') throw new ApiError('当前对局尚未结束');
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
        if (room.players.every((p) => !p)) {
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
  const args = { port: null, tunnel: true, cpolar: DEFAULT_CPOLAR };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--port' && argv[i + 1]) args.port = Number(argv[++i]);
    else if (a === '--no-tunnel') args.tunnel = false;
    else if (a === '--tunnel') args.tunnel = true;
    else if (a === '--cpolar' && argv[i + 1]) args.cpolar = argv[++i];
  }
  if (args.port == null && process.env.PORT) args.port = Number(process.env.PORT);
  if (!args.port) args.port = 8000;
  if (process.env.CPOLAR_PATH) args.cpolar = process.env.CPOLAR_PATH;
  return args;
}

function printBanner(port, extra = []) {
  const ips = lanAddresses();
  console.log('');
  console.log('  ⚔️  英雄对战 · 本机房主已启动');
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
  const server = createHeroServer();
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
    printBanner(port);

    if (!args.tunnel) {
      console.log('  🛜 已关闭自动内网穿透（--no-tunnel）');
      console.log('');
      return;
    }
    if (!fs.existsSync(args.cpolar)) {
      console.log(`  🛜 未找到 cpolar：${args.cpolar}`);
      console.log('     指定路径：node server.mjs --cpolar "D:\\tools\\cpolar\\cpolar.exe"');
      console.log('     或关闭穿透：node server.mjs --no-tunnel');
      console.log('');
      return;
    }

    console.log('  🛜 正在启动 cpolar 内网穿透…');
    const { publicUrl, error } = await startCpolar(args.cpolar, port);
    console.log('');
    if (publicUrl) {
      console.log('  🌐 公网地址：  ' + publicUrl);
      console.log('     手机不在同一 Wi-Fi（4G / 别人家的 Wi-Fi）时，用这个地址 + 房间号加入');
      console.log('     cpolar 免费版每次启动地址都会变化，属于正常现象');
    } else {
      console.log(`  ⚠️ 内网穿透未成功：${error}`);
      console.log('     局域网对战不受影响，继续用上面的局域网地址即可');
    }
    console.log('');
  });

  const shutdown = () => {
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
