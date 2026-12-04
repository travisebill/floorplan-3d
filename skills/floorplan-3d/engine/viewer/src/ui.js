import * as THREE from 'three';

const ACCENT = '#c2552d';
const FONT = 'system-ui, -apple-system, "PingFang TC", "Noto Sans TC", "Microsoft JhengHei", sans-serif';

function inside(x, y, poly) {
  let c = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i], [xj, yj] = poly[j];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) c = !c;
  }
  return c;
}

export class UI {
  constructor(house, world, nav, ctx) {
    this.house = house; this.world = world; this.nav = nav; this.ctx = ctx;
    this.mode = 'walk'; this.showDims = true; this.showFixtures = true;
    this.selected = null; this.current = null;
    this.labels = new Map();
    this.blockers = [...house.solids.map((s) => s.rect), ...house.windows.map((w) => w.rect)];
    this.v = new THREE.Vector3();
    this.buildLabels();
    this.buildMinimap();
    this.bind();
    this.refresh();
  }

  // Is the straight line between two plan points free of walls and windows?
  sight(x0, y0, x1, y1) {
    const dx = x1 - x0, dy = y1 - y0;
    for (const r of this.blockers) {
      let t0 = 0, t1 = 1, miss = false;
      for (let k = 0; k < 2; k++) {
        const o = k ? y0 : x0, d = k ? dy : dx, lo = r[k], hi = r[k + 2];
        if (Math.abs(d) < 1e-9) { if (o < lo || o > hi) { miss = true; break; } continue; }
        let a = (lo - o) / d, b = (hi - o) / d;
        if (a > b) { const s = a; a = b; b = s; }
        t0 = Math.max(t0, a);
        t1 = Math.min(t1, b);
      }
      if (!miss && t0 <= t1) return false;
    }
    return true;
  }

  roomAt(x, y) {
    for (const rm of this.house.rooms) for (const p of rm.polys) if (inside(x, y, p)) return rm;
    return null;
  }

  buildLabels() {
    const layer = this.ctx.root.querySelector('#labels');
    for (const rm of this.house.rooms) {
      const d = document.createElement('button');
      d.type = 'button';
      d.className = 'room';
      d.innerHTML = '<b></b><span></span><i></i>';
      d.firstChild.textContent = rm.name;
      d.children[1].textContent = rm.area.toFixed(2) + ' m²';
      d.children[2].textContent = rm.clear[0].toFixed(2) + ' × ' + rm.clear[1].toFixed(2) + ' m';
      d.setAttribute('aria-label', rm.name + '，' + rm.area.toFixed(2) + ' 平方公尺，點擊顯示從大門走過去的路線');
      d.addEventListener('click', () => this.select(this.selected === rm.id ? null : rm.id, true));
      layer.appendChild(d);
      this.labels.set(rm.id, d);
    }
  }

  buildMinimap() {
    const cv = this.ctx.root.querySelector('#minimap');
    this.mm = cv;
    const b = this.house.bbox, pad = 10;
    const size = () => Math.max(120, Math.min(cv.clientWidth || 220, 260));
    this.mmSize = size();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    cv.width = cv.height = Math.round(this.mmSize * dpr);
    this.mmDpr = dpr;
    this.mmS = (this.mmSize - 2 * pad) / Math.max(b[2] - b[0], b[3] - b[1]);
    this.mmOx = pad - b[0] * this.mmS;
    this.mmOy = pad + b[3] * this.mmS;
    const base = document.createElement('canvas');
    base.width = base.height = cv.width;
    const g = base.getContext('2d');
    g.scale(dpr, dpr);
    const P = (x, y) => [x * this.mmS + this.mmOx, -y * this.mmS + this.mmOy];
    const rect = (r, fill) => { g.fillStyle = fill; const [a, c] = P(r[0], r[3]), [e, f] = P(r[2], r[1]); g.fillRect(a, c, e - a, f - c); };
    const fill = { wood: '#f3e7d3', tile: '#e1e9ee' };
    for (const rm of this.house.rooms) { g.fillStyle = fill[rm.floor]; for (const p of rm.polys) { g.beginPath(); p.forEach((q, i) => { const [a, c] = P(q[0], q[1]); if (i) g.lineTo(a, c); else g.moveTo(a, c); }); g.closePath(); g.fill(); } }
    for (const s of this.house.strips) rect(s.rect, fill[s.floor]);
    for (const f of this.house.fixtures) rect(f.rect, '#cfe6cf');
    for (const s of this.house.solids) rect(s.rect, s.kind === 'added' ? '#c0392b' : '#2f2f2f');
    for (const w of this.house.windows) rect(w.rect, '#3b82f6');
    for (const d of this.house.doors) rect(d.rect, '#f59e0b');
    this.mmBase = base;
    this.mmP = P;
    cv.addEventListener('click', (e) => {
      const r = cv.getBoundingClientRect();
      const x = (e.clientX - r.left - this.mmOx) / this.mmS, y = -(e.clientY - r.top - this.mmOy) / this.mmS;
      const rm = this.roomAt(x, y);
      this.select(rm ? rm.id : null, true);
    });
  }

