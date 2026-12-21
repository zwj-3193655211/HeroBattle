// app.js - 英雄对决网页客户端（无依赖，原生 JS）
// 与服务端通信：POST 提交操作，GET /api/state 恢复现场，SSE 接收实时状态。

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => [...document.querySelectorAll(sel)];

const LS_SESSION = 'herobattle.session.v1';
const LS_NAME = 'herobattle.name.v1';
const LS_GUIDE_SEEN = 'herobattle.guide.seen.v1';

const ACTION_TEXT = { attack: '攻击', skill: '技能', pray: '祈福', heal: '恢复', block: '格挡' };

const S = {
  room: null,
  token: null,
  state: null,
  es: null,
  phase: null,
  selHero: null,
  selSkill: null,
  shopOpen: false,
  acting: false,
  lanUrl: '',
  publicUrl: '',
  replayText: '',
  lastLogKey: '',
  lastLogCount: 0,
  logLen: 0,
  animQueue: [],
  animRunning: false,
  animating: false,
  guideAutoOpened: false,
};

let currentScreen = 'lobby';

// ───────────────────────── 工具 ─────────────────────────

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

/** 决斗模式：PvP 决斗为 mode='duel'；人机决斗为 mode='ai' + duel=true。战绩记录同样带 duel 标记 */
function isDuelMode(x) {
  return !!x && (x.mode === 'duel' || x.duel === true);
}

function toast(msg, ms = 2400) {
  const el = $('#toast');
  el.textContent = msg;
  el.classList.remove('hidden');
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => el.classList.add('hidden'), ms);
}

async function api(path, body) {
  let res;
  try {
    res = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    });
  } catch {
    throw new Error('网络不通，请确认房主服务还在运行');
  }
  let data = null;
  try { data = await res.json(); } catch { /* ignore */ }
  if (!res.ok || !data || data.ok === false) {
    const err = new Error((data && data.error) || `请求失败 (${res.status})`);
    err.status = res.status;
    throw err;
  }
  return data;
}

async function fetchState(room, token) {
  let res;
  try {
    res = await fetch(`/api/state?room=${encodeURIComponent(room)}&token=${encodeURIComponent(token)}`);
  } catch {
    const err = new Error('网络不通');
    err.status = 0;
    throw err;
  }
  let data = null;
  try { data = await res.json(); } catch { /* ignore */ }
  if (!res.ok || !data || data.ok === false) {
    const err = new Error((data && data.error) || '无法恢复对局');
    err.status = res.status;
    throw err;
  }
  return data.state;
}

function saveSession() {
  try { localStorage.setItem(LS_SESSION, JSON.stringify({ room: S.room, token: S.token })); } catch { /* ignore */ }
}
function loadSession() {
  try { return JSON.parse(localStorage.getItem(LS_SESSION) || 'null'); } catch { return null; }
}
function clearSession() {
  try { localStorage.removeItem(LS_SESSION); } catch { /* ignore */ }
}

function showScreen(name) {
  if (currentScreen === name) return;
  if (name !== 'battle') hideResult();
  currentScreen = name;
  for (const el of $$('.screen')) el.classList.toggle('hidden', el.id !== 'screen-' + name);
  window.scrollTo(0, 0);
}

// ───────────────────────── 会话与实时连接 ─────────────────────────

function enterRoom(room, token) {
  if (S.es) { S.es.close(); S.es = null; }
  S.room = room;
  S.token = token;
  S.state = null;
  S.phase = null;
  S.lastLogKey = '';
  S.lastLogCount = 0;
  S.logLen = 0;
  resetStage();
  saveSession();
  $('#room-code').textContent = room;
  showScreen('room');
  connectSSE();
}

function connectSSE() {
  if (S.es) S.es.close();
  const es = new EventSource(`/api/events?room=${encodeURIComponent(S.room)}&token=${encodeURIComponent(S.token)}`);
  S.es = es;
  es.onmessage = (ev) => {
    if (S.es !== es) return;
    try {
      const st = JSON.parse(ev.data);
      applyState(st);
    } catch { /* ignore malformed */ }
  };
  es.onerror = async () => {
    if (S.es !== es) return;
    // 断线可能是手机锁屏/短暂抖动（浏览器会自动重连）；只有房间没了才退回大厅
    try {
      await fetchState(S.room, S.token);
    } catch (e) {
      if (S.es === es && (e.status === 404 || e.status === 403)) {
        leaveLocal(e.message || '房间已关闭');
      }
    }
  };
}

function teardown() {
  if (S.es) { S.es.close(); S.es = null; }
  S.room = null;
  S.token = null;
  S.state = null;
  S.phase = null;
  S.selHero = null;
  S.selSkill = null;
  S.acting = false;
  S.lastLogKey = '';
  S.lastLogCount = 0;
  S.logLen = 0;
  resetStage();
  setShopOpen(false);
  hideResult();
  clearSession();
}

// ───────────────────────── 像素舞台演出队列 ─────────────────────────

function stageInfo(st) {
  const you = st.you || {};
  const opp = st.opponent || {};
  const yh = you.hero;
  const oh = opp.hero;
  const identity = opp.heroIdentity || null;
  return {
    self: {
      name: you.name || '',
      hero: yh ? yh.name : '',
      skill: yh && yh.skill ? yh.skill.name : '',
      hp: yh ? yh.health : 0,
    },
    enemy: {
      name: opp.name || '',
      // 决斗进行中公开对手所选英雄与技能，但不下发当前生命，舞台也不播放会暴露状态的逐击演出
      hero: oh ? oh.name : (identity ? identity.name : ''),
      skill: oh && oh.skill ? oh.skill.name : (identity ? identity.skill : ''),
      hp: oh ? oh.health : undefined,
      hidden: false,
    },
  };
}

function resetStage() {
  S.animQueue = [];
  S.animRunning = false;
  S.animating = false;
  if (window.HBStage) HBStage.reset();
}

