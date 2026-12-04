// First-person walking: arrow keys move and turn, the pointer looks around, walls stop you.
export class Nav {
  constructor(house, camera) {
    this.house = house;
    this.camera = camera;
    this.x = house.entrance[0];
    this.y = house.entrance[1];
    this.yaw = Math.PI;          // facing south, into the flat
    this.pitch = 0;
    this.vx = 0; this.vy = 0; this.w = 0;
    this.keys = new Set();
    this.eye = 1.6;
    this.radius = 0.22;
    this.fixturesOn = true;
    this.rects = [...house.solids.map((s) => s.rect), ...house.windows.map((w) => w.rect), house.doors[0].rect];
    this.fixRects = house.fixtures.map((f) => f.rect);
    this.enabled = true;
    this.apply();
  }

  key(code, down) { if (down) this.keys.add(code); else this.keys.delete(code); }
  clear() { this.keys.clear(); }

  look(dx, dy) {
    this.yaw -= dx * 0.0042;
    this.pitch = Math.max(-1.15, Math.min(1.15, this.pitch - dy * 0.0042));
  }

  teleport(x, y, yaw) {
    this.x = x; this.y = y; this.vx = this.vy = this.w = 0;
    if (yaw !== undefined) this.yaw = yaw;
    this.pitch = 0;
    this.apply();
  }

  update(dt) {
    if (!this.enabled) return;
    const k = this.keys;
    const turn = (k.has('ArrowLeft') ? 1 : 0) - (k.has('ArrowRight') ? 1 : 0);
    const fwd = (k.has('ArrowUp') || k.has('KeyW') ? 1 : 0) - (k.has('ArrowDown') || k.has('KeyS') ? 1 : 0);
    const strafe = (k.has('KeyD') ? 1 : 0) - (k.has('KeyA') ? 1 : 0);
    const run = k.has('ShiftLeft') || k.has('ShiftRight');
    this.w += (turn * 1.9 - this.w) * Math.min(1, dt * 12);
    this.yaw += this.w * dt;
    const fx = -Math.sin(this.yaw), fy = Math.cos(this.yaw), rx = Math.cos(this.yaw), ry = Math.sin(this.yaw);
    let tx = fx * fwd + rx * strafe, ty = fy * fwd + ry * strafe;
    const len = Math.hypot(tx, ty);
    if (len > 1) { tx /= len; ty /= len; }
    const sp = run ? 3.0 : 1.5;
    const a = Math.min(1, dt * 10);
    this.vx += (tx * sp - this.vx) * a;
    this.vy += (ty * sp - this.vy) * a;
    const dist = Math.hypot(this.vx, this.vy) * dt;
    const steps = Math.max(1, Math.ceil(dist / 0.05));
    for (let i = 0; i < steps; i++) {
      this.x += (this.vx * dt) / steps;
      this.y += (this.vy * dt) / steps;
      this.collide();
    }
    this.apply();
  }

  collide() {
    const r = this.radius;
    const list = this.fixturesOn ? this.rects.concat(this.fixRects) : this.rects;
    for (let it = 0; it < 3; it++) {
      for (const rc of list) {
        const cx = Math.max(rc[0], Math.min(this.x, rc[2])), cy = Math.max(rc[1], Math.min(this.y, rc[3]));
        const dx = this.x - cx, dy = this.y - cy, d2 = dx * dx + dy * dy;
        if (d2 >= r * r) continue;
        if (d2 > 1e-12) {
          const d = Math.sqrt(d2);
          this.x = cx + (dx / d) * r;
          this.y = cy + (dy / d) * r;
        } else {
          const l = this.x - rc[0], rt = rc[2] - this.x, b = this.y - rc[1], t = rc[3] - this.y, m = Math.min(l, rt, b, t);
          if (m === l) this.x = rc[0] - r; else if (m === rt) this.x = rc[2] + r; else if (m === b) this.y = rc[1] - r; else this.y = rc[3] + r;
        }
      }
    }
  }

  apply() {
    this.camera.position.set(this.x, this.eye, -this.y);
    this.camera.rotation.set(this.pitch, this.yaw, 0, 'YXZ');
  }
}