  bind() {
    const q = (s) => this.ctx.root.querySelector(s);
    this.btnMode = q('#btn-mode'); this.btnDims = q('#btn-dims'); this.btnFix = q('#btn-fix'); this.btnClear = q('#btn-clear');
    this.panel = q('#panel'); this.hint = q('#hint');
    this.btnMode.addEventListener('click', () => this.setMode(this.mode === 'walk' ? 'top' : 'walk'));
    this.btnDims.addEventListener('click', () => { this.showDims = !this.showDims; this.refresh(); });
    this.btnFix.addEventListener('click', () => { this.showFixtures = !this.showFixtures; this.world.fixtures.visible = this.showFixtures; this.nav.fixturesOn = this.showFixtures; this.refresh(); });
    this.btnClear.addEventListener('click', () => this.select(null));
    const pad = this.ctx.root.querySelector('#pad');
    if (window.matchMedia('(pointer: coarse)').matches) pad.hidden = false;
    pad.querySelectorAll('button').forEach((b) => {
      const code = b.dataset.key;
      const set = (v) => (e) => { e.preventDefault(); this.nav.key(code, v); };
      b.addEventListener('pointerdown', set(true));
      ['pointerup', 'pointercancel', 'pointerleave'].forEach((n) => b.addEventListener(n, set(false)));
    });
  }

  setMode(m) {
    this.mode = m;
    this.ctx.root.querySelector('#labels').classList.toggle('top', m === 'top');
    this.ctx.scene.background = m === 'top' ? new THREE.Color(0xe9e4dc) : null;
    this.world.ceil.visible = m === 'walk';
    this.world.cap.visible = m === 'top';
    this.world.marker.visible = m === 'top';
    this.nav.enabled = m === 'walk';
    this.refresh();
  }

  select(id, jump) {
    this.selected = id;
    const rm = id ? this.house.rooms.find((r) => r.id === id) : null;
    this.world.setRoute(rm ? this.house.routes[rm.id].path : null);
    this.world.setHighlight(rm);
    if (rm && jump && this.mode === 'walk') { const e = this.house.routes[rm.id].path[this.house.routes[rm.id].path.length - 1]; this.nav.teleport(e[0], e[1]); }
    this.refresh();
  }

  refresh() {
    const rm = this.selected ? this.house.rooms.find((r) => r.id === this.selected) : null;
    for (const [id, d] of this.labels) d.classList.toggle('on', id === this.selected);
    this.btnMode.textContent = this.mode === 'walk' ? '俯視' : '漫步';
    this.btnMode.setAttribute('aria-pressed', String(this.mode === 'top'));
    this.btnDims.textContent = '尺寸：' + (this.showDims ? '開' : '關');
    this.btnDims.setAttribute('aria-pressed', String(this.showDims));
    this.btnFix.textContent = '廚衛：' + (this.showFixtures ? '開' : '關');
    this.btnFix.setAttribute('aria-pressed', String(this.showFixtures));
    this.btnClear.hidden = !rm;
    const here = this.current ? this.house.rooms.find((r) => r.id === this.current) : null;
    let html = '<h1>' + (this.house.meta.name || '空屋') + '｜空屋</h1>';
    if (this.mode === 'top') html += '<p class="sub">俯視圖：點房間看路線</p>';
    else html += '<p class="sub">' + (here ? '你現在在：<b>' + here.name + '</b>' : '用方向鍵走進屋裡') + '</p>';
    if (rm) {
      const rt = this.house.routes[rm.id];
      html += '<div class="card"><b>' + rm.name + '</b><span>' + rm.area.toFixed(2) + ' m²（' + rm.ping.toFixed(2) + ' 坪）</span>' +
        '<span>淨寬 ' + rm.clear[0].toFixed(2) + ' m × 淨深 ' + rm.clear[1].toFixed(2) + ' m</span>' +
        '<span>從大門步行約 ' + rt.length.toFixed(1) + ' m</span></div>';
    }
    this.panel.innerHTML = html;
    this.hint.textContent = window.matchMedia('(pointer: coarse)').matches ? '拖曳畫面環視　右下角方向鍵移動' : '↑↓ 前後　←→ 轉向　滑鼠拖曳環視　A／D 平移　Shift 加速　M 切換俯視';
  }