/** 新状态里若多了一个回合块，就排进演出队列；断线跳跃多块时直接跳到结果 */
function queueRoundAnimation(st, prev, prevLogLen, info) {
  const log = st.log || [];
  if (isDuelMode(st) && st.phase === 'playing') {
    // 决斗模式只隐藏对手当前状态：英雄外观与技能公开，但不播放会推断对手生命/属性的逐击演出
    S.logLen = log.length;
    if (!S.animating) HBStage.sync(info);
    return;
  }
  const newCount = log.length - prevLogLen;
  S.logLen = log.length;
  if (newCount <= 0) {
    if (!S.animating) HBStage.sync(info);
    return;
  }
  const fresh = log
    .slice(prevLogLen)
    .filter((b) => b && b.round > 0 && Array.isArray(b.events) && b.events.length);
  if (!fresh.length) {
    if (!S.animating && !S.animQueue.length) HBStage.sync(info);
    return;
  }
  // 终局那一帧会同时多出「回合块 + 结算块」共 2 条；再多说明是断线补状态，不逐回合补播
  if (newCount > 2 || fresh.length > 1) {
    HBStage.sync(info);
    return;
  }
  const prevSelf = prev && prev.you && prev.you.hero ? prev.you.hero.health : null;
  const prevEnemy = prev && prev.opponent && prev.opponent.hero ? prev.opponent.hero.health : null;
  S.animQueue.push({
    block: fresh[0],
    seat: st.you.seat || 0,
    self: info.self,
    enemy: info.enemy,
    startHp: {
      self: prevSelf === null ? info.self.hp : prevSelf,
      enemy: prevEnemy === null ? info.enemy.hp : prevEnemy,
    },
    finalHp: { self: info.self.hp, enemy: info.enemy.hp },
    finish: st.phase === 'finished' ? st.result : null,
  });
  runAnimQueue();
}

async function runAnimQueue() {
  if (S.animRunning) return;
  S.animRunning = true;
  S.animating = true;
  while (S.animQueue.length) {
    const job = S.animQueue.shift();
    try {
      await HBStage.playRound(job);
    } catch { /* 演出失败不影响对局 */ }
  }
  S.animRunning = false;
  S.animating = false;
  if (window.HBStage) HBStage.clearFast();
  const st = S.state;
  if (!st) return;
  if (st.phase === 'playing' || st.phase === 'finished') {
    renderBattle();
    if (st.phase === 'finished') renderResult();
  }
}

function leaveLocal(message) {
  teardown();
  showScreen('lobby');
  if (message) toast(message);
}

async function leaveRoom() {
  const room = S.room;
  const token = S.token;
  teardown();
  showScreen('lobby');
  if (room && token) {
    try { await api('/api/leave', { room, token }); } catch { /* ignore */ }
  }
}

// ───────────────────────── 状态分发 ─────────────────────────

function applyState(st) {
  const prevPhase = S.phase;
  const prev = S.state;
  const prevLogLen = S.logLen;
  S.state = st;
  S.phase = st.phase;

  if ((st.phase === 'selecting' || st.phase === 'waiting') && prevPhase !== st.phase) {
    S.selHero = null;
    S.selSkill = null;
    S.lastLogKey = '';
    S.lastLogCount = 0;
    S.logLen = 0;
    resetStage();
    hideResult();
  }

  if (st.phase !== 'playing' && S.shopOpen) setShopOpen(false);

  switch (st.phase) {
    case 'waiting':
      showScreen('room');
      renderRoom();
      break;
    case 'selecting':
      showScreen('select');
      renderSelect();
      break;
    case 'playing':
    case 'finished': {
      showScreen('battle');
      if (st.phase === 'playing') hideResult();
      const info = stageInfo(st);
      if (prevPhase === 'playing' || prevPhase === 'finished') {
        queueRoundAnimation(st, prev, prevLogLen, info);
      } else {
        // 刚进入战斗 / 刷新恢复：直接同步到当前状态，不重播历史回合
        S.logLen = (st.log || []).length;
        HBStage.sync(info);
      }
      renderBattle();
      if (st.phase === 'finished' && !S.animating && !S.animQueue.length) renderResult();
      break;
    }
    default:
      break;
  }
}

// ───────────────────────── 服务地址（局域网 / 公网） ─────────────────────────

function renderServerInfo(info) {
  if (!info) return;
  if (info.heroes) {
    roster = info.heroes;
    updatePreview();
  }
  const lan = info.lan || [];
  const lanUrl = lan.length ? `http://${lan[0]}:${info.port}` : `http://localhost:${info.port}`;
  const pub = info.public || '';

  S.lanUrl = lanUrl;
  S.publicUrl = pub;

  const lanEl = $('#room-addr');
  if (lanEl) lanEl.textContent = lanUrl;

  const pubEl = $('#room-addr-public');
  if (pubEl) {
    pubEl.textContent = pub
      || (info.tunnelStatus === 'starting' ? '穿透启动中…' : '未开启穿透');
    pubEl.classList.toggle('on', !!pub);
  }
  const pubRow = $('#row-public');
  if (pubRow) pubRow.classList.toggle('muted', !pub);
  $('#btn-copy-public').disabled = !pub;

  const lobby = $('#lobby-public');
  if (lobby) {
    lobby.innerHTML = pub
      ? `公网已开启 · <b>${esc(pub)}</b>`
      : (info.tunnelStatus === 'starting'
          ? '内网穿透启动中…'
          : '局域网联机 · 连接同一 Wi-Fi 或热点');
  }
}

async function pollServerInfo() {
  try {
    const res = await fetch('/api/info', { cache: 'no-store' });
    const data = await res.json();
    if (data && data.ok) renderServerInfo(data.info);
  } catch { /* 服务未就绪时忽略 */ }
}

// ───────────────────────── 历史战绩 / 复盘 ─────────────────────────

let historyCache = [];
let historyStatus = 'idle';
let historyRequestId = 0;

async function loadHistory() {
  const requestId = ++historyRequestId;
  historyStatus = 'loading';
  renderHistory();
  try {
    const res = await fetch('/api/history?limit=100', { cache: 'no-store' });
    const data = await res.json();
    if (requestId !== historyRequestId) return;
    if (!res.ok || !data || !data.ok) throw new Error('排行榜数据读取失败');
    historyCache = data.list || [];
    historyStatus = 'loaded';
  } catch {
    if (requestId !== historyRequestId) return;
    historyCache = [];
    historyStatus = 'error';
  }
  renderHistory();
}

function resultTag(p) {
  if (!p) return '—';
  if (p.result === 'win') return '胜';
  if (p.result === 'lose') return '负';
  if (p.result === 'mutual') return '同归于尽';
  return '平';
}

