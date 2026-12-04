import * as THREE from 'three';

// In-page verification, run with ?selftest=1. Results are written to <pre id="report"> and window.__report.
function lum(b) {
  const n = b.length / 4, o = new Float32Array(n);
  for (let i = 0; i < n; i++) o[i] = (0.2126 * b[4 * i] + 0.7152 * b[4 * i + 1] + 0.0722 * b[4 * i + 2]) / 255;
  return o;
}

function stat(a, b) {
  let s = 0, mx = 0, over = 0;
  const d = new Float32Array(a.length);
  for (let i = 0; i < a.length; i++) {
    const e = Math.abs(a[i] - b[i]);
    d[i] = e;
    s += e;
    if (e > mx) mx = e;
    if (e > 0.06) over++;
  }
  d.sort();
  return { mean: s / a.length, p99: d[Math.floor(d.length * 0.99)], max: mx, over6pct: over / a.length };
}

export async function runSelfTest(ctx) {
  const { renderer, scene, camera, ortho, world, nav, ui, house, render, root } = ctx;
  const gl = renderer.getContext();
  const W = renderer.domElement.width, H = renderer.domElement.height;
  const read = () => { const b = new Uint8Array(W * H * 4); gl.readPixels(0, 0, W, H, gl.RGBA, gl.UNSIGNED_BYTE, b); return b; };
  const draw = () => { render(); return read(); };
  const ext = gl.getExtension('WEBGL_debug_renderer_info');
  const report = { canvas: [W, H], pixelRatio: renderer.getPixelRatio(), gpu: ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : 'unknown', exposure: world.exposure.value };
  ui.setMode('walk');
  report.externalRequests = performance.getEntriesByType('resource').map((e) => e.name).filter((n) => !n.startsWith('data:') && !n.startsWith('blob:'));

  // 1) determinism: the same view must give byte-identical pixels, also after rendering something else
  const views = { entrance: [2.18, 9.9, Math.PI], hall: [1.49, 5.2, Math.PI], living: [1.49, 1.6, 0.3] };
  report.determinism = {};
  for (const [name, v] of Object.entries(views)) {
    nav.teleport(v[0], v[1], v[2]);
    const a = draw();
    nav.teleport(4.6, 2.0, 1.0);
    draw();
    nav.teleport(v[0], v[1], v[2]);
    const b = draw();
    let diff = 0;
    for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) diff++;
    report.determinism[name] = { differingBytes: diff };
  }

  // exposure of a typical interior frame: share of pixels that are clipped or nearly black
  nav.teleport(1.49, 5.2, Math.PI);
  {
    const a = lum(draw());
    let dark = 0, blown = 0, s = 0;
    for (let i = 0; i < a.length; i++) { s += a[i]; if (a[i] < 0.05) dark++; if (a[i] > 0.97) blown++; }
    report.frame = { meanLuminance: s / a.length, darkShare: dark / a.length, blownShare: blown / a.length };
  }

  if (ctx.only === 'frame') { window.__report = report; return report; }   // exposure comparisons only need the frame statistics

  // 2) frame time with the GPU forced to finish
  nav.teleport(1.49, 5.2, Math.PI);
  const t0 = performance.now();
  for (let i = 0; i < 60; i++) { render(); gl.finish(); }
  report.frameMs = (performance.now() - t0) / 60;

  // 3) shimmer: compare the normal render with a 4x4 supersampled reference while the camera moves
  const S = 4;
  if (gl.getExtension('EXT_color_buffer_float') || gl.getExtension('EXT_color_buffer_half_float')) {
    const rt = new THREE.WebGLRenderTarget(W * S, H * S, { type: THREE.HalfFloatType, minFilter: THREE.LinearMipmapLinearFilter, magFilter: THREE.LinearFilter, generateMipmaps: true, depthBuffer: true });
    const post = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), new THREE.ShaderMaterial({
      uniforms: { tScene: { value: rt.texture } }, depthTest: false, depthWrite: false,
      vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }',
      fragmentShader: 'uniform sampler2D tScene; varying vec2 vUv; void main(){ gl_FragColor = vec4(textureLod(tScene, vUv, 2.0).rgb, 1.0);\n#include <tonemapping_fragment>\n#include <colorspace_fragment>\n}',
    }));
    const ps = new THREE.Scene();
    ps.add(post);
    const pc = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);
    const ref = () => { renderer.setRenderTarget(rt); renderer.render(scene, camera); renderer.setRenderTarget(null); renderer.render(ps, pc); return lum(read()); };
    const paths = { hallSouth: { from: [1.49, 5.4, Math.PI], step: [0, -0.04] }, livingSouth: { from: [1.49, 2.8, Math.PI], step: [0, -0.04] }, livingEast: { from: [0.6, 1.2, 0.4], step: [0.04, 0] } };
    report.shimmer = {};
    for (const [name, p] of Object.entries(paths)) {
      const N = 12, sp = [], ex = [];
      let p1 = null, pr = null;
      for (let k = 0; k < N; k++) {
        nav.teleport(p.from[0] + p.step[0] * k, p.from[1] + p.step[1] * k, p.from[2]);
        const a = lum(draw()), r = ref();
        sp.push(stat(a, r));
        if (p1) ex.push({ d1: stat(a, p1).mean, dr: stat(r, pr).mean });
        p1 = a; pr = r;
      }
      const mean = (f) => ex.reduce((s, x) => s + f(x), 0) / ex.length;
      report.shimmer[name] = {
        spatialMeanMax: Math.max(...sp.map((s) => s.mean)), spatialP99Max: Math.max(...sp.map((s) => s.p99)), spatialOver6pctMax: Math.max(...sp.map((s) => s.over6pct)),
        temporalMean: mean((x) => x.d1), temporalRefMean: mean((x) => x.dr), temporalExcessMax: Math.max(...ex.map((x) => x.d1 - x.dr)),
      };
    }
    rt.dispose();
  } else {
    report.shimmer = 'skipped: no float render target';
  }

  // 4) top view: the rendered wall footprint against the source rectangles. Only the wall caps stay
  // in the frame, so a dim floor or the vertical wall faces can never be mistaken for a wall when the
  // fill light changes.
  ui.setMode('top');
  for (const rm of house.rooms) world.dims[rm.id].group.visible = false;
  world.route.visible = world.endMark.visible = world.highlight.visible = world.marker.visible = false;
  world.ceil.visible = world.fixtures.visible = world.frames.visible = world.walls.visible = false;
  for (const m of world.floors) m.visible = false;
  render();
  const top = lum(read());
  const cv = document.createElement('canvas');
  cv.width = W; cv.height = H;
  const g = cv.getContext('2d');
  g.fillStyle = '#000'; g.fillRect(0, 0, W, H);
  g.fillStyle = '#fff';
  const v = new THREE.Vector3();
  const P = (x, y) => { v.set(x, house.ceiling, -y).project(ortho); return [(v.x * 0.5 + 0.5) * W, (-v.y * 0.5 + 0.5) * H]; };
  for (const s of [...house.solids, ...house.windows, ...house.doors]) { const r = s.rect, a = P(r[0], r[3]), b = P(r[2], r[1]); g.fillRect(a[0], a[1], b[0] - a[0], b[1] - a[1]); }
  const exp = g.getImageData(0, 0, W, H).data;
  const Rn = new Uint8Array(W * H), En = new Uint8Array(W * H);   // rendered / expected, in image rows
  let inter = 0, uni = 0, lit = 0;
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const m = top[(H - 1 - y) * W + x] < 0.5 ? 1 : 0;   // readPixels rows run bottom-up; caps are ~0.24, the page background ~0.89
      const e = exp[4 * (y * W + x)] > 127 ? 1 : 0;
      Rn[y * W + x] = m; En[y * W + x] = e;
      inter += m & e; uni += m | e; lit += m;
    }
  }
  // The raw IoU is capped by the +-0.5 px edge rasterisation of both masks on a ~10,000 px boundary,
  // so also shrink each mask by 2 px and report how much of it the other one covers: the geometry is
  // right when both coverages are ~1.
  const shrink = (A) => {
    const o = new Uint8Array(W * H);
    for (let y = 2; y < H - 2; y++) for (let x = 2; x < W - 2; x++) {
      let s = 0;
      for (let dy = -2; dy <= 2; dy++) for (let dx = -2; dx <= 2; dx++) s += A[(y + dy) * W + x + dx];
      if (s === 25) o[y * W + x] = 1;
    }
    return o;
  };
  const cover = (A, B) => { const a = shrink(A); let n = 0, c = 0; for (let i = 0; i < a.length; i++) if (a[i]) { n++; c += B[i]; } return n ? c / n : 0; };
  report.topView = { wallPixels: lit, iou: inter / uni, expectedCovered: cover(En, Rn), renderedCovered: cover(Rn, En) };
  world.ceil.visible = world.fixtures.visible = world.frames.visible = world.walls.visible = true;
  for (const m of world.floors) m.visible = true;
  ui.setMode('walk');

  const pre = document.createElement('pre');
  pre.id = 'report';
  pre.textContent = JSON.stringify(report, null, 1);
  pre.style.cssText = 'position:absolute;left:14px;top:96px;max-width:72%;white-space:pre-wrap;font:12px ui-monospace,monospace;background:rgba(255,255,255,.93);padding:10px;border-radius:8px;z-index:9';
  root.appendChild(pre);
  window.__report = report;
  return report;
}
