import * as THREE from 'three';
import { LineSegments2 } from 'three/addons/lines/LineSegments2.js';
import { LineSegmentsGeometry } from 'three/addons/lines/LineSegmentsGeometry.js';
import { LineMaterial } from 'three/addons/lines/LineMaterial.js';
import { woodTexture, tileTexture } from './textures.js';

// Plan coordinates are (x east, y north, z up); three.js uses (x, z, -y).
const LM_VERT = /* glsl */`
attribute vec2 lmuv;
varying vec2 vUv;
varying vec2 vUv2;
void main() {
  vUv = uv;
  vUv2 = lmuv;
  gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
}`;

const LM_FRAG = /* glsl */`
uniform sampler2D map;
uniform sampler2D lmBase;
uniform sampler2D lmSun;
uniform float useMap;
uniform float baseMax;
uniform float sunE;
uniform vec3 sunColor;
uniform vec3 tint;
uniform float exposure;
uniform float ambient;
varying vec2 vUv;
varying vec2 vUv2;
void main() {
  vec3 albedo = tint * mix(vec3(1.0), texture2D(map, vUv).rgb, useMap);
  vec3 b = texture2D(lmBase, vUv2).rgb;
  b = b * b * baseMax + ambient;              // stored as sqrt(E / baseMax); ambient keeps windowless rooms readable
  float s = texture2D(lmSun, vUv2).r;        // direct sun as a fraction of sunE
  vec3 col = albedo * (b + s * sunE * sunColor) * exposure;
  gl_FragColor = vec4(col, 1.0);
  #include <tonemapping_fragment>
  #include <colorspace_fragment>
}`;

export function loadLightmaps(urls) {
  const loader = new THREE.TextureLoader();
  return Promise.all(urls.map((u) => new Promise((res, rej) => loader.load(u, (t) => {
    t.colorSpace = THREE.NoColorSpace;
    t.minFilter = THREE.LinearFilter;
    t.magFilter = THREE.LinearFilter;
    t.generateMipmaps = false;
    t.needsUpdate = true;
    res(t);
  }, undefined, rej))));
}

function geom(a) {
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(a.pos, 3));
  g.setAttribute('normal', new THREE.Float32BufferAttribute(a.nor, 3));
  if (a.uv && a.uv.length) g.setAttribute('uv', new THREE.Float32BufferAttribute(a.uv, 2));   // an empty attribute makes the draw call fail
  if (a.lmuv && a.lmuv.length) g.setAttribute('lmuv', new THREE.Float32BufferAttribute(a.lmuv, 2));
  g.setIndex(a.idx);
  g.computeBoundingSphere();
  return g;
}

function addPoly(a, poly, y, up, uvFn, lmFn) {
  const tris = THREE.ShapeUtils.triangulateShape(poly.map((p) => new THREE.Vector2(p[0], p[1])), []);
  const base = a.pos.length / 3;
  for (const p of poly) {
    a.pos.push(p[0], y, -p[1]);
    a.nor.push(0, up ? 1 : -1, 0);
    if (uvFn) a.uv.push(...uvFn(p[0], p[1]));
    a.lmuv.push(...lmFn(p[0], p[1]));
  }
  for (const [i, j, k] of tris) {
    const A = poly[i], B = poly[j], C = poly[k];
    const ccw = (B[0] - A[0]) * (C[1] - A[1]) - (C[0] - A[0]) * (B[1] - A[1]) > 0;
    if (ccw === up) a.idx.push(base + i, base + j, base + k);
    else a.idx.push(base + i, base + k, base + j);
  }
}

function addRect(a, r, y, up, uvFn, lmFn) {
  const pts = [[r[0], r[1]], [r[2], r[1]], [r[2], r[3]], [r[0], r[3]]];
  const base = a.pos.length / 3;
  for (const p of pts) {
    a.pos.push(p[0], y, -p[1]);
    a.nor.push(0, up ? 1 : -1, 0);
    if (uvFn) a.uv.push(...uvFn(p[0], p[1]));
    a.lmuv.push(...lmFn(p[0], p[1]));
  }
  if (up) a.idx.push(base, base + 1, base + 2, base, base + 2, base + 3);
  else a.idx.push(base, base + 2, base + 1, base, base + 3, base + 2);
}