// 列表接口给的是扁平摘要，复盘接口给的是完整角色对象，这里统一取值
function pHeroName(p) { return p?.hero?.name || p?.hero || '—'; }
function pSkillName(p) { return p?.hero?.skill?.name || p?.skill || '—'; }
function pAttack(p) { return p?.attack ?? p?.hero?.attack_power ?? 0; }
function pGold(p) { return p?.gold ?? p?.hero?.gold ?? 0; }
function pHp(p) { return p?.finalHp ?? p?.hero?.health ?? 0; }

function aiModelText(m) {
  const model = m && m.aiModel;
  if (!model || !model.id) return '';
  return model.id + (Number.isFinite(model.update) ? ` · update ${model.update}` : '');
}

function aiModelBadge(m) {
  if (!m || m.mode !== 'ai') return '';
  const text = aiModelText(m);
  const title = m.aiModel?.label ? ` title="${esc(m.aiModel.label)}"` : '';
  return `<span class="model-badge"${title}>AI 模型 ${esc(text || '未知')}</span>`;
}

function renderHistory() {
  const listEl = $('#history-list');
  if (historyStatus === 'idle' || historyStatus === 'loading') {
    listEl.innerHTML = '<p class="hint center">正在读取战绩…</p>';
  } else if (historyStatus === 'error') {
    listEl.innerHTML = '<p class="hint center">读取战绩失败，请返回大厅后重试。</p>';
  } else if (!historyCache.length) {
    listEl.innerHTML = '<p class="hint center">还没有对局记录，先打一局吧。</p>';
  } else {
    listEl.innerHTML = historyCache
      .map((m) => {
        const [a, b] = m.players || [];
        const side = (p) => `
          <span class="hc-side ${p && p.result === 'win' ? 'win' : ''}">
            <b>${esc(p?.name || '—')}</b>
            <span>${esc(pHeroName(p))}</span>
            <em>${resultTag(p)}</em>
          </span>`;
        return `
          <button class="history-card" data-match="${esc(m.id)}">
            <div class="hc-top">
              <span class="hc-time">${esc(m.time)}</span>
              <span class="hc-meta">${isDuelMode(m) ? '<span class="mode-badge">决斗</span>' : ''}${aiModelBadge(m)}房间 ${esc(m.room)} · ${m.rounds} 回合</span>
            </div>
            <div class="hc-players">${side(a)}<span class="hc-vs">VS</span>${side(b)}</div>
            <div class="hc-reason">${esc(m.reason || '')}</div>
          </button>`;
      })
      .join('');
  }
  renderRank();
}

function renderRank() {
  const listEl = $('#rank-list');
  if (historyStatus === 'idle' || historyStatus === 'loading') {
    listEl.innerHTML = '<p class="hint center">正在读取排行榜…</p>';
    return;
  }
  if (historyStatus === 'error') {
    listEl.innerHTML = '<p class="hint center">读取排行榜失败，请返回大厅后重试。</p>';
    return;
  }

  const rows = [];
  for (const m of historyCache) {
    for (const p of m.players || []) {
      if (p.result !== 'win') continue;
      const opp = (m.players || []).find((x) => x !== p);
      rows.push({
        name: p.name,
        hero: pHeroName(p),
        rounds: m.rounds,
        opponent: opp?.name || '—',
        time: m.time,
      });
    }
  }
  rows.sort((a, b) => a.rounds - b.rounds || String(a.time).localeCompare(String(b.time)));
  const top = rows.slice(0, 10);
  $('#rank-list').innerHTML = top.length
    ? '<p class="hint rank-note">近 100 场里最快获胜的 10 场（含 AI）</p>' + top
        .map(
          (r, i) => `
        <div class="rank-row">
          <span class="rank-no ${i < 3 ? 'top' : ''}">${i + 1}</span>
          <span class="rank-name"><b>${esc(r.name)}</b><small>${esc(r.hero)} · 对手 ${esc(r.opponent)}</small></span>
          <span class="rank-rounds">${r.rounds} 回合</span>
        </div>`
        )
        .join('')
    : '<p class="hint center">还没有获胜记录。</p>';
}

function selectHistoryTab(name) {
  const tabs = document.querySelector('#screen-history .tabs');
  if (!tabs) return;
  for (const tab of tabs.querySelectorAll('[data-tab]')) {
    tab.classList.toggle('active', tab.dataset.tab === name);
  }
  const isRank = name === 'rank';
  $('#history-list').classList.toggle('hidden', isRank);
  $('#rank-list').classList.toggle('hidden', !isRank);
  if (isRank) renderRank();
}

function openHistory() {
  selectHistoryTab('matches');
  showScreen('history');
  return loadHistory();
}

function buildReplayText(m) {
  const [a, b] = m.players || [];
  const model = aiModelText(m);
  const line = (p) =>
    `${p?.name || '—'}（${pHeroName(p)}·${pSkillName(p)}）HP ${pHp(p)} ${resultTag(p)}`;
  const body = (m.log || [])
    .map((block) =>
      [
        block.round > 0 ? `—— 第 ${block.round} 回合 ——` : null,
        ...(block.lines || []),
      ]
        .filter(Boolean)
        .join('\n')
    )
    .join('\n');
  return [
    `英雄对决复盘${isDuelMode(m) ? ' · 决斗模式' : ''} · ${m.time} · 共 ${m.rounds} 回合`,
    m.mode === 'ai' ? `AI 模型：${model || '未知'}` : '',
    `${line(a)}  VS  ${line(b)}`,
    m.result?.reason ? `结果：${m.result.reason}` : '',
    body,
  ]
    .filter(Boolean)
    .join('\n');
}