  update(camera, w, h) {
    const top = this.mode === 'top';
    const cur = top ? null : this.roomAt(this.nav.x, this.nav.y);
    const curId = cur ? cur.id : this.current;
    if (curId !== this.current) { this.current = curId; this.refresh(); }
    const order = this.house.rooms.map((rm) => ({ rm, d: Math.hypot(rm.label[0] - this.nav.x, rm.label[1] - this.nav.y) })).sort((a, b) => a.d - b.d);
    const placed = [];
    for (const { rm, d } of order) {
      const el = this.labels.get(rm.id);
      this.v.set(rm.label[0], top ? 0 : 2.45, -rm.label[1]);
      this.v.project(camera);
      const sx = (this.v.x * 0.5 + 0.5) * w, sy = (-this.v.y * 0.5 + 0.5) * h;
      const inView = this.v.z < 1 && Math.abs(this.v.x) < 1.05 && Math.abs(this.v.y) < 1.05;
      const box = [sx - 60, sy - 25, sx + 60, sy + 25];
      let op = 0;
      if (inView && (top || (d < 9 && this.sight(this.nav.x, this.nav.y, rm.label[0], rm.label[1])))) {
        if (top || !placed.some((b) => b[0] < box[2] && b[2] > box[0] && b[1] < box[3] && b[3] > box[1])) {
          placed.push(box);
          op = top ? 1 : Math.max(0, Math.min(1, (9 - d) / 2.5));
        }
      }
      el.style.opacity = op.toFixed(2);
      el.style.pointerEvents = op > 0.3 ? 'auto' : 'none';
      if (inView) el.style.transform = 'translate(-50%,-50%) translate(' + sx.toFixed(1) + 'px,' + sy.toFixed(1) + 'px)';
      const dm = this.world.dims[rm.id];
      dm.group.visible = this.showDims && (top || rm.id === this.current);
      dm.h1.rotation.y = top ? 0 : this.nav.yaw;          // floor text faces the walker; in the top view it reads north-up
      dm.h2.rotation.y = top ? Math.PI / 2 : this.nav.yaw;
    }
    if (top) { this.world.marker.position.set(this.nav.x, 0.05, -this.nav.y); this.world.marker.rotation.z = this.nav.yaw; }
    this.drawMinimap();
  }

  drawMinimap() {
    const g = this.mm.getContext('2d'), dpr = this.mmDpr, P = this.mmP;
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.clearRect(0, 0, this.mm.width, this.mm.height);
    g.drawImage(this.mmBase, 0, 0);
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    const rm = this.selected ? this.house.rooms.find((r) => r.id === this.selected) : null;
    if (rm) {
      g.fillStyle = 'rgba(194,85,45,0.28)';
      for (const p of rm.polys) { g.beginPath(); p.forEach((q, i) => { const [a, c] = P(q[0], q[1]); if (i) g.lineTo(a, c); else g.moveTo(a, c); }); g.closePath(); g.fill(); }
      const path = this.house.routes[rm.id].path;
      g.strokeStyle = ACCENT; g.lineWidth = 2; g.lineJoin = 'round';
      g.beginPath(); path.forEach((q, i) => { const [a, c] = P(q[0], q[1]); if (i) g.lineTo(a, c); else g.moveTo(a, c); }); g.stroke();
      const e = path[path.length - 1], [ex, ey] = P(e[0], e[1]);
      g.fillStyle = ACCENT; g.beginPath(); g.arc(ex, ey, 3.5, 0, Math.PI * 2); g.fill();
    }
    const [px, py] = P(this.nav.x, this.nav.y);
    g.save();
    g.translate(px, py);
    g.rotate(-this.nav.yaw);
    g.fillStyle = 'rgba(17,24,39,0.18)';
    g.beginPath(); g.moveTo(0, 0); g.arc(0, 0, 22, -Math.PI / 2 - 0.6, -Math.PI / 2 + 0.6); g.closePath(); g.fill();
    g.fillStyle = '#111827';
    g.beginPath(); g.arc(0, 0, 3.6, 0, Math.PI * 2); g.fill();
    g.restore();
  }
}
