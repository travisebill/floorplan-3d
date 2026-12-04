import * as THREE from 'three';
import { buildWorld, loadLightmaps } from './scene.js';
import { Nav } from './nav.js';
import { UI } from './ui.js';

// The unit's data is injected by build_html.py, so this bundle is the same for every unit.
const { house, light, lms } = window.__UNIT;

const params = new URLSearchParams(location.search);
const TEST = params.has('test');
const root = document.getElementById('house');
const canvas = document.getElementById('view');
const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

function fail(msg) {
  const f = document.getElementById('fallback');
  f.hidden = false;
  f.textContent = msg;
}

async function start() {
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: 'high-performance', preserveDrawingBuffer: TEST });
  } catch (e) {
    fail('這個瀏覽器無法啟用 WebGL，無法顯示 3D 空屋。');
    return;
  }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  const TM = { aces: THREE.ACESFilmicToneMapping, agx: THREE.AgXToneMapping, neutral: THREE.NeutralToneMapping };
  renderer.toneMapping = TM[params.get('tm')] || TM.aces;
  renderer.toneMappingExposure = 1.0;
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(72, 1, 0.05, 400);
  camera.rotation.order = 'YXZ';
  const ortho = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.1, 200);
  const lm = await loadLightmaps([lms.wallBase, lms.wallSun, lms.floorBase, lms.floorSun, lms.ceilBase]);
  const world = buildWorld(house, light, { wallBase: lm[0], wallSun: lm[1], floorBase: lm[2], floorSun: lm[3], ceilBase: lm[4] });
  scene.add(world.group);
  const nav = new Nav(house, camera);
  const ui = new UI(house, world, nav, { root, canvas, camera, scene });
  document.getElementById('roomlist').innerHTML = house.rooms.map((r) => '<li>' + r.name + '：' + r.area.toFixed(2) + ' 平方公尺，淨寬 ' + r.clear[0].toFixed(2) + ' 公尺、淨深 ' + r.clear[1].toFixed(2) + ' 公尺</li>').join('');

  let w = 1, h = 1;
  function resize() {
    w = Math.max(1, root.clientWidth);
    h = Math.max(1, root.clientHeight);
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    const b = house.bbox, cx = (b[0] + b[2]) / 2, cy = (b[1] + b[3]) / 2, m = 0.8;
    const half = Math.max((b[3] - b[1] + 2 * m) / 2, (b[2] - b[0] + 2 * m) / 2 / (w / h));
    ortho.left = -half * (w / h); ortho.right = half * (w / h); ortho.top = half; ortho.bottom = -half;
    ortho.position.set(cx, 60, -cy);
    ortho.up.set(0, 0, -1);
    ortho.lookAt(cx, 0, -cy);
    ortho.updateProjectionMatrix();
    for (const m2 of world.lineMats) m2.resolution.set(w, h);
  }
  new ResizeObserver(resize).observe(root);
  resize();

  // ---- input ---------------------------------------------------------------------------
  const MOVE = new Set(['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'KeyW', 'KeyA', 'KeyS', 'KeyD', 'ShiftLeft', 'ShiftRight']);
  root.addEventListener('keydown', (e) => {
    if (e.target instanceof HTMLButtonElement && (e.code === 'Enter' || e.code === 'Space')) return;
    if (MOVE.has(e.code)) { nav.key(e.code, true); e.preventDefault(); return; }
    if (e.repeat) return;
    if (e.code === 'KeyM' || e.code === 'KeyT') { ui.setMode(ui.mode === 'walk' ? 'top' : 'walk'); e.preventDefault(); }
    if (e.code === 'Escape') ui.select(null);
    const n = e.code.startsWith('Digit') ? Number(e.code.slice(5)) : -1;
    if (n >= 0 && house.rooms[n]) ui.select(house.rooms[n].id, true);
  });
  root.addEventListener('keyup', (e) => nav.key(e.code, false));
  root.addEventListener('blur', () => nav.clear());
  let drag = null;
  canvas.addEventListener('pointerdown', (e) => { drag = { x: e.clientX, y: e.clientY, id: e.pointerId }; canvas.setPointerCapture(e.pointerId); root.focus({ preventScroll: true }); });
  canvas.addEventListener('pointermove', (e) => { if (!drag || drag.id !== e.pointerId) return; nav.look(e.clientX - drag.x, e.clientY - drag.y); drag.x = e.clientX; drag.y = e.clientY; });
  const end = (e) => { if (drag && drag.id === e.pointerId) drag = null; };
  canvas.addEventListener('pointerup', end);
  canvas.addEventListener('pointercancel', end);

  function render() {
    const cam = ui.mode === 'top' ? ortho : camera;
    cam.updateMatrixWorld();
    ui.update(cam, w, h);
    renderer.render(scene, cam);
  }
  let last = 0, running = false, visible = true;
  function frame(t) {
    if (!running) return;
    const dt = Math.min(0.05, (t - last) / 1000);
    last = t;
    nav.update(dt);
    render();
    requestAnimationFrame(frame);
  }
  function setRunning(v) {
    if (TEST || v === running) return;
    running = v;
    if (v) { last = performance.now(); requestAnimationFrame(frame); }
  }
  const io = new IntersectionObserver((es) => { visible = es.some((e) => e.isIntersecting); setRunning(visible && !document.hidden); }, { threshold: 0.01 });
  io.observe(root);
  document.addEventListener('visibilitychange', () => setRunning(visible && !document.hidden));
  // URL parameters drive the view, so a screenshot can be reproduced from a link alone.
  if (params.has('mode')) ui.setMode(params.get('mode'));
  if (params.has('select')) ui.select(params.get('select'), false);
  if (params.has('view')) {
    const v = params.get('view').split(',').map(Number);
    nav.teleport(v[0], v[1], v[2]);
    if (v.length > 3) { nav.pitch = v[3]; nav.apply(); }
  }
  if (params.has('exposure')) world.setLight(world.ambient.value, Number(params.get('exposure')));
  if (params.get('dims') === '0') { ui.showDims = false; ui.refresh(); }
  if (params.get('fix') === '0') { ui.showFixtures = false; world.fixtures.visible = false; nav.fixturesOn = false; ui.refresh(); }
  setRunning(true);
  if (TEST) render();
  document.getElementById('loading').hidden = true;

  window.__house = {
    house, light, nav, ui, world, renderer, scene, camera, ortho, reduced,
    render,
    setMode: (m) => ui.setMode(m),
    view: (x, y, yaw, pitch) => { nav.teleport(x, y, yaw); if (pitch !== undefined) { nav.pitch = pitch; nav.apply(); } },
    select: (id) => ui.select(id, false),
    exposure: (v) => world.setLight(world.ambient.value, v),
    setLight: (amb, exp) => world.setLight(amb, exp),
    tm: (name) => { renderer.toneMapping = TM[name] || TM.aces; },
    info: () => ({ w, h, mode: ui.mode, room: ui.current, x: nav.x, y: nav.y, yaw: nav.yaw, calls: renderer.info.render.calls, tris: renderer.info.render.triangles }),
  };
  if (params.has('selftest')) import('./selftest.js').then((m) => m.runSelfTest({ renderer, scene, camera, ortho, world, nav, ui, house, render, root, only: params.get('selftest') }));
}

start().catch((e) => { console.error(e); fail('載入 3D 空屋時發生錯誤：' + (e && e.message ? e.message : e)); });