async function openReplay(id) {
  try {
    const res = await fetch('/api/history/' + encodeURIComponent(id), { cache: 'no-store' });
    const data = await res.json();
    if (!data || !data.ok) return toast('找不到这条对局记录');
    const m = data.match;
    const [a, b] = m.players || [];
    const side = (p, index) => {
      const isAiSide = index === 1 && m.mode === 'ai';
      const aiModel = isAiSide ? m.aiModel : null;
      const shownName = aiModel?.id ? aiModel.id : (p?.name || '—');
      const model = isAiSide && aiModel?.id ? aiModelText(m) : '';
      return `
      <div class="rh-side ${p && p.result === 'win' ? 'win' : ''}">
        <b>${esc(shownName)}</b>
        <span>${esc(pHeroName(p))} · ${esc(pSkillName(p))}</span>
        ${model && shownName !== aiModel?.id ? `<div class="rh-model"><span>AI 模型</span><b>${esc(model)}</b></div>` : ''}
        <small>剩余 HP ${pHp(p)} · 攻击 ${pAttack(p)} · 金币 ${pGold(p)}</small>
      </div>`;
    };
    $('#replay-head').innerHTML = `
      <div class="rh-time">${isDuelMode(m) ? '<span class="mode-badge">决斗模式</span>' : ''}${esc(m.time)} · 房间 ${esc(m.room)} · 共 ${m.rounds} 回合</div>
      <div class="rh-vs">${side(a, 0)}<div class="rh-mid">${esc(m.result?.reason || '')}</div>${side(b, 1)}</div>`;
    $('#replay-log').innerHTML = (m.log || [])
      .map((block) => {
        const head = block.round > 0 ? `<div class="log-round">第 ${block.round} 回合</div>` : '';
        const lines = (block.lines || []).map((l) => `<div class="log-line">${esc(l)}</div>`).join('');
        return `<div class="log-block">${head}${lines}</div>`;
      })
      .join('');
    S.replayText = buildReplayText(m);
    hideResult();
    showScreen('replay');
  } catch {
    toast('读取复盘失败');
  }
}

// ───────────────────────── 大厅 ─────────────────────────

let roster = [];
let previewIndex = 0;

function attributes(hero) {
  return `<span><i class="ico hp"></i>生命 <b>${esc(hero.health)}</b></span>
          <span><i class="ico sword"></i>攻击 <b>${esc(hero.attack_power)}</b></span>`;
}

function updatePreview(index = previewIndex) {
  const names = HBHeroes.names;
  previewIndex = (index + names.length) % names.length;
  const name = names[previewIndex];
  const hero = roster.find((h) => h.name === name);
  const stats = hero ? attributes(hero) : '';
  const trait = hero && hero.trait_name ? `${hero.trait_name}：${hero.trait_desc}` : '';
  if ($('#preview-name').textContent === name && $('#preview-stats').innerHTML === stats
      && $('#preview-trait').textContent === trait
      && $('#portraits [aria-pressed="true"]')) return;
  $('#preview-name').textContent = name;
  $('#preview-stats').innerHTML = stats;
  $('#preview-trait').textContent = trait;
  HBHeroes.preview(name);
  for (const btn of $$('#portraits button')) {
    btn.setAttribute('aria-pressed', String(Number(btn.dataset.index) === previewIndex));
  }
}

function initLobby() {
  HBHeroes.names.forEach((name, i) => {
    const btn = document.createElement('button');
    btn.title = name;
    btn.setAttribute('aria-label', '预览' + name);
    btn.dataset.index = i;
    btn.append(HBHeroes.portrait(name));
    btn.addEventListener('click', () => updatePreview(i));
    $('#portraits').append(btn);
  });
  updatePreview();
  $('#hero-prev').addEventListener('click', () => updatePreview(previewIndex - 1));
  $('#hero-next').addEventListener('click', () => updatePreview(previewIndex + 1));
  $('#btn-roll').addEventListener('click', () => {
    const pick = (list) => list[Math.floor(Math.random() * list.length)];
    $('#input-name').value = pick(['星落', '月影', '霜林', '暮光', '晨曦', '逐风', '赤焰', '白夜'])
      + pick(['旅人', '骑士', '歌者', '游侠', '猎手', '术士', '剑客', '领主']);
  });
  $('#btn-rules').addEventListener('click', () => $('#rules').showModal());
  $('#btn-tactics').addEventListener('click', () => $('#tactics').showModal());
}

function getName() {
  const input = $('#input-name');
  let name = input.value.trim();
  if (!name) {
    name = '侠客' + Math.floor(10 + Math.random() * 90);
    input.value = name;
  }
  try { localStorage.setItem(LS_NAME, name); } catch { /* ignore */ }
  return name;
}

async function createRoom(mode = 'pvp') {
  if (S.acting) return;
  S.acting = true;
  try {
    const r = await api('/api/create', { name: getName(), mode });
    enterRoom(r.room, r.token);
  } catch (e) {
    toast(e.message);
  } finally {
    S.acting = false;
  }
}

async function createAiGame(duel = false) {
  if (S.acting) return;
  S.acting = true;
  try {
    const r = await api('/api/create', { name: getName(), mode: 'ai', duel: !!duel });
    enterRoom(r.room, r.token);
  } catch (e) {
    toast(e.message);
  } finally {
    S.acting = false;
  }
}

async function joinRoom() {
  if (S.acting) return;
  const code = $('#input-room').value.trim();
  if (!/^\d{4}$/.test(code)) return toast('请输入 4 位数字房间号');
  S.acting = true;
  try {
    const r = await api('/api/join', { name: getName(), room: code });
    enterRoom(r.room, r.token);
  } catch (e) {
    toast(e.message);
  } finally {
    S.acting = false;
  }
}

// ───────────────────────── 房间等待 ─────────────────────────

function renderRoom() {
  const st = S.state;
  if (!st) return;
  const topTag = $('#screen-room .topbar .tag');
  if (topTag) topTag.textContent = isDuelMode(st) ? '等待对手 · 决斗模式' : '等待对手';
  $('#room-code').textContent = st.room;
  if (st.server) renderServerInfo(st.server);
  else $('#room-addr').textContent = location.host;

  const self = st.you;
  const opp = st.opponent;

  $('#seat-self').className = 'seat filled self';
  $('#seat-self').innerHTML = `
    <span class="avatar">${esc(self.name.slice(0, 1))}</span>
    <div>
      <div class="seat-name">${esc(self.name)} <span class="you-tag">你</span></div>
      <div class="seat-sub">已就位 · 房主</div>
    </div>
    <span class="online-dot ${self.connected ? 'on' : 'off'}"></span>`;

  const oppEl = $('#seat-opp');
  if (opp) {
    const oppSub = opp.isAI
      ? '人机对手 · 随机出战'
      : (opp.connected ? '已就位' : '已断线，等待重连…');
    oppEl.className = 'seat filled opp';
    oppEl.innerHTML = `
      <span class="avatar">${esc(opp.name.slice(0, 1))}</span>
      <div>
        <div class="seat-name">${esc(opp.name)}</div>
        <div class="seat-sub">${esc(oppSub)}</div>
      </div>
      <span class="online-dot ${opp.connected ? 'on' : 'off'}"></span>`;
  } else {
    oppEl.className = 'seat empty';
    oppEl.innerHTML = `
      <span class="avatar ghost">?</span>
      <div>
        <div class="seat-name">等待对手加入…</div>
        <div class="seat-sub">把房间号告诉好友</div>
      </div>`;
  }
}

