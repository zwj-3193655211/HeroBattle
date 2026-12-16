// 128 × 96 的像素图层，每行一个职业，朝左，脚底锚点 (64, 91)。
(() => {
  'use strict';
  const names = ['战士', '圣骑士', '游侠', '法师', '狂战士', '牧师', '刺客'];
  const sheet = new Image();
  sheet.src = '/heroes.png';
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');

  // 分层次序：三帧飘带、下身、后臂、躯干、头部、前臂。
  function draw(c, name, time = 0, pose = {}) {
    const index = names.indexOf(name);
    if (!sheet.naturalWidth || index < 0) return false;
    const { lunge = 0, cast = 0, shield = 0, hurt = 0, deadT = 0 } = pose;
    const frame = reduced.matches || deadT ? 0 : Math.floor(time * 4) % 4;
    const lift = frame === 1 || frame === 2 ? -1 : 0;
    const lean = Math.round(4 * hurt + shield - 6 * lunge);
    const dip = lift + Math.round(3 * shield + 2 * hurt - 3 * cast);
    function part(n, dx = 0, dy = 0, angle = 0, pivot = 48) {
      if (angle) {
        c.save();
        c.translate(pivot, 48);
        c.rotate(angle);
        c.translate(-pivot, -48);
      }
      c.drawImage(sheet, n * 128, index * 96, 128, 96, dx, dy, 128, 96);
      if (angle) c.restore();
    }
    c.save();
    c.imageSmoothingEnabled = false;
    c.translate(-64, -91);
    part([0, 1, 2, 1][frame], lean, dip);
    part(3);
    const raised = name === '狂战士' || name === '圣骑士';
    const swing = (raised ? -0.65 : 0.52) * lunge + 0.26 * cast;
    part(4, lean - Math.round(3 * lunge), dip - Math.round(3 * cast), swing);
    part(5, lean, dip);
    part(6, lean, dip + Math.round(2 * hurt));
    part(7, lean - Math.round(shield * 4), dip, shield * 0.3 - lunge * 0.36, 75);
    c.restore();
    return true;
  }

  function paint(canvas) {
    const c = canvas.getContext('2d');
    c.setTransform(1, 0, 0, 1, canvas.width / 2, canvas.height === 96 ? 91 : 86);
    draw(c, canvas.dataset.sprite);
  }

  function portrait(name, full = false) {
    const canvas = document.createElement('canvas');
    canvas.width = full ? 128 : 54;
    canvas.height = full ? 96 : 54;
    canvas.dataset.sprite = name;
    canvas.setAttribute('aria-hidden', 'true');
    paint(canvas);
    return canvas;
  }
  sheet.addEventListener('load', () => document.querySelectorAll('[data-sprite]').forEach(paint));

  // 大厅只需每秒四帧。离开大厅或切到后台就暂停。
  let timer;
  const preview = document.querySelector('#preview');
  const ctx = preview.getContext('2d');
  let current = names[0];
  function animate() {
    clearTimeout(timer);
    if (document.hidden || !preview.getClientRects().length) return;
    ctx.setTransform(1, 0, 0, 1, 64, 91);
    ctx.clearRect(-64, -91, 128, 96);
    draw(ctx, current, performance.now() / 1000);
    if (!reduced.matches) timer = setTimeout(animate, 250);
  }
  document.addEventListener('visibilitychange', animate);
  reduced.addEventListener('change', animate);
  new ResizeObserver(animate).observe(preview);
  sheet.addEventListener('load', animate);
  window.HBHeroes = {
    names, draw, portrait,
    preview(name) {
      current = name;
      animate();
    },
  };
})();