function textPlane(text, wM, hM, color) {
  const c = document.createElement('canvas');
  c.width = 256;
  c.height = 64;
  const g = c.getContext('2d');
  g.font = '600 38px system-ui, -apple-system, "PingFang TC", "Noto Sans TC", "Microsoft JhengHei", sans-serif';
  g.textAlign = 'center';
  g.textBaseline = 'middle';
  g.fillStyle = color;
  g.fillText(text, 128, 34);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 4;
  const m = new THREE.Mesh(new THREE.PlaneGeometry(wM, hM), new THREE.MeshBasicMaterial({ map: t, transparent: true, depthWrite: false, toneMapped: false }));
  m.rotation.x = -Math.PI / 2;
  return m;
}

export function buildWorld(house, light, lm) {
  // A uniform fill keeps the windowless rooms readable: their baked light is 50-100x lower than the
  // living room's. Both numbers come from the unit spec when it sets them; otherwise the exposure
  // puts the median floor on a mid-tone.
  const display = (house.meta && house.meta.display) || {};
  const FILL = typeof display.fill === 'number' ? display.fill : 0.018;
  const world = { group: new THREE.Group(), dims: {}, lineMats: [], exposure: { value: typeof display.exposure === 'number' ? display.exposure : 0.25 / ((light.floorMedian + FILL) * 0.5) } };
  const ambient = FILL;
  const common = { baseMax: { value: light.baseMax }, sunE: { value: light.sunE }, sunColor: { value: new THREE.Vector3(...light.sunColor) }, exposure: world.exposure, ambient: { value: ambient } };
  world.ambient = common.ambient;
  const black = new THREE.DataTexture(new Uint8Array([0, 0, 0, 255]), 1, 1);
  black.needsUpdate = true;
  const lmMat = (map, base, sun, tint) => new THREE.ShaderMaterial({
    uniforms: { map: { value: map }, useMap: { value: map ? 1 : 0 }, lmBase: { value: base }, lmSun: { value: sun }, tint: { value: new THREE.Color().setRGB(...tint) }, ...common },
    vertexShader: LM_VERT,
    fragmentShader: LM_FRAG,
  });
  // frames and fixtures are flat-coloured, so they follow the same light scale as the lightmapped surfaces
  const shaded = [];
  const shade = (base, sun, alb, k = 1) => {
    const m = new THREE.MeshBasicMaterial();
    shaded.push({ m, base, sun, alb, k });
    return m;
  };
  const applyShade = () => {
    for (const s of shaded) {
      const c = s.base.map((v, i) => (v / 255) * (v / 255) * light.baseMax + common.ambient.value + s.sun * light.sunE * light.sunColor[i]);
      s.m.color.setRGB(s.alb[0] * c[0] * world.exposure.value * s.k, s.alb[1] * c[1] * world.exposure.value * s.k, s.alb[2] * c[2] * world.exposure.value * s.k);
    }
  };
  world.setLight = (amb, exp) => { common.ambient.value = amb; world.exposure.value = exp; applyShade(); };

  // ---- floors and ceilings -------------------------------------------------------------
  const wood = woodTexture(), tile = tileTexture();
  const fm = house.lm.floor, cm = house.lm.ceil;
  const uvW = (x, y) => [x / wood.sizeM, y / wood.sizeM], uvT = (x, y) => [x / tile.sizeM, y / tile.sizeM];
  const lmF = (x, y) => [(x - fm.x0) / fm.w, (y - fm.y0) / fm.h], lmC = (x, y) => [(x - cm.x0) / cm.w, (y - cm.y0) / cm.h];
  const acc = () => ({ pos: [], nor: [], uv: [], lmuv: [], idx: [] });
  const fl = { wood: acc(), tile: acc() }, ce = acc();
  for (const rm of house.rooms) {
    for (const poly of rm.polys) {
      addPoly(fl[rm.floor], poly, 0, true, rm.floor === 'wood' ? uvW : uvT, lmF);
      addPoly(ce, poly, house.ceiling, false, null, lmC);
    }
  }
  for (const s of house.strips) {
    addRect(fl[s.floor], s.rect, 0, true, s.floor === 'wood' ? uvW : uvT, lmF);
    if (s.ceil) addRect(ce, s.rect, house.ceiling, false, null, lmC);
  }
  const floorMeshes = [
    new THREE.Mesh(geom(fl.wood), lmMat(wood.tex, lm.floorBase, lm.floorSun, [1, 1, 1])),
    new THREE.Mesh(geom(fl.tile), lmMat(tile.tex, lm.floorBase, lm.floorSun, [1, 1, 1])),
  ];
  world.ceil = new THREE.Mesh(geom(ce), lmMat(null, lm.ceilBase, black, [0.88, 0.88, 0.87]));
  world.floors = floorMeshes;
  world.group.add(...floorMeshes, world.ceil);

  // ---- walls and opening reveals (baked quads) --------------------------------------------
  const wa = { pos: [], nor: [], lmuv: [], idx: [] };
  house.quads.forEach((q, i) => {
    const [ox, oy, oz] = q.o, [ux, uy, uz] = q.u, [vx, vy, vz] = q.v, lu = q.lu, lv = q.lv;
    const c = [[ox, oy, oz], [ox + ux * lu, oy + uy * lu, oz + uz * lu], [ox + ux * lu + vx * lv, oy + uy * lu + vy * lv, oz + uz * lu + vz * lv], [ox + vx * lv, oy + vy * lv, oz + vz * lv]];
    for (let k = 0; k < 4; k++) {
      wa.pos.push(c[k][0], c[k][2], -c[k][1]);
      wa.nor.push(q.n[0], q.n[2], -q.n[1]);
      wa.lmuv.push(q.uv[2 * k], q.uv[2 * k + 1]);
    }
    const b = i * 4;
    wa.idx.push(b, b + 1, b + 2, b, b + 2, b + 3);
  });
  world.walls = new THREE.Mesh(geom(wa), lmMat(null, lm.wallBase, lm.wallSun, [0.86, 0.86, 0.84]));
  world.group.add(world.walls);

  // ---- wall caps, only shown in the top view ----------------------------------------------
  const outer = house.cap.outer.map((p) => new THREE.Vector2(p[0], p[1]));
  const holes = house.cap.holes.map((h) => h.map((p) => new THREE.Vector2(p[0], p[1])));
  const capTris = THREE.ShapeUtils.triangulateShape(outer, holes);
  const capPts = house.cap.outer.concat(...house.cap.holes);
  const ca = { pos: [], nor: [], idx: [] };
  capPts.forEach((p) => { ca.pos.push(p[0], house.ceiling + 0.004, -p[1]); ca.nor.push(0, 1, 0); });
  for (const [i, j, k] of capTris) ca.idx.push(i, j, k);
  world.cap = new THREE.Mesh(geom(ca), new THREE.MeshBasicMaterial({ color: 0x33363a, side: THREE.DoubleSide }));
  world.cap.visible = false;
  world.group.add(world.cap);

  // ---- frames, glass, fixtures ---------------------------------------------------------------
  const box = (x0, y0, z0, x1, y1, z1, mat) => {
    const m = new THREE.Mesh(new THREE.BoxGeometry(x1 - x0, z1 - z0, y1 - y0), mat);
    m.position.set((x0 + x1) / 2, (z0 + z1) / 2, -(y0 + y1) / 2);
    return m;
  };
  const frameAlb = [0.9, 0.9, 0.88], glassMat = new THREE.MeshBasicMaterial({ color: 0xd6e9f7, transparent: true, opacity: 0.14, depthWrite: false, side: THREE.DoubleSide });
  world.frames = new THREE.Group();
  for (const o of [...house.windows, ...house.doors]) {
    const [x0, y0, x1, y1] = o.rect, z0 = o.z0, z1 = o.z1, t = 0.045, d = 0.07;
    const pr = light.openings[o.id], mat = shade(pr.base, pr.sun, frameAlb);
    const along = o.axis === 'x';
    const a0 = along ? x0 : y0, a1 = along ? x1 : y1, c0 = along ? y0 : x0, c1 = along ? y1 : x1, cm = (c0 + c1) / 2;
    const bx = (a, b, c, e, zz0, zz1) => (along ? box(a, cm - d / 2, zz0, b, cm + d / 2, zz1, mat) : box(cm - d / 2, a, zz0, cm + d / 2, b, zz1, mat));
    const parts = [bx(a0, a1, 0, 0, z1 - t, z1)];
    if (z0 > 0) parts.push(bx(a0, a1, 0, 0, z0, z0 + t));
    parts.push(bx(a0, a0 + t, 0, 0, z0, z1), bx(a1 - t, a1, 0, 0, z0, z1));
    if (z0 > 0) {
      const L = a1 - a0, n = L > 1.6 ? 2 : L > 1.0 ? 1 : 0;
      for (let k = 1; k <= n; k++) { const m = a0 + (L * k) / (n + 1); parts.push(bx(m - 0.02, m + 0.02, 0, 0, z0 + t, z1 - t)); }
      parts.push(along ? box(a0 + t, cm - 0.004, z0 + t, a1 - t, cm + 0.004, z1 - t, glassMat) : box(cm - 0.004, a0 + t, z0 + t, cm + 0.004, a1 - t, z1 - t, glassMat));
    }
    world.frames.add(...parts);
  }
  world.group.add(world.frames);
  world.fixtures = new THREE.Group();
  for (const f of house.fixtures) {
    const [x0, y0, x1, y1] = f.rect, pr = light.fixtures[f.id], alb = [0.93, 0.93, 0.92];
    const mats = [shade(pr.sides[1], pr.sunSides[1], alb), shade(pr.sides[0], pr.sunSides[0], alb), shade(pr.top, pr.sunTop, alb), shade(pr.top, 0, alb, 0.4), shade(pr.sides[2], pr.sunSides[2], alb), shade(pr.sides[3], pr.sunSides[3], alb)];
    world.fixtures.add(box(x0, y0, 0, x1, y1, f.h, mats));
  }
  world.group.add(world.fixtures);

  // ---- clear-size dimensions on the floor of every room -----------------------------------------
  const yy = 0.016, off = 0.18, tick = 0.07;
  for (const rm of house.rooms) {
    const [cx, cy] = rm.label, [cw, cd] = rm.clear;
    const x0 = cx - cw / 2, x1 = cx + cw / 2, y0 = cy - cd / 2, y1 = cy + cd / 2;
    const seg = [x0, yy, -(y0 + off), x1, yy, -(y0 + off), x0, yy, -(y0 + off - tick), x0, yy, -(y0 + off + tick), x1, yy, -(y0 + off - tick), x1, yy, -(y0 + off + tick),
      x0 + off, yy, -y0, x0 + off, yy, -y1, x0 + off - tick, yy, -y0, x0 + off + tick, yy, -y0, x0 + off - tick, yy, -y1, x0 + off + tick, yy, -y1];
    const lg = new LineSegmentsGeometry();
    lg.setPositions(seg);
    const lm = new LineMaterial({ color: 0x1e40af, linewidth: 2 });
    world.lineMats.push(lm);
    const h1 = new THREE.Group(), h2 = new THREE.Group();
    h1.add(textPlane(cw.toFixed(2) + ' m', 0.5, 0.125, '#1e40af'));
    h1.position.set(cx, yy, -(y0 + off + 0.11));
    h2.add(textPlane(cd.toFixed(2) + ' m', 0.5, 0.125, '#1e40af'));
    h2.position.set(x0 + off + 0.11, yy, -cy);
    const grp = new THREE.Group();
    grp.add(new LineSegments2(lg, lm), h1, h2);
    grp.visible = false;
    world.dims[rm.id] = { group: grp, h1, h2 };
    world.group.add(grp);
  }

  // ---- route and selection overlays ---------------------------------------------------------------
  const accent = 0xc2552d;
  world.routeMat = new LineMaterial({ color: accent, linewidth: 5 });
  world.lineMats.push(world.routeMat);
  world.route = new LineSegments2(new LineSegmentsGeometry(), world.routeMat);
  world.route.visible = false;
  world.endMark = new THREE.Mesh(new THREE.CircleGeometry(0.13, 28), new THREE.MeshBasicMaterial({ color: accent, toneMapped: false }));
  world.endMark.rotation.x = -Math.PI / 2;
  world.endMark.visible = false;
  world.group.add(world.route, world.endMark);
  world.setRoute = (path) => {
    if (!path) { world.route.visible = false; world.endMark.visible = false; return; }
    const seg = [];
    for (let i = 0; i + 1 < path.length; i++) seg.push(path[i][0], 0.03, -path[i][1], path[i + 1][0], 0.03, -path[i + 1][1]);
    world.route.geometry.dispose();
    world.route.geometry = new LineSegmentsGeometry();
    world.route.geometry.setPositions(seg);
    const e = path[path.length - 1];
    world.endMark.position.set(e[0], 0.031, -e[1]);
    world.route.visible = world.endMark.visible = true;
  };
  const hl = { pos: [], nor: [], lmuv: [], idx: [] };
  world.setHighlight = (rm) => {
    hl.pos.length = hl.nor.length = hl.idx.length = 0;
    if (rm) for (const poly of rm.polys) addPoly(hl, poly, 0.012, true, null, () => [0, 0]);
    world.highlight.geometry.dispose();
    world.highlight.geometry = geom({ pos: hl.pos, nor: hl.nor, idx: hl.idx });
    world.highlight.visible = !!rm;
  };
  world.highlight = new THREE.Mesh(new THREE.BufferGeometry(), new THREE.MeshBasicMaterial({ color: accent, transparent: true, opacity: 0.2, depthWrite: false, toneMapped: false }));
  world.highlight.visible = false;
  world.group.add(world.highlight);

  // ---- marker for the top view, sky and distant ground -----------------------------------------------
  const shape = new THREE.Shape();
  shape.moveTo(0, 0.32); shape.lineTo(0.2, -0.2); shape.lineTo(0, -0.08); shape.lineTo(-0.2, -0.2); shape.closePath();
  world.marker = new THREE.Mesh(new THREE.ShapeGeometry(shape), new THREE.MeshBasicMaterial({ color: 0x111827, side: THREE.DoubleSide, toneMapped: false }));
  world.marker.rotation.x = -Math.PI / 2;
  world.marker.visible = false;
  world.group.add(world.marker);
  const sky = new THREE.Mesh(new THREE.SphereGeometry(150, 32, 16), new THREE.ShaderMaterial({
    side: THREE.BackSide, depthWrite: false,
    vertexShader: 'varying vec3 vDir; void main(){ vDir = normalize(position); gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
    fragmentShader: 'varying vec3 vDir; void main(){ float k = pow(clamp(vDir.y, 0.0, 1.0), 0.35); vec3 c = mix(vec3(0.62, 0.76, 1.0), vec3(0.16, 0.32, 0.78), k); if (vDir.y < 0.0) c = mix(vec3(0.42, 0.45, 0.44), vec3(0.30, 0.32, 0.31), clamp(-vDir.y * 6.0, 0.0, 1.0)); gl_FragColor = vec4(c, 1.0);\n#include <tonemapping_fragment>\n#include <colorspace_fragment>\n}',
  }));
  world.group.add(sky);
  applyShade();
  return world;
}