// ───────────────────────── 选将 ─────────────────────────

function renderSelect() {
  const st = S.state;
  if (!st) return;
  const topTag = $('#screen-select .topbar .tag');
  if (topTag) {
    topTag.textContent = isDuelMode(st)
      ? (st.mode === 'ai' ? '选择出战阵容 · 人机决斗' : '选择出战阵容 · 决斗模式')
      : '选择出战阵容';
  }
  const duelBanner = $('#select-duel-banner');
  if (duelBanner) duelBanner.classList.toggle('hidden', !isDuelMode(st));
  const meta = st.meta;
  const self = st.you;
  const opp = st.opponent;

  if (self.selected && self.hero) {
    S.selHero = meta.heroes.findIndex((h) => h.name === self.hero.name);
    S.selSkill = meta.skills.findIndex((s) => s.name === self.hero.skill.name);
  }
  // 保留按钮和画布，选中或收到对手状态推送时不打断键盘焦点。
  const grid = $('#hero-grid');
  const key = JSON.stringify([meta.heroes, meta.skills]);
  if (grid.dataset.roster !== key) {
    grid.dataset.roster = key;
    grid.innerHTML = meta.heroes.map((h, i) => `
      <button class="pick" data-hero="${i}" title="${esc(h.trait_name ? h.trait_name + '：' + h.trait_desc : '')}">
        <span class="p-name">${esc(h.name)}</span>
        <span class="p-trait">${esc(h.trait_name || '')}</span>
        <span class="attributes">${attributes(h)}</span>
      </button>`).join('');
    meta.heroes.forEach((h, i) => grid.children[i].prepend(HBHeroes.portrait(h.name, true)));
    $('#skill-grid').innerHTML = meta.skills.map((s, i) => `
      <button class="pick" data-skill="${i}">
        <i class="ico" style="--tile:${12 + i}"></i>
        <span class="p-name">${esc(s.name)}</span>
        <span class="p-desc">${s.damage ? '伤害 ' + s.damage : '回复 ' + (s.heal || 200)} · 冷却 ${s.cool_down} 回合</span>
      </button>`).join('');
  }
  const traitHintEl = $('#select-trait-desc');
  if (traitHintEl) {
    const picked = S.selHero !== null ? meta.heroes[S.selHero] : null;
    traitHintEl.textContent = picked
      ? `${picked.name} · ${picked.trait_name}：${picked.trait_desc}`
      : '选择英雄查看成长特性';
  }
  for (const btn of $$('#screen-select .pick')) {
    const active = btn.hasAttribute('data-hero')
      ? Number(btn.dataset.hero) === S.selHero
      : Number(btn.dataset.skill) === S.selSkill;
    btn.disabled = self.selected;
    btn.classList.toggle('selected', active);
    btn.setAttribute('aria-pressed', String(active));
  }

  const pill = $('#select-opp-status');
  const isAi = st.mode === 'ai';
  if (isAi) {
    pill.textContent = isDuelMode(st) ? '人机决斗' : '人机对战';
    pill.className = 'pill ready';
  } else if (!opp) {
    pill.textContent = '等待对手';
    pill.className = 'pill';
  } else if (opp.selected) {
    pill.textContent = '对手已选好';
    pill.className = 'pill ready';
  } else {
    pill.textContent = '对手选择中…';
    pill.className = 'pill';
  }

  const btn = $('#btn-confirm-select');
  if (isAi) {
    btn.disabled = self.selected || S.selHero === null || S.selSkill === null;
    btn.textContent = self.selected ? '已确认' : '确认出战';
    $('#select-hint').textContent = isDuelMode(st)
      ? '确认阵容后立即与 AI 开战；决斗模式下公开对手英雄与技能，当前状态在结算前隐藏。'
      : '确认阵容后立即与 AI 开战。';
  } else if (self.selected) {
    btn.disabled = true;
    btn.textContent = '已确认 · 等待对手';
    $('#select-hint').textContent = '你的阵容已锁定，对手确认后自动开战。';
  } else {
    btn.disabled = S.selHero === null || S.selSkill === null;
    btn.textContent = '确认出战';
    $('#select-hint').textContent = opp && opp.selected
      ? '对手已经选好了，就等你了！'
      : '双方都确认后自动开战。';
  }
}

async function confirmSelect() {
  if (S.acting || !S.state || S.state.phase !== 'selecting') return;
  if (S.selHero === null || S.selSkill === null) return;
  S.acting = true;
  try {
    await api('/api/select', {
      room: S.room,
      token: S.token,
      heroIndex: S.selHero,
      skillIndex: S.selSkill,
    });
  } catch (e) {
    toast(e.message);
  } finally {
    S.acting = false;
    // 第二位玩家确认时，开战推送可能比本次请求的响应先到。
    if (S.phase === 'playing') renderBattle();
  }
}

// ───────────────────────── 战斗 ─────────────────────────

function hpPercent(hp, initialHp) {
  return Math.max(0, Math.min(100, (Math.max(0, hp) / Math.max(1, initialHp)) * 100));
}

function hpSummary(hp, initialHp) {
  const current = Math.max(0, Math.round(hp));
  const ratio = Math.round((Math.max(0, hp) / Math.max(1, initialHp)) * 100);
  return `${current} · ${ratio}%`;
}

/** 舞台每次扣血/回血时，只更新两侧血量数字与血条，避免整页重绘 */
function updateLiveHpDom(live) {
  const st = S.state;
  if (!st || !live || currentScreen !== 'battle') return;
  const yh = st.you && st.you.hero;
  const oh = st.opponent && st.opponent.hero;
  if (yh) {
    $('#self-hp').textContent = hpSummary(live.self, yh.initial_health);
    $('#self-hp-fill').style.width = hpPercent(live.self, yh.initial_health) + '%';
    $('#fighter-self').classList.toggle('dead', live.self <= 0);
  }
  if (oh) {
    $('#enemy-hp').textContent = hpSummary(live.enemy, oh.initial_health);
    $('#enemy-hp-fill').style.width = hpPercent(live.enemy, oh.initial_health) + '%';
    $('#fighter-enemy').classList.toggle('dead', live.enemy <= 0);
  }
}

