// stage.js - 2D 像素舞台（Canvas 2D，零依赖）
// 负责战斗画面的像素角色、技能特效、飘字、震屏与结算印章。
// 由 app.js 调用：HBStage.init(canvas) / HBStage.sync(info) / HBStage.playRound(job)。

(function () {
  'use strict';

  const NS = (window.HBStage = {});

  const TAU = Math.PI * 2;
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const lerp = (a, b, t) => a + (b - a) * t;
  const easeOut = (t) => 1 - Math.pow(1 - t, 3);
  const rand = (a, b) => a + Math.random() * (b - a);
  const pick = (arr) => arr[Math.floor(Math.random() * arr.length)];

  const ACTION_CN = { attack: '攻击', skill: '技能', pray: '祈福', heal: '恢复', block: '格挡' };
  const ICE_SPIKES = [[-26, 14], [-17, 22], [22, 18], [29, 12]];

  const SERIF = '"Microsoft YaHei","PingFang SC",sans-serif';
  const SANS = '-apple-system,"Microsoft YaHei","PingFang SC",sans-serif';

  // ───────────────────────── 画布与场景状态 ─────────────────────────

  let canvas = null;
  let ctx = null;
  let W = 0;
  let H = 0;
  let DPR = 1;
  let raf = 0;
  let prevT = 0;
  let time = 0;

  function makeFighter(isSelf) {
    return {
      isSelf,
      name: '',
      hero: '',
      skill: '',
      hidden: false,
      hp: 0,
      dead: false,
      dir: isSelf ? -1 : 1, // 对手在左面向右，己方在右面向左
      x: 0,
      y: 0,
      s: 1,
      lunge: 0,
      hurt: 0,
      shield: 0,
      cast: 0,
      blue: 0,
      deadT: 0,
    };
  }

  const F = { enemy: makeFighter(false), self: makeFighter(true) };

  // 特效对象池（每帧更新，过期移除）
  let parts = [];
  let floats = [];
  let arcs = [];
  let bolts = [];
  let rings = [];
  let pillars = [];
  let cracks = [];
  let orbs = [];
  let labels = [];
  let stamp = null;
  let flash = { a: 0, color: '255,255,255' };
  let tint = { a: 0, color: '150,220,255' };
  let shake = 0;

  // 补间：由渲染循环驱动，暂停/隐藏标签页不会跳帧
  let tweens = [];
  let runToken = 0;
  let fast = false;

  function flushTweens() {
    const list = tweens;
    tweens = [];
    for (const tw of list) tw.resolve();
  }

  function tween(ms, fn) {
    if (fast) {
      try { fn(1); } catch { /* ignore */ }
      return Promise.resolve();
    }
    return new Promise((resolve) => {
      tweens.push({ t: 0, dur: Math.max(0.001, ms / 1000), fn, resolve });
    });
  }

  function wait(ms) {
    return tween(ms, () => {});
  }

  // ───────────────────────── 音效（WebAudio 合成，无素材文件） ─────────────────────────

  let actx = null;
  let muted = false;

  function ensureAudio() {
    if (!actx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      actx = new AC();
    }
    if (actx.state === 'suspended') actx.resume().catch(() => {});
    return actx;
  }

  function tone(freq, dur, type, gain, freqEnd, delay) {
    const a = ensureAudio();
    if (!a) return;
    const t0 = a.currentTime + (delay || 0);
    const o = a.createOscillator();
    const g = a.createGain();
    o.type = type || 'sine';
    o.frequency.setValueAtTime(freq, t0);
    if (freqEnd) o.frequency.exponentialRampToValueAtTime(Math.max(20, freqEnd), t0 + dur);
    g.gain.setValueAtTime(0.0001, t0);
    g.gain.exponentialRampToValueAtTime(gain, t0 + 0.012);
    g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
    o.connect(g).connect(a.destination);
    o.start(t0);
    o.stop(t0 + dur + 0.02);
  }

  function noise(dur, gain, freq, type, q, delay) {
    const a = ensureAudio();
    if (!a) return;
    const len = Math.max(1, Math.floor(a.sampleRate * dur));
    const buf = a.createBuffer(1, len, a.sampleRate);
    const data = buf.getChannelData(0);
    for (let i = 0; i < len; i++) data[i] = Math.random() * 2 - 1;
    const src = a.createBufferSource();
    src.buffer = buf;
    const flt = a.createBiquadFilter();
    flt.type = type || 'bandpass';
    flt.frequency.value = freq;
    flt.Q.value = q || 1;
    const g = a.createGain();
    const t0 = a.currentTime + (delay || 0);
    g.gain.setValueAtTime(gain, t0);
    g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
    src.connect(flt).connect(g).connect(a.destination);
    src.start(t0);
  }

  function sfx(kind) {
    if (muted) return;
    try {
      switch (kind) {
        case 'reveal': tone(520, 0.07, 'triangle', 0.045, 700); break;
        case 'swing': noise(0.11, 0.05, 1400, 'bandpass', 1.2); break;
        case 'hit':
          noise(0.1, 0.08, 500, 'lowpass', 0.8);
          tone(130, 0.16, 'square', 0.05, 55);
          break;
        case 'crit':
          noise(0.14, 0.11, 800, 'lowpass', 0.8);
          tone(880, 0.26, 'sawtooth', 0.06, 180);
          tone(110, 0.2, 'square', 0.06, 45);
          break;
        case 'block':
          tone(1250, 0.1, 'square', 0.035, 900);
          tone(1900, 0.12, 'triangle', 0.03, 1500, 0.02);
          break;
        case 'reflect':
          tone(900, 0.13, 'triangle', 0.055, 1500);
          noise(0.08, 0.05, 2200, 'bandpass', 2);
          break;
        case 'fire':
          noise(0.32, 0.07, 700, 'lowpass', 0.7);
          tone(190, 0.3, 'sawtooth', 0.045, 60);
          break;
        case 'thunder':
          noise(0.34, 0.12, 2600, 'highpass', 0.6);
          tone(70, 0.36, 'square', 0.06, 35);
          break;
        case 'charge': tone(180, 0.3, 'sawtooth', 0.045, 420); break;
        case 'ult':
          noise(0.36, 0.11, 600, 'lowpass', 0.7);
          tone(150, 0.5, 'sawtooth', 0.075, 42);
          tone(980, 0.22, 'square', 0.04, 160, 0.05);
          break;
        case 'ice':
          tone(1400, 0.24, 'sine', 0.05, 900);
          tone(2100, 0.16, 'triangle', 0.03, 1600, 0.05);
          noise(0.18, 0.04, 4200, 'highpass', 0.8);
          break;
        case 'whirl':
          tone(260, 0.13, 'triangle', 0.05, 620);
          noise(0.1, 0.045, 1100, 'bandpass', 1.5);
          break;
        case 'heal':
          tone(523, 0.16, 'sine', 0.055);
          tone(659, 0.16, 'sine', 0.055, null, 0.09);
          tone(784, 0.24, 'sine', 0.055, null, 0.18);
          break;
        case 'buff':
          tone(660, 0.12, 'triangle', 0.05, 880);
          tone(990, 0.16, 'sine', 0.045, 1100, 0.09);
          break;
        case 'fail': tone(230, 0.22, 'sine', 0.05, 140); break;
        case 'stance': tone(430, 0.11, 'triangle', 0.04, 380); break;
        case 'stamp':
          noise(0.16, 0.09, 300, 'lowpass', 0.7);
          tone(95, 0.4, 'square', 0.07, 48);
          break;
        case 'win':
          tone(523, 0.2, 'triangle', 0.055);
          tone(659, 0.2, 'triangle', 0.055, null, 0.12);
          tone(784, 0.3, 'triangle', 0.06, null, 0.24);
          break;
        case 'lose': tone(340, 0.5, 'sine', 0.055, 150); break;
        default: break;
      }
    } catch { /* 音频不可用时静默 */ }
  }

  NS.setMuted = function (m) {
    muted = !!m;
    try { localStorage.setItem('herobattle.muted.v1', muted ? '1' : '0'); } catch { /* ignore */ }
  };
  NS.isMuted = () => muted;

  // ───────────────────────── 尺寸与布局 ─────────────────────────

  function layoutFighters() {
    const gy = H * 0.85;
    const s = Math.min((gy - 35) / 158, W / 455, 1.96);
    F.enemy.x = W * 0.27;
    F.enemy.y = gy;
    F.enemy.s = s;
    F.enemy.dir = 1;
    F.self.x = W * 0.73;
    F.self.y = gy;
    F.self.s = s;
    F.self.dir = -1;
  }

  function resize() {
    if (!canvas) return;
    const parent = canvas.parentElement;
    const w = parent.clientWidth;
    const h = parent.clientHeight;
    if (!w || !h) return;
    DPR = Math.min(2, window.devicePixelRatio || 1);
    W = w;
    H = h;
    canvas.width = Math.round(W * DPR);
    canvas.height = Math.round(H * DPR);
    layoutFighters();
  }

  NS.init = function (cv) {
    canvas = cv;
    if (!canvas) return;
    ctx = canvas.getContext('2d');
    try { NS.setMuted(localStorage.getItem('herobattle.muted.v1') === '1'); } catch { /* ignore */ }
    const ro = new ResizeObserver(resize);
    ro.observe(canvas.parentElement);
    window.addEventListener('resize', resize);
    resize();
    if (!raf) {
      prevT = performance.now();
      raf = requestAnimationFrame(loop);
    }
  };

  // ───────────────────────── 对外接口 ─────────────────────────

  NS.getLiveHp = () => ({ self: Math.max(0, Math.round(F.self.hp)), enemy: Math.max(0, Math.round(F.enemy.hp)) });

  // 血条随演出逐次扣血/回血时回调（app.js 用它同步 DOM 血量）
  let onHpChange = null;
  NS.onHpChange = function (fn) {
    onHpChange = fn;
  };
  function notifyHp() {
    if (!onHpChange) return;
    try { onHpChange(NS.getLiveHp()); } catch { /* ignore */ }
  }

  NS.sync = function (info) {
    if (!info) return;
    if (info.enemy) {
      F.enemy.name = info.enemy.name || '';
      F.enemy.hidden = !!info.enemy.hidden;
      F.enemy.hero = F.enemy.hidden ? '' : (info.enemy.hero || '');
      F.enemy.skill = F.enemy.hidden ? '' : (info.enemy.skill || '');
      if (F.enemy.hidden) {
        F.enemy.hp = 0;
        F.enemy.dead = false;
        F.enemy.deadT = 0;
      }
      if (info.enemy.hp !== undefined) {
        F.enemy.hp = info.enemy.hp;
        F.enemy.dead = info.enemy.hp <= 0;
      }
    }
    if (info.self) {
      F.self.name = info.self.name || '';
      F.self.hero = info.self.hero || '';
      F.self.skill = info.self.skill || '';
      if (info.self.hp !== undefined) {
        F.self.hp = info.self.hp;
        F.self.dead = info.self.hp <= 0;
      }
    }
    notifyHp();
  };

  NS.reset = function () {
    runToken++;
    fast = false;
    flushTweens();
    for (const list of [parts, floats, arcs, bolts, rings, pillars, cracks, orbs, labels]) list.length = 0;
    stamp = null;
    flash.a = 0;
    tint.a = 0;
    shake = 0;
    for (const f of [F.enemy, F.self]) {
      f.hurt = 0;
      f.shield = 0;
      f.cast = 0;
      f.blue = 0;
      f.lunge = 0;
      f.deadT = 0;
      f.dead = false;
    }
  };

  NS.skip = function () {
    fast = true;
    flushTweens();
  };

  NS.clearFast = function () {
    fast = false;
  };

  NS.isFast = () => fast;

  // ───────────────────────── 补间与状态更新 ─────────────────────────

  function update(dt) {
    // 补间
    for (const tw of [...tweens]) {
      tw.t += dt;
      const p = clamp(tw.t / tw.dur, 0, 1);
      try { tw.fn(p); } catch { /* ignore */ }
      if (p >= 1) {
        const i = tweens.indexOf(tw);
        if (i !== -1) tweens.splice(i, 1);
        tw.resolve();
      }
    }

    // 角色姿态衰减
    for (const f of [F.enemy, F.self]) {
      f.hurt = Math.max(0, f.hurt - dt * 3.4);
      f.shield = Math.max(0, f.shield - dt * 1.4);
      f.cast = Math.max(0, f.cast - dt * 2.0);
      f.blue = Math.max(0, f.blue - dt * 0.9);
      f.lunge += (0 - f.lunge) * Math.min(1, dt * 7);
      if (f.dead) f.deadT = Math.min(1, f.deadT + dt * 3.2);
      else f.deadT = Math.max(0, f.deadT - dt * 4);
    }

    // 粒子
    for (const p of parts) {
      p.t += dt;
      p.x += p.vx * dt;
      p.y += p.vy * dt;
      p.vy += p.grav * dt;
      p.vx *= Math.pow(p.drag, dt * 60);
      p.vy *= Math.pow(p.drag, dt * 60);
      p.rot += p.vr * dt;
    }
    parts = parts.filter((p) => p.t < p.life);

    for (const a of arcs) a.t += dt;
    arcs = arcs.filter((a) => a.t < a.life);
    for (const b of bolts) b.t += dt;
    bolts = bolts.filter((b) => b.t < b.life);
    for (const r of rings) r.t += dt;
    rings = rings.filter((r) => r.t < r.life);
    for (const p of pillars) p.t += dt;
    pillars = pillars.filter((p) => p.t < p.life);
    for (const k of cracks) k.t += dt;
    cracks = cracks.filter((k) => k.t < k.life);
    for (const o of orbs) o.t += dt;
    orbs = orbs.filter((o) => o.t < o.life);
    for (const f of floats) f.t += dt;
    floats = floats.filter((f) => f.t < f.delay + f.life);
    for (const l of labels) l.t += dt;
    labels = labels.filter((l) => l.t < l.life);
    if (stamp) {
      stamp.t += dt;
      if (stamp.t >= stamp.life) stamp = null;
    }

    const d = dt * 60;
    flash.a = Math.max(0, flash.a - dt * 3.6);
    tint.a = Math.max(0, tint.a - dt * 1.6);
    shake = Math.max(0, shake - d * 0.9);
  }

  // ───────────────────────── 发射器 ─────────────────────────

  function emit(o) {
    if (parts.length > 280) return;
    parts.push({
      x: o.x,
      y: o.y,
      vx: o.vx || 0,
      vy: o.vy || 0,
      r: o.r || 3,
      color: o.color || '#fff',
      kind: o.kind || 'dot',
      t: 0,
      life: o.life || 0.6,
      grav: o.grav || 0,
      drag: o.drag === undefined ? 0.92 : o.drag,
      rot: o.rot || 0,
      vr: o.vr || 0,
      add: !!o.add,
      alpha: o.alpha === undefined ? 1 : o.alpha,
      fade: o.fade || 'all',
    });
  }

  function burst(x, y, n, colors, opt) {
    opt = opt || {};
    const sp = opt.speed || [40, 160];
    const rRange = opt.r || [2, 5];
    const lifeRange = opt.life || [0.35, 0.8];
    for (let i = 0; i < n; i++) {
      let ang;
      if (opt.ang !== undefined) {
        const spread = opt.spread === undefined ? Math.PI : opt.spread;
        ang = opt.ang + rand(-spread, spread);
      } else {
        ang = rand(0, TAU);
      }
      const v = rand(sp[0], sp[1]);
      emit({
        x: x + rand(-4, 4),
        y: y + rand(-4, 4),
        vx: Math.cos(ang) * v,
        vy: Math.sin(ang) * v - (opt.up || 0),
        r: rand(rRange[0], rRange[1]),
        color: pick(colors),
        kind: opt.kind,
        life: rand(lifeRange[0], lifeRange[1]),
        grav: opt.grav === undefined ? 180 : opt.grav,
        drag: opt.drag === undefined ? 0.92 : opt.drag,
        rot: rand(0, TAU),
        vr: rand(-6, 6),
        add: opt.add,
        alpha: opt.alpha,
        fade: opt.fade,
      });
    }
  }

  function floatOn(f, text, color, size, opt) {
    opt = opt || {};
    floats.push({
      x: f.x + (opt.dx || 0) + rand(-8, 8),
      y: f.y - 122 * f.s + (opt.dy || 0),
      text,
      color,
      size: size * clamp(f.s, 0.85, 1.2),
      rise: opt.rise === undefined ? 34 : opt.rise,
      t: 0,
      life: opt.life || 0.95,
      delay: opt.delay || 0,
      crit: !!opt.crit,
      serif: !!opt.serif,
      weight: opt.weight,
    });
  }

  function floatText(x, y, text, color, size, opt) {
    opt = opt || {};
    floats.push({
      x,
      y,
      text,
      color,
      size,
      rise: opt.rise === undefined ? 34 : opt.rise,
      t: 0,
      life: opt.life || 0.95,
      delay: opt.delay || 0,
      crit: !!opt.crit,
      serif: !!opt.serif,
      weight: opt.weight,
    });
  }

  function ring(x, y, r0, r1, color, width, life) {
    rings.push({ x, y, r0, r1, color, width: width || 3, t: 0, life: life || 0.45 });
  }

  function arc(x, y, r, start, end, color, width, life, opt) {
    arcs.push(Object.assign({ x, y, r, start, end, color, width: width || 5, t: 0, life: life || 0.3 }, opt || {}));
  }

  function bolt(pts, color, width, life) {
    bolts.push({ pts, color, width: width || 3, t: 0, life: life || 0.32 });
  }

  function crack(pts, color, life) {
    cracks.push({ pts, color: color || 'rgba(240,214,154,0.75)', t: 0, life: life || 0.85 });
  }

  function hitPoint(f) {
    return { x: f.x + f.dir * 4 * f.s, y: f.y - 76 * f.s };
  }

  function applyDamage(f, amount) {
    f.hp = Math.max(0, f.hp - amount);
    if (f.hp <= 0) f.dead = true;
    notifyHp();
  }

  function applyHeal(f, amount) {
    f.hp = Math.max(0, f.hp + amount);
    notifyHp();
  }

  function damageFloat(f, amount, crit, kind, prefix) {
    const text = (prefix || '-') + amount;
    let color = '#ffb1a5';
    if (crit) color = '#ffe08a';
    else if (kind === 'ice') color = '#a8e6ff';
    else if (kind === 'fire') color = '#ffb072';
    else if (kind === 'reflect') color = '#f0d69a';
    floatOn(f, text, color, crit ? 31 : 24, { crit: !!crit });
    if (crit) floatOn(f, '暴击', '#ffe08a', 17, { delay: 0.06, dy: -20, rise: 26, serif: true });
  }

  // ───────────────────────── 回合演出 ─────────────────────────

  function actionText(act, sideWord, skillName) {
    if (!act) return sideWord + ' · 等待';
    if (act === 'skill') return sideWord + ' · 技能「' + (skillName || '') + '」';
    return sideWord + ' · ' + (ACTION_CN[act] || act);
  }

  NS.playRound = async function (job) {
    const token = runToken;
    const seat = job.seat;
    const map = (idx) => (idx === seat ? 'self' : 'enemy');
    const alive = () => token === runToken && !fast;

    // 起始血量与姿态
    F.self.hp = job.startHp.self;
    F.enemy.hp = job.startHp.enemy;
    for (const f of [F.enemy, F.self]) {
      f.dead = false;
      f.deadT = 0;
      f.hurt = 0;
      f.lunge = 0;
      f.shield = 0;
      f.cast = 0;
      f.blue = 0;
    }
    if (job.self) {
      F.self.name = job.self.name || F.self.name;
      F.self.hero = job.self.hero || F.self.hero;
      F.self.skill = job.self.skill || F.self.skill;
    }
    if (job.enemy) {
      F.enemy.name = job.enemy.name || F.enemy.name;
      F.enemy.hero = job.enemy.hero || F.enemy.hero;
      F.enemy.skill = job.enemy.skill || F.enemy.skill;
    }

    const finishNow = () => {
      F.self.hp = job.finalHp.self;
      F.enemy.hp = job.finalHp.enemy;
      F.self.dead = F.self.hp <= 0;
      F.enemy.dead = F.enemy.hp <= 0;
      notifyHp();
    };

    notifyHp();
    if (fast) {
      finishNow();
      return;
    }

    // ① 读招揭示
    const acts = job.block.actions || [];
    const myAct = acts[seat];
    const oppAct = acts[1 - seat];
    labels.push({ side: 'enemy', text: actionText(oppAct, '对手', job.enemy && job.enemy.skill), t: 0, life: 0.6 });
    labels.push({ side: 'self', text: actionText(myAct, '你', job.self && job.self.skill), t: 0, life: 0.6 });
    sfx('reveal');
    await wait(560);
    if (token !== runToken) return;

    // ② 按顺序演出事件
    for (const ev of job.block.events || []) {
      if (!alive()) break;
      await playEvent(ev, job, map, token);
      if (token !== runToken) return;
    }

    // ③ 终局印章
    if (job.finish && alive()) {
      await playStamp(job.finish, token);
      if (token !== runToken) return;
    }

    finishNow();
  };

  async function playEvent(ev, job, map, token) {
    const side = map(ev.actor);
    const tgtSide = map(ev.target);
    const me = F[side];
    const foe = F[tgtSide];
    const ok = () => token === runToken && !fast;

    if (ev.type === 'attack') {
      sfx('swing');
      tween(230, (p) => { me.lunge = Math.sin(Math.min(1, p * 1.5) * Math.PI) * 0.85; });
      await wait(140);
      if (!ok()) return;
      const hp = hitPoint(foe);
      const face = me.dir > 0 ? 0 : Math.PI;

      if (ev.outcome === 'hit' || ev.outcome === 'counter') {
        foe.hurt = 1;
        arc(hp.x, hp.y, 30 * foe.s, face - 0.95, face + 0.95, ev.crit ? '#ffe08a' : '#f4ead8', (ev.crit ? 7 : 5) * foe.s, 0.28, { glow: true, double: true });
        burst(hp.x, hp.y, 9, ['#0c0a08', '#1c1611', '#2a2119'], { speed: [50, 150], r: [2.5, 6], life: [0.3, 0.6], grav: 220 });
        burst(hp.x, hp.y, ev.crit ? 16 : 8, ev.crit ? ['#ffe08a', '#ffd166', '#fff3c4'] : ['#ff8a7a', '#e8d8c0'], { speed: [80, 220], r: [1.5, 3.5], life: [0.2, 0.45], grav: 120, add: true });
        if (ev.outcome === 'counter') floatOn(me, '格挡反击', '#f0d69a', 17, { serif: true, dy: -8 });
        if (ev.crit) {
          flash = { a: 0.24, color: '255,224,150' };
          shake = Math.max(shake, 11);
          sfx('crit');
        } else {
          shake = Math.max(shake, 5);
          sfx('hit');
        }
        applyDamage(foe, ev.damage);
        if (foe.hp <= 0) foe.dead = true;
        if (ev.outcome === 'counter') damageFloat(foe, ev.damage, ev.crit, 'reflect', '反击 -');
        else damageFloat(foe, ev.damage, ev.crit, 'hit');
        if (ev.superEffective) floatOn(foe, '效果超群', '#ffe08a', 19, { delay: 0.08, dy: -24, rise: 30, serif: true });
        await wait(ev.crit ? 430 : 330);
      } else if (ev.outcome === 'fullBlock') {
        foe.shield = 1;
        sfx('block');
        arc(hp.x, hp.y, 40 * foe.s, face - 1.05, face + 1.05, '#f0d69a', 6 * foe.s, 0.34, { glow: true });
        burst(hp.x, hp.y, 12, ['#f0d69a', '#fff3c4', '#d8b26a'], { speed: [70, 190], r: [1.5, 3.5], life: [0.2, 0.45], grav: 80, add: true, ang: face, spread: 1.2 });
        floatOn(foe, '完全格挡', '#f0d69a', 17, { serif: true, dy: -8 });
        if (ev.superEffective) floatOn(me, '效果超群', '#ffe08a', 18, { delay: 0.12, dy: -22, rise: 28, serif: true });
        shake = Math.max(shake, 4);
        await wait(280);
      } else if (ev.outcome === 'tie') {
        foe.shield = 1;
        sfx('block');
        arc(hp.x, hp.y, 38 * foe.s, face - 0.95, face + 0.95, '#e5d6aa', 5 * foe.s, 0.34, { glow: true, double: true });
        burst(hp.x, hp.y, 10, ['#fff3c4', '#d8b26a', '#bcd4e6'], { speed: [55, 145], r: [1.5, 3], life: [0.22, 0.42], grav: 60, add: true, ang: face, spread: 0.9 });
        floatOn(foe, '势均力敌', '#fff0be', 17, { serif: true, dy: -8 });
        if (ev.superEffective) floatOn(me, '效果超群', '#ffe08a', 18, { delay: 0.12, dy: -22, rise: 28, serif: true });
        shake = Math.max(shake, 2);
        await wait(330);
      } else {
        // 格挡被击穿（或游侠「穿隙」）：只受超出/穿透的部分
        foe.shield = 1;
        sfx('block');
        arc(hp.x, hp.y, 40 * foe.s, face - 1.05, face + 1.05, '#f0d69a', 6 * foe.s, 0.3, { glow: true });
        // 裂纹
        for (let i = 0; i < 3; i++) {
          const a = face + rand(-0.7, 0.7);
          const pts = [{ x: hp.x, y: hp.y }];
          let px = hp.x;
          let py = hp.y;
          for (let j = 0; j < 3; j++) {
            px += Math.cos(a + rand(-0.5, 0.5)) * 12 * foe.s;
            py += Math.sin(a + rand(-0.5, 0.5)) * 12 * foe.s;
            pts.push({ x: px, y: py });
          }
          crack(pts, 'rgba(240,214,154,0.85)', 0.5);
        }
        burst(hp.x, hp.y, 16, ['#f0d69a', '#fff3c4', '#c9a25e'], { speed: [80, 220], r: [1.5, 4], life: [0.25, 0.55], grav: 200 });
        foe.hurt = 0.9;
        arc(hp.x, hp.y, 32 * foe.s, face - 0.85, face + 0.85, '#f4ead8', 5 * foe.s, 0.26, { glow: true });
        if (ev.outcome === 'graze') {
          if (ev.tie) floatOn(foe, '势均力敌', '#fff0be', 16, { dy: -28, serif: true });
          floatOn(foe, '穿隙', '#9be7bf', 17, { dy: -8, serif: true });
          if (ev.grazeGrowth?.attackGain > 0) {
            floatOn(me, `攻击 +${ev.grazeGrowth.attackGain}`, '#ffd79a', 15, { dy: -28, serif: true });
          }
        }
        else floatOn(foe, '格挡 ' + ev.block, '#bcd4e6', 16, { dy: 16, rise: 22, serif: true });
        const eff = ev.effective || 0;
        applyDamage(foe, eff);
        if (foe.hp <= 0) foe.dead = true;
        damageFloat(foe, eff, ev.crit, 'hit');
        if (ev.superEffective) floatOn(foe, '效果超群', '#ffe08a', 19, { delay: 0.08, dy: -22, rise: 30, serif: true });
        shake = Math.max(shake, ev.crit ? 10 : 6);
        sfx(ev.crit ? 'crit' : 'hit');
        await wait(420);
      }
      return;
    }

    if (ev.type === 'skill') {
      me.cast = 1;
      const hp = hitPoint(foe);
      const face = me.dir > 0 ? 0 : Math.PI;

      if (ev.skill === '火球术') {
        sfx('fire');
        const sx = me.x + me.dir * 20 * me.s;
        const sy = me.y - 64 * me.s;
        const tx = hp.x;
        const ty = hp.y;
        let pAcc = 0;
        await tween(340, (p) => {
          const px = lerp(sx, tx, p);
          const py = lerp(sy, ty, p) - Math.sin(p * Math.PI) * 20 * me.s;
          orbs.push({ x: px, y: py, r: 8.5 * me.s, color: '#ff8a3c', t: 0, life: 0.16 });
          pAcc += 1;
          if (pAcc % 2 === 0) {
            emit({ x: px + rand(-3, 3), y: py + rand(-3, 3), vx: rand(-30, 30), vy: rand(-80, 10), r: rand(1.5, 4), color: pick(['#ff7a3c', '#ffb347', '#ffe08a', '#e0492e']), life: rand(0.25, 0.5), grav: -40, add: true, drag: 0.9 });
          }
        });
        if (!ok()) return;
        orbs.push({ x: tx, y: ty, r: 9 * me.s, color: '#ffb347', t: 0, life: 0.16 });
        flash = { a: 0.16, color: '255,150,80' };
        shake = Math.max(shake, 6);
        foe.hurt = 1;
        arc(tx, ty, 34 * foe.s, face - 1.0, face + 1.0, '#ffb347', 6 * foe.s, 0.3, { glow: true, double: true });
        ring(tx, ty, 8 * foe.s, 52 * foe.s, 'rgba(255,150,80,0.8)', 4, 0.4);
        burst(tx, ty, 18, ['#ff7a3c', '#ffb347', '#ffe08a', '#e0492e'], { speed: [70, 230], r: [2, 5.5], life: [0.3, 0.7], grav: 110, add: true, fade: 'all' });
        burst(tx, ty, 8, ['#0c0a08', '#1c1611'], { speed: [40, 120], r: [2.5, 5], life: [0.3, 0.6], grav: 180 });
        applyDamage(foe, ev.damage);
        if (foe.hp <= 0) foe.dead = true;
        damageFloat(foe, ev.damage, !!ev.crit, 'fire');
        if (ev.superEffective) floatOn(foe, '效果超群', '#ffe08a', 19, { delay: 0.1, dy: -22, rise: 30, serif: true });
        await wait(330);
        return;
      }

      if (ev.skill === '雷霆击') {
        sfx('thunder');
        flash = { a: 0.32, color: '255,244,214' };
        shake = Math.max(shake, 11);
        makeBolt(tx, ty, 3);
        await wait(150);
        if (!ok()) return;
        makeBolt(tx, ty, 2);
        flash.a = Math.max(flash.a, 0.2);
        foe.hurt = 1;
        arc(tx, ty, 36 * foe.s, face - 1.05, face + 1.05, '#fff3c4', 5 * foe.s, 0.28, { glow: true });
        ring(tx, ty, 6 * foe.s, 60 * foe.s, 'rgba(255,236,170,0.85)', 4, 0.42);
        burst(tx, ty, 18, ['#fff3c4', '#ffe08a', '#ffd166'], { speed: [80, 240], r: [1.5, 3.5], life: [0.25, 0.55], grav: 120, add: true });
        applyDamage(foe, ev.damage);
        if (foe.hp <= 0) foe.dead = true;
        damageFloat(foe, ev.damage, !!ev.crit, 'hit');
        if (ev.superEffective) floatOn(foe, '效果超群', '#ffe08a', 19, { delay: 0.1, dy: -22, rise: 30, serif: true });
        await wait(330);
        return;
      }

      if (ev.skill === '毁灭斩') {
        sfx('charge');
        tween(320, (p) => { me.lunge = -0.38 * easeOut(p); });
        ring(me.x, me.y, 74 * me.s, 12 * me.s, 'rgba(240,214,154,0.8)', 4, 0.34);
        burst(me.x, me.y - 20 * me.s, 12, ['#f0d69a', '#c2453d', '#ffe9b0'], { speed: [20, 70], r: [1.5, 3], life: [0.25, 0.5], grav: -90, add: true });
        await wait(330);
        if (!ok()) return;
        sfx('ult');
        tween(240, (p) => { me.lunge = Math.sin(p * Math.PI) * 1.25; });
        flash = { a: 0.26, color: '255,210,150' };
        shake = Math.max(shake, 16);
        foe.hurt = 1;
        // 巨型三道墨刃
        arc(tx0(foe), hp.y, 54 * foe.s, face - 1.15, face + 1.15, '#ffe9b0', 9 * foe.s, 0.4, { glow: true });
        arc(tx0(foe), hp.y, 44 * foe.s, face - 1.0, face + 1.0, '#e0492e', 7 * foe.s, 0.36, { glow: true, double: true });
        arc(tx0(foe), hp.y, 64 * foe.s, face - 0.8, face + 0.8, 'rgba(240,214,154,0.75)', 4 * foe.s, 0.46, { glow: true });
        // 屏幕裂纹
        for (let i = 0; i < 4; i++) {
          const pts = [{ x: hp.x, y: hp.y }];
          let px = hp.x;
          let py = hp.y;
          const base = rand(-Math.PI, Math.PI);
          for (let j = 0; j < 4; j++) {
            const a2 = base + rand(-0.45, 0.45);
            px += Math.cos(a2) * rand(26, 44) * foe.s;
            py += Math.sin(a2) * rand(20, 34) * foe.s;
            pts.push({ x: px, y: py });
          }
          crack(pts, 'rgba(255,220,160,0.8)', 0.9);
        }
        burst(hp.x, hp.y, 22, ['#0c0a08', '#1c1611', '#2a2119', '#3a2a1c'], { speed: [70, 260], r: [2.5, 7], life: [0.4, 0.85], grav: 200 });
        burst(hp.x, hp.y, 20, ['#ffe08a', '#ffd166', '#e0492e', '#fff3c4'], { speed: [90, 280], r: [1.5, 4], life: [0.3, 0.65], grav: 140, add: true });
        applyDamage(foe, ev.damage);
        if (foe.hp <= 0) foe.dead = true;
        damageFloat(foe, ev.damage, !!ev.crit, 'hit');
        // 大号主数字
        floatOn(foe, '-' + ev.damage, '#ffd7a8', 34, { delay: 0.04, rise: 42, crit: true, weight: 900, life: 1.15 });
        if (ev.crit) floatOn(foe, '技能暴击', '#ffe08a', 18, { delay: 0.12, dy: -22, rise: 28, serif: true });
        if (ev.superEffective) floatOn(foe, '效果超群', '#ffe08a', 19, { delay: 0.16, dy: -44, rise: 30, serif: true });
        await wait(520);
        return;
      }

      if (ev.skill === '冰爆') {
        sfx('ice');
        foe.blue = 1;
        tint = { a: 0.24, color: '140,215,255' };
        flash = { a: 0.1, color: '180,235,255' };
        shake = Math.max(shake, 4);
        foe.hurt = 0.5;
        const fx0 = foe.x;
        const fy0 = foe.y - 4 * foe.s;
        ring(fx0, fy0 - 40 * foe.s, 8 * foe.s, 56 * foe.s, 'rgba(168,230,255,0.85)', 4, 0.5);
        ring(fx0, fy0, 10 * foe.s, 46 * foe.s, 'rgba(210,245,255,0.7)', 3, 0.42);
        burst(fx0, fy0 - 16 * foe.s, 16, ['#d8f6ff', '#9fe0ff', '#6fc3e8', '#ffffff'], { speed: [60, 190], r: [4, 9], kind: 'shard', life: [0.5, 0.9], grav: 120, drag: 0.9 });
        burst(fx0, fy0 - 30 * foe.s, 14, ['#d8f6ff', '#9fe0ff', '#ffffff'], { speed: [30, 110], r: [1.5, 3.5], life: [0.4, 0.8], grav: -30, add: true, drag: 0.94 });
        arc(hp.x, hp.y, 32 * foe.s, face - 1.0, face + 1.0, '#c9f1ff', 5 * foe.s, 0.3, { glow: true });
        applyDamage(foe, ev.damage);
        if (foe.hp <= 0) foe.dead = true;
        damageFloat(foe, ev.damage, !!ev.crit, 'ice');
        if (ev.superEffective) floatOn(foe, '效果超群', '#ffe08a', 19, { delay: 0.1, dy: -22, rise: 30, serif: true });
        await wait(400);
        return;
      }

      if (ev.skill === '旋风斩') {
        sfx('whirl');
        const hits = 3;
        const base = Math.floor(ev.damage / hits);
        const last = ev.damage - base * (hits - 1);
        let dealt = 0;
        for (let i = 0; i < hits; i++) {
          const dmg = i === hits - 1 ? last : base;
          tween(150, (p) => { me.lunge = Math.sin(p * Math.PI) * 0.75; });
          const cy = me.y - 54 * me.s;
          const cx = me.x + me.dir * 16 * me.s;
          arc(cx, cy, (36 + i * 6) * me.s, -0.9 + i * 0.55, 0.9 + i * 0.55, i % 2 ? '#7fd0a8' : '#e9f8f0', 5.5 * me.s, 0.28, { glow: true });
          arc(me.x + me.dir * 54 * me.s, cy, 30 * me.s, face - 0.9 + i * 0.4, face + 0.9 + i * 0.4, i % 2 ? '#c9a25e' : '#f0d69a', 4 * me.s, 0.26, { glow: true, double: true });
          ring(cx, cy, 12 * me.s, 54 * me.s, 'rgba(127,208,168,0.6)', 3, 0.3);
          burst(hp.x, hp.y - i * 6, 6, ['#7fd0a8', '#d8f3e6', '#e0492e'], { speed: [60, 170], r: [1.5, 3.5], life: [0.2, 0.45], grav: 140, add: true, ang: face, spread: 1.0 });
          foe.hurt = 0.85;
          applyDamage(foe, dmg);
          dealt += dmg;
          if (foe.hp <= 0) foe.dead = true;
          floatOn(foe, '-' + dmg, '#c9f3dd', 20, { dx: (i - 1) * 26, dy: (i - 1) * 10, rise: 30 });
          if (i === 0) { sfx('hit'); shake = Math.max(shake, 7); }
          await wait(135);
          if (!ok()) return;
        }
        if (ev.crit) floatOn(foe, '技能暴击', '#ffe08a', 18, { delay: 0.08, dy: -24, rise: 28, serif: true });
        if (ev.superEffective) floatOn(foe, '效果超群', '#ffe08a', 19, { delay: 0.24, dy: -44, rise: 30, serif: true });
        await wait(180);
        return;
      }

      if (ev.skill === '沐浴神光') {
        sfx('heal');
        const heal = ev.heal ?? 200;
        pillars.push({ x: me.x, w: 70 * me.s, top: 0, bottom: me.y, color: '255,226,156', t: 0, life: 0.8 });
        ring(me.x, me.y, 12 * me.s, 64 * me.s, 'rgba(240,214,154,0.85)', 4, 0.55);
        ring(me.x, me.y, 6 * me.s, 40 * me.s, 'rgba(255,240,200,0.7)', 3, 0.45);
        burst(me.x, me.y - 10 * me.s, 20, ['#ffe08a', '#fff3c4', '#f0d69a', '#9be7bf'], { speed: [20, 70], r: [1.5, 4], life: [0.5, 1.0], grav: -110, add: true, drag: 0.95, spread: Math.PI, ang: -Math.PI / 2 });
        applyHeal(me, heal);
        floatOn(me, '+' + heal, '#a8f0cd', 26, { rise: 40 });
        if (ev.superEffective) floatOn(me, '效果超群', '#ffe08a', 19, { delay: 0.1, dy: -22, rise: 30, serif: true });
        await wait(560);
        return;
      }

      // 未知技能兜底：直接扣血
      applyDamage(foe, ev.damage || 0);
      if (foe.hp <= 0) foe.dead = true;
      if (ev.damage) damageFloat(foe, ev.damage, false, 'hit');
      await wait(320);
      return;
    }

    if (ev.type === 'pray') {
      if (ev.success) {
        sfx('buff');
        me.cast = 1;
        ring(me.x, me.y, 10 * me.s, 60 * me.s, 'rgba(240,214,154,0.8)', 3.5, 0.5);
        burst(me.x, me.y - 12 * me.s, 16, ['#f0d69a', '#ffe9b0', '#fff3c4'], { speed: [20, 60], r: [1.5, 3.5], life: [0.45, 0.95], grav: -100, add: true, drag: 0.95, ang: -Math.PI / 2, spread: Math.PI });
        await wait(170);
        if (!ok()) return;
        if (ev.bonus === 'health') {
          floatOn(me, '+' + (ev.health ?? 150) + ' 命', '#a8f0cd', 20, { dy: -6, rise: 28, serif: true });
        } else {
          floatOn(me, '+' + (ev.attack ?? 10) + ' 攻', '#f0d69a', 20, { dy: -6, rise: 28, serif: true });
        }
        floatOn(me, '+' + (ev.gold || 100) + ' 金', '#ffe08a', 19, { dy: 12, rise: 28, delay: 0.08, serif: true });
        if (ev.superEffective) floatOn(me, '效果超群', '#ffe08a', 19, { delay: 0.16, dy: -24, rise: 30, serif: true });
        await wait(320);
      } else {
        sfx('fail');
        me.hurt = 0.4;
        burst(me.x, me.y - 56 * me.s, 10, ['#5a5044', '#3f382f', '#6b6257'], { speed: [20, 80], r: [3, 6], life: [0.4, 0.75], grav: -50, drag: 0.93 });
        floatOn(me, '祈福被打断', '#b8a892', 17, { serif: true, rise: 24 });
        await wait(380);
      }
      return;
    }

    if (ev.type === 'heal') {
      if (ev.success) {
        sfx('heal');
        me.cast = 1;
        ring(me.x, me.y, 10 * me.s, 56 * me.s, 'rgba(127,208,168,0.8)', 3.5, 0.5);
        burst(me.x, me.y - 14 * me.s, 16, ['#9be7bf', '#7fd0a8', '#d8f6e8'], { speed: [20, 65], r: [1.5, 3.5], life: [0.45, 0.95], grav: -100, add: true, drag: 0.95, ang: -Math.PI / 2, spread: Math.PI });
        const healed = ev.value ?? 250;
        applyHeal(me, healed);
        floatOn(me, '+' + healed, '#a8f0cd', 25, { rise: 38 });
        if (ev.superEffective) floatOn(me, '效果超群', '#ffe08a', 19, { delay: 0.1, dy: -22, rise: 30, serif: true });
        await wait(420);
      } else {
        sfx('fail');
        me.hurt = 0.4;
        burst(me.x, me.y - 56 * me.s, 9, ['#5a5044', '#3f382f', '#6b6257'], { speed: [20, 70], r: [3, 6], life: [0.4, 0.7], grav: -40, drag: 0.93 });
        floatOn(me, '恢复被打断', '#b8a892', 17, { serif: true, rise: 24 });
        await wait(360);
      }
      return;
    }

    if (ev.type === 'block') {
      sfx('stance');
      me.shield = 1;
      const hx = me.x + me.dir * 26 * me.s;
      const hy = me.y - 58 * me.s;
      ring(hx, hy, 8 * me.s, 40 * me.s, 'rgba(188,212,230,0.65)', 3, 0.42);
      floatOn(me, '格挡', '#bcd4e6', 17, { serif: true, rise: 22 });
      await wait(330);
      return;
    }

    await wait(160);
  }

  function tx0(f) {
    return f.x + f.dir * 6 * f.s;
  }

  function makeBolt(tx, ty, count) {
    for (let k = 0; k < count; k++) {
      const x0 = tx + rand(-70, 70);
      const pts = [{ x: x0, y: 0 }];
      const segs = 5;
      for (let i = 1; i < segs; i++) {
        const p = i / segs;
        pts.push({ x: lerp(x0, tx, p) + rand(-16, 16), y: lerp(0, ty, p) + rand(-8, 8) });
      }
      pts.push({ x: tx, y: ty });
      bolt(pts, k === 0 ? '#fff8dc' : '#ffe08a', k === 0 ? 3.5 : 2, k === 0 ? 0.34 : 0.24);
    }
  }

  async function playStamp(finish, token) {
    const table = {
      win: { text: '胜', color: '#b8893c', sfx: 'win' },
      lose: { text: '败', color: '#a83a33', sfx: 'lose' },
      draw: { text: '平', color: '#6f6252', sfx: 'stamp' },
      mutual: { text: '焚', color: '#a83a33', sfx: 'stamp' },
    };
    const cfg = table[finish.outcome] || table.draw;
    sfx('stamp');
    const cx = W / 2;
    const cy = H * 0.4;
    burst(cx, cy, 20, ['#0c0a08', '#1c1611', '#3a2f22'], { speed: [40, 190], r: [3, 9], life: [0.5, 0.9], grav: 140, drag: 0.9 });
    ring(cx, cy, 10, Math.min(W, H) * 0.42, 'rgba(240,214,154,0.55)', 4, 0.5);
    stamp = { text: cfg.text, color: cfg.color, t: 0, life: 1.05 };
    await wait(80);
    if (token === runToken) sfx(cfg.sfx);
    await wait(900);
  }

  // 战斗背景沿用大厅原画，单独构图，保证窄屏上两侧的落脚点可见。
  const valley = new Image();
  valley.src = '/valley.png';
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  function drawBackground(c) {
    c.fillStyle = '#15132f';
    c.fillRect(0, 0, W, H);
    const floor = Math.round(H * 0.79);
    if (valley.naturalWidth) {
      c.imageSmoothingEnabled = false;
      const scale = Math.max(W / 640, floor / 292);
      const x = Math.min(0, Math.max(W - 640 * scale, W / 2 - 343 * scale));
      c.drawImage(valley, x, floor * 0.48 - 132 * scale, 640 * scale, 360 * scale);
    }
    c.fillStyle = '#18102d33';
    c.fillRect(0, 0, W, floor);
    // 城墙上的石砖
    const tile = Math.round(H * 0.065);
    c.fillStyle = '#191633';
    c.fillRect(0, floor, W, H - floor);
    for (let j = 0; j < 4; j++) {
      const y = floor + j * tile;
      for (let i = 0; i < W / (tile * 3) + 1; i++) {
        const x = Math.floor((i * 3 - (j % 2) * 1.5) * tile);
        c.fillStyle = ['#49406d', '#35305a', '#282347', '#1d1a3a'][j];
        c.fillRect(x, y, tile * 3 - 2, tile - 2);
        c.fillStyle = ['#b785a1', '#51406c', '#342c50', '#292342'][j];
        c.fillRect(x, y, tile * 3 - 2, 2);
        c.fillRect(x + (i * 13 + j * 19) % (tile * 2), y + 5, tile / 2, 2);
      }
    }
    if (!reduced.matches) {
      for (let i = 0; i < 24; i++) {
        const progress = (time * 0.07 + i * 0.163) % 1;
        c.fillStyle = 'rgba(255,207,141,' + Math.sin(progress * Math.PI) * 0.82 + ')';
        c.fillRect(Math.floor((i * 0.721 % 1) * W + 9 * Math.sin(i + time)),
          Math.floor(floor * (1 - progress)), 2, 2);
      }
    }
  }

  // ───────────────────────── 绘制：角色 ─────────────────────────

  function roundRect(c, x, y, w, h, r) {
    const rr = Math.min(r, w / 2, h / 2);
    c.beginPath();
    c.moveTo(x + rr, y);
    c.arcTo(x + w, y, x + w, y + h, rr);
    c.arcTo(x + w, y + h, x, y + h, rr);
    c.arcTo(x, y + h, x, y, rr);
    c.arcTo(x, y, x + w, y, rr);
    c.closePath();
  }

  function drawFighters(c) {
    drawFigure(c, F.enemy);
    drawFigure(c, F.self);
    drawNameTag(c, F.enemy);
    drawNameTag(c, F.self);
  }

  function catmull(c, pts, closed) {
    const n = pts.length;
    if (n < 2) return;
    if (closed && n <= 3) {
      c.moveTo(pts[0][0], pts[0][1]);
      for (let i = 1; i < n; i++) c.lineTo(pts[i][0], pts[i][1]);
      c.closePath();
      return;
    }
    c.moveTo(pts[0][0], pts[0][1]);
    const seg = (i) => {
      const p0 = closed ? pts[(i - 1 + n) % n] : pts[Math.max(0, i - 1)];
      const p1 = pts[i];
      const p2 = pts[closed ? (i + 1) % n : i + 1];
      const p3 = closed ? pts[(i + 2) % n] : pts[Math.min(n - 1, i + 2)];
      c.bezierCurveTo(
        p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6,
        p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6,
        p2[0], p2[1]
      );
    };
    if (closed) {
      for (let i = 0; i < n; i++) seg(i);
      c.closePath();
    } else {
      for (let i = 0; i < n - 1; i++) seg(i);
    }
  }

  function softGlow(c, x, y, r, rgb, alpha) {
    if (!(alpha > 0.004) || !(r > 0)) return;
    const g = c.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, 'rgba(' + rgb + ',' + alpha.toFixed(3) + ')');
    g.addColorStop(0.55, 'rgba(' + rgb + ',' + (alpha * 0.36).toFixed(3) + ')');
    g.addColorStop(1, 'rgba(' + rgb + ',0)');
    c.save();
    c.fillStyle = g;
    c.beginPath();
    c.arc(x, y, r, 0, TAU);
    c.fill();
    c.restore();
  }

  // 线性渐变
  function drawFigure(c, f) {
    const { s, dir: d } = f;
    const tx = f.x + d * (f.lunge * 46 + f.deadT * 29) * s;
    const hurt = reduced.matches ? 0 : f.hurt;
    const py = f.y + 3 * s * f.deadT;
    const phase = time + (f.isSelf ? 1.5 : 0);
    c.save();
    c.translate(Math.round(tx + Math.sin(time * 58) * hurt * 3 * s), Math.round(py));
    c.fillStyle = '#0b081d99';
    c.beginPath();
    c.ellipse(0, 0, 48 * s, 6 * s, 0, 0, TAU);
    c.fill();
    if (f.hidden || !f.hero) {
      const bob = reduced.matches ? 0 : Math.sin(time * 2.2) * 2 * s;
      c.save();
      c.translate(0, bob);
      c.fillStyle = 'rgba(18, 17, 43, 0.96)';
      c.strokeStyle = 'rgba(216, 178, 106, 0.38)';
      c.lineWidth = Math.max(1.5, 2.5 * s);
      c.beginPath();
      c.moveTo(-42 * s, 0);
      c.quadraticCurveTo(-52 * s, -62 * s, -27 * s, -112 * s);
      c.quadraticCurveTo(0, -158 * s, 27 * s, -112 * s);
      c.quadraticCurveTo(52 * s, -62 * s, 42 * s, 0);
      c.closePath();
      c.fill();
      c.stroke();
      c.fillStyle = 'rgba(240, 214, 154, 0.72)';
      c.font = '900 ' + Math.round(46 * s) + 'px ' + SERIF;
      c.textAlign = 'center';
      c.textBaseline = 'middle';
      c.fillText('?', 0, -64 * s);
      c.restore();
      c.restore();
      return;
    }
    if (f.deadT > 0) {
      c.rotate(-d * f.deadT * 1.36);
      c.globalAlpha = 1 - f.deadT * 0.4;
    }
    if (hurt > 0) softGlow(c, 0, -95 * s, 80 * s, '255,96,72', 0.47 * hurt);
    c.save();
    // 像素图朝左，水平镜像后保留世界坐标系中的特效方向。
    c.scale(-d * s * 1.68, s * 1.68);
    HBHeroes.draw(c, f.hero, phase, f);
    c.restore();

    c.scale(d * s, s);
    if (f.cast > 0) softGlow(c, 30, -110, 50, '154,214,255', 0.56 * f.cast);


    // 格挡光盾
    if (f.shield > 0) {
      c.save();
      c.globalAlpha *= Math.min(1, f.shield * 1.2);
      c.shadowColor = 'rgba(240,214,154,0.9)';
      c.shadowBlur = 16;
      c.strokeStyle = 'rgba(246,224,170,0.95)';
      c.lineWidth = 5.5;
      c.lineCap = 'round';
      c.beginPath();
      c.arc(16, -74, 52, -1.05, 1.05);
      c.stroke();
      c.shadowBlur = 0;
      c.strokeStyle = 'rgba(255,248,228,0.85)';
      c.lineWidth = 1.8;
      c.beginPath();
      c.arc(16, -74, 44, -0.9, 0.9);
      c.stroke();
      softGlow(c, 26, -74, 36, '240,214,154', 0.22);
      c.restore();
    }

    // 冰封
    if (f.blue > 0) {
      c.save();
      c.globalAlpha *= 0.34 * f.blue;
      c.fillStyle = '#9fe0ff';
      c.beginPath();
      catmull(c, [[-20, -112], [-31, -54], [-40, -2], [0, 2], [40, -2], [31, -54], [20, -112], [0, -122]], true);
      c.fill();
      c.restore();
      c.save();
      c.globalAlpha = Math.min(1, f.blue * 0.85);
      c.strokeStyle = 'rgba(200,240,255,0.8)';
      c.lineWidth = 2;
      c.beginPath();
      c.ellipse(0, -1, 40, 9, 0, 0, TAU);
      c.stroke();
      c.fillStyle = 'rgba(215,246,255,0.8)';
      for (const ic of ICE_SPIKES) {
        c.beginPath();
        c.moveTo(ic[0] - 3.5, 0);
        c.lineTo(ic[0], -ic[1]);
        c.lineTo(ic[0] + 3.5, 0);
        c.closePath();
        c.fill();
      }
      c.restore();
    }

    c.restore();
  }

  // 开发辅助：把 7 个英雄并排画到指定画布上，便于检查造型（正式页面不调用）
  NS._preview = function (cv, isSelf, opts) {
    opts = opts || {};
    const c2 = cv.getContext('2d');
    const w = cv.width;
    const h = cv.height;
    const bg = c2.createLinearGradient(0, 0, 0, h);
    bg.addColorStop(0, '#0c0a08');
    bg.addColorStop(1, '#17130f');
    c2.fillStyle = bg;
    c2.fillRect(0, 0, w, h);
    const names = opts.only ? [opts.only] : ['战士', '圣骑士', '游侠', '法师', '狂战士', '牧师', '刺客'];
    const step = w / names.length;
    const sc = opts.scale || Math.min(h / 260, 2);
    names.forEach((name, i) => {
      const f = {
        isSelf: !!isSelf, hero: name, name: name, skill: '', hp: 1, dead: false,
        x: step * (i + 0.5) + (opts.dx || 0), y: h - (opts.only ? 30 : 24), s: sc, dir: 1, lunge: 0, hurt: 0, shield: 0, cast: 0, blue: 0, deadT: 0,
      };
      drawFigure(c2, f);
      c2.fillStyle = isSelf ? '#f0d69a' : '#f2c3bd';
      c2.font = '600 13px ' + SERIF;
      c2.textAlign = 'center';
      c2.fillText(name, step * (i + 0.5), h - 7);
    });
  };


  function drawNameTag(c, f) {
    const s = f.s;
    const x = clamp(f.x, 62, W - 62);
    const y = f.y + H * 0.083;
    const name = (f.name || '').slice(0, 6);
    const text = (f.isSelf ? '我方 · ' : '对手 · ') + name;
    c.save();
    c.font = '600 ' + clamp(12 * s, 11, 14) + 'px ' + SERIF;
    c.textAlign = 'center';
    c.textBaseline = 'middle';
    c.fillStyle = f.isSelf ? 'rgba(240,214,154,0.9)' : 'rgba(242,195,189,0.9)';
    c.shadowColor = 'rgba(0,0,0,0.9)';
    c.shadowBlur = 4;
    c.fillText(text, x, y, W * 0.41);
    c.restore();
  }

  // ───────────────────────── 绘制：特效层 ─────────────────────────

  function drawPillars(c) {
    for (const p of pillars) {
      const k = clamp(p.t / p.life, 0, 1);
      const a = (1 - k) * (k < 0.15 ? k / 0.15 : 1);
      const w = p.w * (0.55 + 0.45 * easeOut(Math.min(1, k * 1.6)));
      const g = c.createLinearGradient(p.x - w / 2, 0, p.x + w / 2, 0);
      g.addColorStop(0, 'rgba(' + p.color + ',0)');
      g.addColorStop(0.5, 'rgba(' + p.color + ',' + (0.42 * a) + ')');
      g.addColorStop(1, 'rgba(' + p.color + ',0)');
      c.fillStyle = g;
      c.fillRect(p.x - w / 2, p.top, w, p.bottom - p.top);
      c.fillStyle = 'rgba(255,248,230,' + (0.22 * a) + ')';
      c.fillRect(p.x - w * 0.09, p.top, w * 0.18, p.bottom - p.top);
    }
  }

  function drawRings(c) {
    for (const r of rings) {
      const k = clamp(r.t / r.life, 0, 1);
      const rad = lerp(r.r0, r.r1, easeOut(k));
      c.save();
      c.globalAlpha = clamp((1 - k) * 0.95, 0, 1);
      c.strokeStyle = r.color;
      c.lineWidth = Math.max(0.8, r.width * (1 - k * 0.55));
      c.beginPath();
      if (r.r1 < r.r0) {
        c.arc(r.x, r.y, rad, 0, TAU);
      } else {
        c.ellipse(r.x, r.y, rad, rad * 0.82, 0, 0, TAU);
      }
      c.stroke();
      c.restore();
    }
  }

  function drawArcs(c) {
    for (const a of arcs) {
      const k = clamp(a.t / a.life, 0, 1);
      c.save();
      c.globalAlpha = clamp((1 - k) * (a.alpha === undefined ? 1 : a.alpha), 0, 1);
      c.strokeStyle = a.color;
      c.lineCap = 'round';
      if (a.glow) {
        c.shadowColor = a.color;
        c.shadowBlur = 16;
      }
      c.lineWidth = Math.max(1, a.width * (1 - k * 0.45));
      const sweep = (a.end - a.start) * Math.min(1, 0.55 + k * 1.4);
      c.beginPath();
      c.arc(a.x, a.y, a.r, a.start, a.start + sweep);
      c.stroke();
      if (a.double) {
        c.lineWidth = Math.max(1, a.width * 0.32);
        c.beginPath();
        c.arc(a.x, a.y, a.r + a.width * 0.55, a.start + 0.12, a.start + sweep - 0.12);
        c.stroke();
      }
      c.restore();
    }
  }

  function drawBolts(c) {
    for (const b of bolts) {
      const k = clamp(b.t / b.life, 0, 1);
      const flick = 0.65 + 0.35 * Math.sin(time * 70 + b.pts[0].x);
      c.save();
      c.globalAlpha = clamp((1 - k) * flick, 0, 1);
      c.shadowColor = '#ffe9a8';
      c.shadowBlur = 18;
      c.strokeStyle = b.color;
      c.lineJoin = 'round';
      c.lineCap = 'round';
      c.lineWidth = b.width;
      c.beginPath();
      b.pts.forEach((p, i) => (i === 0 ? c.moveTo(p.x, p.y) : c.lineTo(p.x, p.y)));
      c.stroke();
      c.globalAlpha *= 0.4;
      c.lineWidth = b.width * 4;
      c.stroke();
      c.restore();
    }
  }

  function drawCracks(c) {
    for (const k0 of cracks) {
      const k = clamp(k0.t / k0.life, 0, 1);
      c.save();
      c.globalAlpha = clamp((1 - k) * 0.9, 0, 1);
      c.strokeStyle = k0.color;
      c.lineWidth = 1.6;
      c.lineJoin = 'round';
      c.beginPath();
      k0.pts.forEach((p, i) => (i === 0 ? c.moveTo(p.x, p.y) : c.lineTo(p.x, p.y)));
      c.stroke();
      c.restore();
    }
  }

  function drawParticles(c) {
    for (const p of parts) {
      const k = clamp(p.t / p.life, 0, 1);
      let a;
      if (p.fade === 'late') a = k > 0.6 ? (1 - k) / 0.4 : 1;
      else a = 1 - k;
      c.save();
      c.globalAlpha = clamp(a * p.alpha, 0, 1);
      if (p.add) c.globalCompositeOperation = 'lighter';
      c.fillStyle = p.color;
      if (p.kind === 'shard') {
        c.translate(p.x, p.y);
        c.rotate(p.rot);
        const r = p.r;
        c.beginPath();
        c.moveTo(0, -r);
        c.lineTo(r * 0.42, 0);
        c.lineTo(0, r * 1.25);
        c.lineTo(-r * 0.42, 0);
        c.closePath();
        c.fill();
      } else {
        c.beginPath();
        c.arc(p.x, p.y, Math.max(0.3, p.r * (1 - k * 0.65)), 0, TAU);
        c.fill();
      }
      c.restore();
    }
  }

  function drawOrbs(c) {
    for (const o of orbs) {
      const k = clamp(o.t / o.life, 0, 1);
      const r = o.r * (1.15 - k * 0.4);
      c.save();
      c.globalCompositeOperation = 'lighter';
      const g = c.createRadialGradient(o.x, o.y, 0.5, o.x, o.y, r * 2.6);
      g.addColorStop(0, 'rgba(255,245,210,0.95)');
      g.addColorStop(0.35, 'rgba(255,150,70,0.75)');
      g.addColorStop(1, 'rgba(255,90,40,0)');
      c.globalAlpha = 1 - k * 0.5;
      c.fillStyle = g;
      c.beginPath();
      c.arc(o.x, o.y, r * 2.6, 0, TAU);
      c.fill();
      c.restore();
    }
  }

  function drawFloats(c) {
    for (const f of floats) {
      if (f.t < f.delay) continue;
      const p = clamp((f.t - f.delay) / f.life, 0, 1);
      const appear = Math.min(1, p / 0.14);
      const alpha = p > 0.62 ? (1 - p) / 0.38 : 1;
      const scale = 0.55 + 0.45 * easeOut(appear) + (f.crit ? 0.14 * Math.sin(Math.min(1, p * 3.2) * Math.PI) : 0);
      const y = f.y - f.rise * easeOut(p);
      c.save();
      c.globalAlpha = clamp(alpha * appear, 0, 1);
      c.translate(f.x, y);
      c.scale(scale, scale);
      c.font = (f.weight || 800) + ' ' + f.size + 'px ' + (f.serif ? SERIF : SANS);
      c.textAlign = 'center';
      c.textBaseline = 'middle';
      c.lineJoin = 'round';
      c.lineWidth = Math.max(3, f.size * 0.17);
      c.strokeStyle = 'rgba(10,8,6,0.88)';
      c.strokeText(f.text, 0, 0);
      c.fillStyle = f.color;
      c.fillText(f.text, 0, 0);
      c.restore();
    }
  }

  function drawLabels(c) {
    for (const lb of labels) {
      const p = clamp(lb.t / lb.life, 0, 1);
      const a = p < 0.16 ? p / 0.16 : p > 0.78 ? (1 - p) / 0.22 : 1;
      const cx = lb.side === 'self' ? W * 0.72 : W * 0.28;
      const isSelf = lb.side === 'self';
      const y = 12 + (1 - easeOut(Math.min(1, p / 0.2))) * 7;
      c.save();
      c.globalAlpha = clamp(a, 0, 1);
      c.font = '700 ' + Math.max(11, Math.min(13, W / 32)) + 'px ' + SERIF;
      const tw = c.measureText(lb.text).width;
      const bw = Math.min(W * 0.48, tw + 22);
      const bh = 24;
      const bx = clamp(cx - bw / 2, 4, W - bw - 4);
      c.fillStyle = 'rgba(14,11,8,0.84)';
      roundRect(c, bx, y, bw, bh, 12);
      c.fill();
      c.strokeStyle = isSelf ? 'rgba(216,178,106,0.8)' : 'rgba(194,69,61,0.8)';
      c.lineWidth = 1;
      c.stroke();
      c.fillStyle = isSelf ? '#f0d69a' : '#f2c3bd';
      c.textAlign = 'center';
      c.textBaseline = 'middle';
      c.fillText(lb.text, clamp(cx, bx + bw / 2, bx + bw / 2), y + bh / 2 + 0.5);
      c.restore();
    }
  }

  function drawTint(c) {
    if (tint.a <= 0.005) return;
    c.save();
    c.globalAlpha = tint.a;
    c.fillStyle = 'rgb(' + tint.color + ')';
    c.fillRect(0, 0, W, H);
    c.restore();
  }

  function drawFlash(c) {
    if (reduced.matches || flash.a <= 0.005) return;
    c.save();
    c.globalAlpha = Math.min(0.85, flash.a);
    c.fillStyle = 'rgb(' + flash.color + ')';
    c.fillRect(0, 0, W, H);
    c.restore();
  }

  function drawStamp(c) {
    if (!stamp) return;
    const p = clamp(stamp.t / 0.2, 0, 1);
    const alpha = stamp.t > stamp.life - 0.25 ? Math.max(0, (stamp.life - stamp.t) / 0.25) : 1;
    const scale = lerp(1.9, 1, easeOut(p));
    const size = Math.min(W * 0.24, H * 0.42);
    c.save();
    c.globalAlpha = clamp(alpha * p, 0, 1);
    c.translate(W / 2, H * 0.42);
    c.rotate(-0.08);
    c.scale(scale, scale);
    c.shadowColor = 'rgba(0,0,0,0.6)';
    c.shadowBlur = 16;
    c.fillStyle = stamp.color;
    roundRect(c, -size / 2, -size / 2, size, size, size * 0.12);
    c.fill();
    c.shadowBlur = 0;
    c.strokeStyle = 'rgba(20,15,10,0.5)';
    c.lineWidth = Math.max(2, size * 0.04);
    c.stroke();
    c.strokeStyle = 'rgba(247,236,216,0.45)';
    c.lineWidth = Math.max(1, size * 0.018);
    roundRect(c, -size * 0.41, -size * 0.41, size * 0.82, size * 0.82, size * 0.08);
    c.stroke();
    c.fillStyle = '#f9efdc';
    c.font = '700 ' + size * 0.58 + 'px ' + SERIF;
    c.textAlign = 'center';
    c.textBaseline = 'middle';
    c.fillText(stamp.text, 0, size * 0.03);
    c.restore();
  }

  // ───────────────────────── 主循环 ─────────────────────────

  function render() {
    const c = ctx;
    c.setTransform(DPR, 0, 0, DPR, 0, 0);
    c.clearRect(0, 0, W, H);
    c.save();
    if (!reduced.matches && shake > 0.2) c.translate((Math.random() - 0.5) * shake, (Math.random() - 0.5) * shake);
    drawBackground(c);
    drawPillars(c);
    drawRings(c);
    drawFighters(c);
    drawArcs(c);
    drawBolts(c);
    drawCracks(c);
    drawParticles(c);
    drawOrbs(c);
    drawFloats(c);
    c.restore();
    drawTint(c);
    drawFlash(c);
    drawLabels(c);
    drawStamp(c);
  }

  function loop(now) {
    raf = requestAnimationFrame(loop);
    if (!canvas) return;
    const dt = Math.min(0.05, Math.max(0, (now - prevT) / 1000));
    prevT = now;
    if (canvas.offsetParent === null || W === 0 || H === 0) return;
    time += dt;
    update(dt);
    render();
  }
})();