function renderBattle() {
  const st = S.state;
  if (!st) return;
  if (st.phase === 'playing' && !S.guideAutoOpened) {
    S.guideAutoOpened = true;
    let seen = false;
    try { seen = localStorage.getItem(LS_GUIDE_SEEN) === '1'; } catch { /* ignore */ }
    if (!seen) {
      const guide = $('.battle-guide');
      if (guide) guide.open = true;
      try { localStorage.setItem(LS_GUIDE_SEEN, '1'); } catch { /* ignore */ }
    }
  }
  const you = st.you;
  const opp = st.opponent;
  const yh = you.hero;
  const oh = opp && opp.hero;
  const duel = isDuelMode(st);
  const duelBlind = duel && st.phase === 'playing';
  $('#screen-battle').classList.toggle('duel-blind', duelBlind);
  const duelBanner = $('#battle-duel-banner');
  if (duelBanner) duelBanner.classList.toggle('hidden', !duelBlind);

  $('#battle-room-label').textContent = st.mode === 'ai' ? '人机' : duel ? '决斗' : '房间';
  $('#battle-room').textContent = st.mode === 'ai' ? (duel ? '人机决斗' : '人机对战') : st.room;
  $('#battle-round').textContent = st.phase === 'finished' ? `共 ${st.round} 回合` : `第 ${st.round} 回合`;
  $('#vs-round').textContent = st.round;

  // 演出进行中，血条跟着舞台上的实际扣血走，而不是提前跳到回合结果
  const live = S.animating && window.HBStage ? HBStage.getLiveHp() : null;
  const selfHp = live ? live.self : yh ? yh.health : 0;
  const enemyHp = live ? live.enemy : oh ? oh.health : 0;

  // 己方
  $('#self-name').textContent = you.name;
  $('#self-hero-name').textContent = yh ? yh.name : '—';
  $('#self-hp').textContent = yh ? hpSummary(selfHp, yh.initial_health) : '0';
  $('#self-skill').textContent = yh ? `技能 · ${yh.skill.name}` : '';
  const skillIndex = yh ? st.meta.skills.findIndex((s) => s.name === yh.skill.name) : -1;
  $('[data-action="skill"] .ico').style.setProperty('--tile', skillIndex === -1 ? 23 : 12 + skillIndex);
  $('#self-stats').innerHTML = yh
    ? fighterStats(yh)
    : '';
  const selfFill = $('#self-hp-fill');
  selfFill.style.width = hpPercent(yh ? selfHp : 0, yh ? yh.initial_health : 1) + '%';
  $('#fighter-self').classList.toggle('dead', !!yh && selfHp <= 0);
  $('#self-state').textContent = st.phase === 'playing' && you.submitted ? '已出招' : '';
  $('#self-state').className = 'f-state hot';

  // 对手
  $('#enemy-name').textContent = opp ? opp.name : '等待对手…';
  const enemyFill = $('#enemy-hp-fill');
  if (duelBlind) {
    const identity = opp && opp.heroIdentity;
    $('#enemy-hero-name').textContent = identity ? identity.name : '—';
    $('#enemy-hp').textContent = '隐藏';
    $('#enemy-skill').textContent = identity ? `技能 · ${identity.skill}` : '技能 · 隐藏';
    $('#enemy-stats').innerHTML =
      '<span class="chip duel-secret-chip">攻击 隐藏</span>' +
      '<span class="chip duel-secret-chip">金币 隐藏</span>';
    enemyFill.style.width = '0%';
    $('#fighter-enemy').classList.remove('dead');
  } else {
    $('#enemy-hero-name').textContent = oh ? oh.name : '—';
    $('#enemy-hp').textContent = oh ? hpSummary(enemyHp, oh.initial_health) : '0';
    $('#enemy-skill').textContent = oh ? `技能 · ${oh.skill.name}` : '';
    $('#enemy-stats').innerHTML = oh ? fighterStats(oh) : '';
    enemyFill.style.width = hpPercent(oh ? enemyHp : 0, oh ? oh.initial_health : 1) + '%';
    $('#fighter-enemy').classList.toggle('dead', !!oh && enemyHp <= 0);
  }

  const enemyStateEl = $('#enemy-state');
  if (st.phase === 'playing') {
    if (opp && opp.isAI) {
      enemyStateEl.textContent = 'AI 对手';
      enemyStateEl.className = 'f-state';
    } else if (opp && !opp.connected) {
      enemyStateEl.textContent = '断线…';
      enemyStateEl.className = 'f-state off';
    } else if (opp && opp.submitted) {
      enemyStateEl.textContent = '已出招';
      enemyStateEl.className = 'f-state hot';
    } else {
      enemyStateEl.textContent = '思考中';
      enemyStateEl.className = 'f-state';
    }
  } else {
    enemyStateEl.textContent = '';
    enemyStateEl.className = 'f-state';
  }

  // 行动按钮
  const playing = st.phase === 'playing';
  const locked = !playing || you.submitted || S.acting || S.animating;
  for (const btn of $$('#action-bar [data-action]')) {
    const act = btn.dataset.action;
    let disabled = locked;
    let sub = '';
    if (act === 'attack') {
      sub = yh ? `${Math.ceil(yh.attack_power * 0.8)}~${yh.attack_power}` : '';
    } else if (act === 'skill') {
      if (yh && yh.cool_down > 0) {
        disabled = true;
        sub = `冷却${yh.cool_down}回合`;
      } else {
        sub = yh ? yh.skill.name : '';
      }
    } else if (act === 'pray') {
      sub = '100金·攻/血';
    } else if (act === 'heal') {
      sub = '回复250';
    } else if (act === 'block') {
      sub = yh && yh.trait && yh.trait.id === 'ironwall' ? yh.trait.note : '格挡225';
    }
    btn.disabled = disabled;
    btn.classList.toggle('chosen', playing && you.submitted && you.submittedAction === act);
    const subEl = btn.querySelector('.act-sub');
    if (subEl) subEl.textContent = sub;
  }

  // 提示
  let hint = '';
  if (S.animating) {
    hint = '回合演出中…';
  } else if (st.phase === 'finished') {
    hint = '对局结束';
  } else if (you.submitted) {
    hint = `已提交「${ACTION_TEXT[you.submittedAction] || ''}」，等待对手…`;
  } else if (S.acting) {
    hint = '提交中…';
  } else {
    hint = '选择本回合行动';
  }
  $('#turn-hint').textContent = hint;

  $('#btn-shop').disabled = !playing || !yh || S.animating;
  const skipBtn = $('#btn-stage-skip');
  if (skipBtn) skipBtn.disabled = !S.animating;

  renderLog();
  if (S.shopOpen) renderShop();
  $('#shop-gold').textContent = yh ? yh.gold : 0;
}

function fighterStats(h) {
  const trait = h.trait
    ? `<span class="chip trait-chip" title="${esc(h.trait.desc || '')}">${esc(h.trait.name)}${h.trait.note ? ' · ' + esc(h.trait.note) : ''}</span>`
    : '';
  return `<span class="chip" aria-label="攻击 ${h.attack_power}"><i class="ico sword"></i>${h.attack_power}</span>
          <span class="chip" aria-label="金币 ${h.gold}"><i class="ico coin"></i>${h.gold}</span>
          <span class="chip"><i class="ico ice"></i>冷却 ${h.cool_down}</span>${trait}`;
}

function renderLog() {
  const st = S.state;
  const log = st.log || [];
  const notes = Array.isArray(st.logNotes) ? st.logNotes : [];
  const last = log[log.length - 1];
  const key = `${log.length}:${last ? last.lines.length : 0}:${notes.join('\u0001')}:${st.phase}`;
  if (key === S.lastLogKey) return;

  const isNew = log.length > S.lastLogCount;
  S.lastLogKey = key;
  S.lastLogCount = log.length;

  const el = $('#battle-log');
  const blocks = log
    .map((block, bi) => {
      const fresh = isNew && bi === log.length - 1 ? ' fresh' : '';
      const head = block.round > 0 ? `<div class="log-round">第 ${block.round} 回合</div>` : '';
      const lines = block.lines.map((l) => `<div class="log-line">${esc(l)}</div>`).join('');
      return `<div class="log-block${fresh}">${head}${lines}</div>`;
    });
  if (notes.length) {
    const lines = notes.map((l) => `<div class="log-line">${esc(l)}</div>`).join('');
    blocks.push(`<div class="log-block fresh"><div class="log-round">第 ${esc(st.round)} 回合</div>${lines}</div>`);
  }
  el.innerHTML = blocks.join('');

  requestAnimationFrame(() => {
    el.scrollTop = el.scrollHeight;
  });
}

async function submitAction(action) {
  const st = S.state;
  if (!st || st.phase !== 'playing' || st.you.submitted || S.acting) return;
  S.acting = true;
  renderBattle();
  try {
    await api('/api/action', { room: S.room, token: S.token, action });
    // 乐观更新，SSE 随后会送达权威状态（可能已结算完本回合）
    if (S.state === st) {
      st.you.submitted = true;
      st.you.submittedAction = action;
    }
  } catch (e) {
    toast(e.message);
  } finally {
    S.acting = false;
    if (S.state) renderBattle();
  }
}

async function buyEquipment(index) {
  if (S.acting || !S.state || S.state.phase !== 'playing') return;
  S.acting = true;
  try {
    const r = await api('/api/buy', { room: S.room, token: S.token, index });
    toast(`已购买：${r.item.name}`);
  } catch (e) {
    toast(e.message);
  } finally {
    S.acting = false;
    if (S.state) renderBattle();
  }
}

// ───────────────────────── 商店 ─────────────────────────

function setShopOpen(open) {
  S.shopOpen = open;
  $('#shop-sheet').classList.toggle('hidden', !open);
  $('#shop-backdrop').classList.toggle('hidden', !open);
  if (open) renderShop();
}

function renderShop() {
  const st = S.state;
  if (!st || st.phase !== 'playing' || !st.you.hero) return;
  const hero = st.you.hero;
  $('#shop-gold').textContent = hero.gold;

  $('#shop-list').innerHTML = st.meta.shop
    .map((item, i) => ({ item, i }))
    .sort((a, b) => a.item.price - b.item.price || a.i - b.i)
    .map(({ item, i }) => {
      const parts = [];
      if (item.attack_bonus) parts.push(`攻击 +${item.attack_bonus}`);
      if (item.health_bonus) parts.push(`生命 +${item.health_bonus}`);
      const afford = hero.gold >= item.price;
      return `
        <div class="shop-item">
          <div>
            <div class="shop-name">${esc(item.name)}</div>
            <div class="shop-desc">${parts.join(' · ')}</div>
          </div>
          <button class="btn small buy-btn" data-buy="${i}" ${afford ? '' : 'disabled'}><i class="ico coin"></i>${item.price}</button>
        </div>`;
    })
    .join('');
}

// ───────────────────────── 结算 ─────────────────────────

function renderResult() {
  const st = S.state;
  const r = st && st.result;
  if (!r) return hideResult();

  const overlay = $('#result-overlay');
  overlay.classList.remove('hidden');
  $('#result-card').dataset.outcome = r.outcome;

  const titles = { win: '胜 利', lose: '惜 败', draw: '平 局', mutual: '玉石俱焚' };
  $('#result-kicker').textContent = '对局结束';
  $('#result-title').textContent = titles[r.outcome] || '对局结束';
  $('#result-reason').textContent = r.reason || '';

  const yh = st.you.hero;
  const oh = st.opponent && st.opponent.hero;
  $('#result-stats').innerHTML = yh
    ? `<div><span>你 · ${esc(yh.name)}</span><b>HP ${yh.health}</b></div>` +
      (oh ? `<div><span>对手 · ${esc(oh.name)}</span><b>HP ${oh.health}</b></div>` : '')
    : '';

  const btn = $('#btn-rematch');
  const oppVoted = !!(st.opponent && st.opponent.rematch);
  const replayBtn = $('#btn-view-replay');
  if (replayBtn) replayBtn.classList.toggle('hidden', !st.result.recordId);
  if (st.mode === 'ai') {
    btn.disabled = false;
    btn.textContent = '再来一局';
    $('#rematch-hint').textContent = '直接重新选择阵容，与 AI 再战一局';
  } else if (st.you.rematch) {
    btn.disabled = true;
    btn.textContent = '已申请 · 等待对手';
    $('#rematch-hint').textContent = '对手同意后将重新选将开局';
  } else {
    btn.disabled = false;
    btn.textContent = oppVoted ? '对手想再来一局 · 同意' : '再来一局';
    $('#rematch-hint').textContent = oppVoted ? '对手已经申请再来一局' : '双方都同意后重新选将开局';
  }
}

function hideResult() {
  $('#result-overlay').classList.add('hidden');
}

async function requestRematch() {
  if (S.acting || !S.state || S.state.phase !== 'finished') return;
  S.acting = true;
  try {
    await api('/api/rematch', { room: S.room, token: S.token });
  } catch (e) {
    toast(e.message);
  } finally {
    S.acting = false;
    if (S.state) renderResult();
  }
}

// ───────────────────────── 复制房间号 ─────────────────────────

async function copyText(text, okMessage) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
    } else {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      ta.setSelectionRange(0, text.length);
      const ok = document.execCommand('copy');
      document.body.removeChild(ta);
      if (!ok) throw new Error('copy failed');
    }
    toast(okMessage);
  } catch {
    toast(`复制失败，请手动记下：${text}`);
  }
}

function copyRoomCode() {
  const text = (S.state && S.state.room) || S.room || '';
  copyText(text, `房间号 ${text} 已复制`);
}

function copyLanAddress() {
  const text = S.lanUrl || `${location.origin}`;
  copyText(text, `局域网地址已复制：${text}`);
}

function copyPublicAddress() {
  if (!S.publicUrl) return toast('公网地址还没就绪，请稍候再试');
  copyText(S.publicUrl, `公网地址已复制：${S.publicUrl}`);
}

// ───────────────────────── 事件绑定与启动 ─────────────────────────

function bindEvents() {
  $('#btn-create').addEventListener('click', () => createRoom('pvp'));
  $('#btn-create-duel').addEventListener('click', () => createRoom('duel'));
  $('#btn-ai-game').addEventListener('click', () => createAiGame(false));
  const aiDuelBtn = $('#btn-ai-duel');
  if (aiDuelBtn) aiDuelBtn.addEventListener('click', () => createAiGame(true));
  $('#btn-join').addEventListener('click', joinRoom);
  $('#input-room').addEventListener('input', (e) => {
    e.target.value = e.target.value.replace(/\D/g, '').slice(0, 4);
  });
  $('#input-room').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') joinRoom();
  });

  $('#btn-leave-room').addEventListener('click', leaveRoom);
  $('#btn-leave-select').addEventListener('click', leaveRoom);
  $('#btn-leave-battle').addEventListener('click', leaveRoom);
  $('#btn-copy-room').addEventListener('click', copyRoomCode);
  $('#btn-copy-lan').addEventListener('click', copyLanAddress);
  $('#btn-copy-public').addEventListener('click', copyPublicAddress);

  $('#hero-grid').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-hero]');
    if (!btn || !S.state || S.state.you.selected) return;
    S.selHero = Number(btn.dataset.hero);
    renderSelect();
  });
  $('#skill-grid').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-skill]');
    if (!btn || !S.state || S.state.you.selected) return;
    S.selSkill = Number(btn.dataset.skill);
    renderSelect();
  });
  $('#btn-confirm-select').addEventListener('click', confirmSelect);

  $('#action-bar').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-action]');
    if (!btn || btn.disabled) return;
    submitAction(btn.dataset.action);
  });

  $('#btn-shop').addEventListener('click', () => {
    if (!S.state || S.state.phase !== 'playing') return;
    setShopOpen(true);
  });
  $('#btn-shop-close').addEventListener('click', () => setShopOpen(false));
  $('#shop-backdrop').addEventListener('click', () => setShopOpen(false));
  $('#shop-list').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-buy]');
    if (!btn || btn.disabled) return;
    buyEquipment(Number(btn.dataset.buy));
  });

  // 舞台工具：音效开关 / 跳过演出
  const soundButtons = $$('#btn-stage-sound, #btn-sound');
  const syncSoundBtn = () => {
    const muted = HBStage.isMuted();
    for (const btn of soundButtons) {
      btn.innerHTML = `<i class="ico ${muted ? 'muted' : 'sound'}"></i>`;
      btn.setAttribute('aria-pressed', String(!muted));
      btn.title = muted ? '开启音效' : '关闭音效';
    }
  };
  for (const soundBtn of soundButtons) {
    soundBtn.addEventListener('click', () => {
      HBStage.setMuted(!HBStage.isMuted());
      syncSoundBtn();
    });
  }
  syncSoundBtn();
  const skipBtn = $('#btn-stage-skip');
  if (skipBtn) {
    skipBtn.addEventListener('click', () => {
      if (!S.animating || !window.HBStage) return;
      HBStage.skip();
      toast('已跳过演出');
    });
  }

  $('#btn-rematch').addEventListener('click', requestRematch);
  $('#btn-back-lobby').addEventListener('click', leaveRoom);
  $('#btn-view-replay').addEventListener('click', () => {
    const rid = S.state && S.state.result && S.state.result.recordId;
    if (rid) openReplay(rid);
  });

  // 历史战绩
  $('#btn-history').addEventListener('click', openHistory);
  $('#btn-history-back').addEventListener('click', () => showScreen('lobby'));
  $('#btn-replay-back').addEventListener('click', openHistory);
  $('#btn-copy-replay').addEventListener('click', () => {
    if (!S.replayText) return toast('没有可复制的战报');
    copyText(S.replayText, '战报文本已复制');
  });
  document.querySelector('#screen-history .tabs').addEventListener('click', (e) => {
    const tab = e.target.closest('[data-tab]');
    if (!tab) return;
    selectHistoryTab(tab.dataset.tab);
  });
  $('#history-list').addEventListener('click', (e) => {
    const card = e.target.closest('[data-match]');
    if (!card) return;
    openReplay(card.dataset.match);
  });
}

async function init() {
  if (window.HBStage) {
    HBStage.init($('#stage'));
    HBStage.onHpChange(updateLiveHpDom);
  }
  bindEvents();
  initLobby();

  const nameInput = $('#input-name');
  try { nameInput.value = localStorage.getItem(LS_NAME) || ''; } catch { /* ignore */ }

  pollServerInfo();
  setInterval(pollServerInfo, 15000);

  const saved = loadSession();
  if (saved && saved.room && saved.token) {
    try {
      const st = await fetchState(saved.room, saved.token);
      S.room = saved.room;
      S.token = saved.token;
      applyState(st);
      connectSSE();
    } catch (e) {
      if (e.status === 404 || e.status === 403) clearSession();
    }
  }
}

document.addEventListener('DOMContentLoaded', init);
