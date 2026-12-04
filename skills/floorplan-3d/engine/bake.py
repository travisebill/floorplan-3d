#!/usr/bin/env python3
"""Offline lightmap bake for house.json: sky + sun + diffuse bounces -> PNG lightmaps + probes.

Usage: bake.py HOUSE.json OUT_DIR [samples] [bounces] [procs]

Fixed time: equinox, 10:00 solar time, latitude 25.03 N (Taipei); north = +Y.
Outputs: lm_wall_base.png, lm_wall_sun.png, lm_floor_base.png, lm_floor_sun.png, lm_ceil_base.png, light.json
  base = sky + bounced light, stored as sqrt(E / BASE_MAX);  sun = direct sun fraction of SUN_E (0..1)
Deterministic: every batch has its own seeded generator.
"""
import sys, os, json, math, time
import multiprocessing as mp
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

BASE_MAX = 0.35
SUN_E = 1.0
SUN_COLOR = np.array([1.0, 0.94, 0.84], dtype=np.float32)
GLASS_T = 0.85
LAT, DECL, HOUR = 25.03, 0.0, -30.0
SEED = 20261204
ALB = {"wall": (0.86, 0.86, 0.85), "fixture": (0.90, 0.90, 0.90), "floor": (0.58, 0.46, 0.33), "ceil": (0.90, 0.90, 0.90), "glass": (0.0, 0.0, 0.0)}
ZENITH = np.array([0.046, 0.066, 0.110], dtype=np.float32)
HORIZON = np.array([0.090, 0.100, 0.110], dtype=np.float32)
LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


def adaptive_blur(img, valid, s_sharp, s_smooth, lo=0.012, hi=0.040):
    """Blend a light and a heavy blur by local luminance, averaging valid texels only.

    Texels that receive light only through long indirect paths are dark and carry most of the Monte
    Carlo noise, so they take the heavy blur; bright texels keep their detail. Texels hidden inside
    solids stay out of the average, so a wall behind a counter does not smear black upwards.
    """
    vf = valid.astype(np.float32)

    def nblur(a, s):
        den = ndimage.gaussian_filter(vf, s, mode="nearest")
        num = ndimage.gaussian_filter(a * (vf[..., None] if a.ndim == 3 else vf), s, mode="nearest")
        if a.ndim == 3:
            den = den[..., None]
        return np.where(den > 1e-3, num / np.maximum(den, 1e-6), 0.0).astype(np.float32)

    sharp, smooth = nblur(img, s_sharp), nblur(img, s_smooth)
    lum = nblur(img @ LUMA if img.ndim == 3 else img, s_smooth)
    w = np.clip((lum - lo) / (hi - lo), 0.0, 1.0)
    if img.ndim == 3:
        w = w[..., None]
    return smooth * (1.0 - w) + sharp * w


def sun_dir():
    phi, dec, h = math.radians(LAT), math.radians(DECL), math.radians(HOUR)
    sin_el = math.sin(phi) * math.sin(dec) + math.cos(phi) * math.cos(dec) * math.cos(h)
    el = math.asin(sin_el)
    az = math.acos(max(-1.0, min(1.0, (math.sin(dec) - sin_el * math.sin(phi)) / (math.cos(el) * math.cos(phi)))))
    if h > 0:
        az = 2 * math.pi - az
    return np.array([math.sin(az) * math.cos(el), math.cos(az) * math.cos(el), sin_el], dtype=np.float32), math.degrees(el), math.degrees(az)


def build_scene(house):
    """Axis-aligned boxes as (x0, y0, z0, x1, y1, z1, kind)."""
    ceil = house["ceiling"]
    boxes = []

    def add(r, z0, z1, kind):
        boxes.append((r[0], r[1], z0, r[2], r[3], z1, kind))

    for s in house["solids"]:
        add(s["rect"], 0.0, ceil, "wall")
    for w in house["windows"]:
        r = w["rect"]
        add(r, 0.0, w["z0"], "wall")
        add(r, w["z1"], ceil, "wall")
        if w["axis"] == "x":
            g = (r[0], (r[1] + r[3]) / 2 - 0.01, r[2], (r[1] + r[3]) / 2 + 0.01)
        else:
            g = ((r[0] + r[2]) / 2 - 0.01, r[1], (r[0] + r[2]) / 2 + 0.01, r[3])
        add(g, w["z0"], w["z1"], "glass")
    for d in house["doors"]:
        add(d["rect"], d["z1"], ceil, "wall")
    for f in house["fixtures"]:
        add(f["rect"], 0.0, f["h"], "fixture")
    bb = house["bbox"]
    boxes.append((bb[0] - 60, bb[1] - 60, -1.0, bb[2] + 60, bb[3] + 60, 0.0, "floor"))
    # the ceiling only covers the interior footprint; a box over the whole bbox would overhang the facade and shade the sun
    for rm in house["rooms"]:
        for poly in rm["polys"]:
            xs, ys = [q[0] for q in poly], [q[1] for q in poly]
            add((min(xs), min(ys), max(xs), max(ys)), ceil, ceil + 1.0, "ceil")
    for s in house["strips"]:
        add(s["rect"], ceil, ceil + 1.0, "ceil")
    return boxes

class Scene:
    def __init__(self, boxes):
        self.b = np.array([b[:6] for b in boxes], dtype=np.float32)
        self.kind = [b[6] for b in boxes]
        self.glass = [j for j, k in enumerate(self.kind) if k == "glass"]
        self.solid = [j for j, k in enumerate(self.kind) if k != "glass"]
        self.alb = np.array([ALB[k] for k in self.kind], dtype=np.float32)

    def trace(self, o, d, chunk=50000):
        n = len(o)
        t = np.full(n, np.inf, dtype=np.float32)
        hit = np.full(n, -1, dtype=np.int32)
        tr = np.ones(n, dtype=np.float32)
        ax = np.zeros(n, dtype=np.int32)
        for s in range(0, n, chunk):
            oo, dd = o[s:s + chunk], d[s:s + chunk]
            inv = 1.0 / np.where(np.abs(dd) < 1e-9, np.copysign(1e-9, dd), dd)
            tt = np.full(len(oo), np.inf, dtype=np.float32)
            hh = np.full(len(oo), -1, dtype=np.int32)
            aa = np.zeros(len(oo), dtype=np.int32)
            trr = np.ones(len(oo), dtype=np.float32)
            for j in self.glass:
                b = self.b[j]
                t1 = (b[:3] - oo) * inv
                t2 = (b[3:] - oo) * inv
                tn = np.max(np.minimum(t1, t2), axis=1)
                tf = np.min(np.maximum(t1, t2), axis=1)
                ok = (tf >= np.maximum(tn, 0.0)) & (tn > 1e-5)
                trr = np.where(ok, trr * GLASS_T, trr)
            for j in self.solid:
                b = self.b[j]
                t1 = (b[:3] - oo) * inv
                t2 = (b[3:] - oo) * inv
                mn = np.minimum(t1, t2)
                tn = np.max(mn, axis=1)
                tf = np.min(np.maximum(t1, t2), axis=1)
                ok = (tf >= np.maximum(tn, 0.0)) & (tn > 1e-5) & (tn < tt)
                if ok.any():
                    tt = np.where(ok, tn, tt)
                    hh = np.where(ok, j, hh)
                    aa = np.where(ok, np.argmax(mn, axis=1), aa)
            t[s:s + chunk], hit[s:s + chunk], tr[s:s + chunk], ax[s:s + chunk] = tt, hh, trr, aa
        return t, hit, tr, ax


def cosine_dirs(n, rng):
    u1, u2 = rng.random(len(n), dtype=np.float32), rng.random(len(n), dtype=np.float32)
    r, phi = np.sqrt(u1), 2 * np.pi * u2
    x, y, z = r * np.cos(phi), r * np.sin(phi), np.sqrt(np.maximum(0.0, 1.0 - u1))
    a = np.where(np.abs(n[:, [2]]) < 0.9, np.array([[0, 0, 1.0]], dtype=np.float32), np.array([[1.0, 0, 0]], dtype=np.float32))
    t = np.cross(a, n)
    t /= np.linalg.norm(t, axis=1, keepdims=True)
    b = np.cross(n, t)
    return (t * x[:, None] + b * y[:, None] + n * z[:, None]).astype(np.float32)


def sky(d):
    k = np.sqrt(np.clip(d[:, 2], 0.0, 1.0))[:, None]
    return HORIZON * (1 - k) + ZENITH * k


def shade(scene, P, N, nsamp, nbounce, rng, sun):
    """Irradiance from sky + bounces (the texel's own direct sun is NOT included)."""
    K = len(P)
    p = np.repeat(P, nsamp, axis=0)
    n = np.repeat(N, nsamp, axis=0)
    slot = np.arange(len(p))            # where each live path writes its radiance
    thr = np.ones((len(p), 3), dtype=np.float32)
    acc = np.zeros((len(p), 3), dtype=np.float32)
    for b in range(nbounce):
        d = cosine_dirs(n, rng)
        t, hit, tr, ax = scene.trace(p, d)
        thr *= tr[:, None]
        miss = hit < 0
        acc[slot[miss]] += thr[miss] * sky(d[miss])
        idx = np.nonzero(~miss)[0]
        if len(idx) == 0:
            break
        p2 = p[idx] + d[idx] * t[idx, None]
        n2 = np.zeros((len(idx), 3), dtype=np.float32)
        n2[np.arange(len(idx)), ax[idx]] = -np.sign(d[idx][np.arange(len(idx)), ax[idx]])
        alb = scene.alb[hit[idx]]
        nds = n2 @ sun
        lit = np.nonzero(nds > 0)[0]
        if len(lit):
            q = p2[lit] + n2[lit] * 1e-3
            _, hs, trs, _ = scene.trace(q, np.tile(sun, (len(q), 1)))
            vis = (hs < 0) * trs
            acc[slot[idx[lit]]] += thr[idx[lit]] * alb[lit] * SUN_COLOR * (nds[lit] * vis * (SUN_E / np.pi))[:, None]
        thr = thr[idx] * alb
        p = p2 + n2 * 1e-3
        n = n2
        slot = slot[idx]
        if b >= 3:   # Russian roulette keeps deep bounces cheap without bias
            q = np.clip(thr.max(axis=1) * 1.15, 0.05, 1.0)
            live = rng.random(len(thr)) < q
            thr = thr[live] / q[live, None]
            p, n, slot = p[live], n[live], slot[live]
    return acc.reshape(K, nsamp, 3).mean(axis=1) * np.pi

def sun_at(scene, P, N, rng, sun, nsub=4):
    nds = N @ sun
    out = np.zeros(len(P), dtype=np.float32)
    lit = np.nonzero(nds > 0)[0]
    q = P[lit] + N[lit] * 1e-3
    vis = np.zeros(len(q), dtype=np.float32)
    for _ in range(nsub):
        dd = sun + rng.normal(size=(len(q), 3)).astype(np.float32) * 0.006
        dd /= np.linalg.norm(dd, axis=1, keepdims=True)
        _, hs, trs, _ = scene.trace(q, dd)
        vis += (hs < 0) * trs
    out[lit] = nds[lit] * vis / nsub
    return out


SCENE = None
SUN = None


def work(batch):
    bi, P, N, nsamp, nb = batch
    rng = np.random.default_rng([SEED, bi])
    return bi, shade(SCENE, P, N, nsamp, nb, rng, SUN), sun_at(SCENE, P, N, rng, SUN)


def raster_valid(house, m, with_doors=True):
    im = Image.new("L", (m["tw"], m["th"]), 0)
    dr = ImageDraw.Draw(im)
    sx, sy = m["tw"] / m["w"], m["th"] / m["h"]

    def pt(x, y):
        return ((x - m["x0"]) * sx, (m["h"] - (y - m["y0"])) * sy)

    for rm in house["rooms"]:
        for poly in rm["polys"]:
            dr.polygon([pt(x, y) for x, y in poly], fill=255)
    for s in house["strips"]:
        if with_doors or s["ceil"]:
            r = s["rect"]
            dr.rectangle([pt(r[0], r[3]), pt(r[2], r[1])], fill=255)
    mask = np.array(im) > 0
    xs = m["x0"] + (np.arange(m["tw"]) + 0.5) * m["w"] / m["tw"]
    ys = m["y0"] + (1 - (np.arange(m["th"]) + 0.5) / m["th"]) * m["h"]
    X, Y = np.meshgrid(xs, ys)
    for s in house["solids"] + house["windows"]:   # texel centres inside a wall would be lit as if outdoors
        r = s["rect"]
        mask &= ~((X > r[0]) & (X < r[2]) & (Y > r[1]) & (Y < r[3]))
    return mask


def main():
    global SCENE, SUN
    house_path, out_dir = sys.argv[1], sys.argv[2]
    nsamp = int(sys.argv[3]) if len(sys.argv) > 3 else 128
    nb = int(sys.argv[4]) if len(sys.argv) > 4 else 10
    procs = int(sys.argv[5]) if len(sys.argv) > 5 else max(2, (os.cpu_count() or 4) - 1)
    t0 = time.time()
    house = json.load(open(house_path, encoding="utf-8"))
    ceil = house["ceiling"]
    SCENE = Scene(build_scene(house))
    SUN, el, az = sun_dir()
    AW, AH = house["lm"]["atlas"]["w"], house["lm"]["atlas"]["h"]
    jobs, batches = [], []
    for pi, pch in enumerate(house["patches"]):
        px, py, pw, ph = pch["r"]
        i, j = np.meshgrid(np.arange(pw), np.arange(ph))
        uu = (i + 0.5) / pw
        vv = 1 - (j + 0.5) / ph
        P = (np.array(pch["o"])[None, None, :] + np.array(pch["u"])[None, None, :] * (uu * pch["lu"])[..., None]
             + np.array(pch["v"])[None, None, :] * (vv * pch["lv"])[..., None]).reshape(-1, 3)
        N = np.tile(np.array(pch["n"]), (ph * pw, 1))
        jobs.append(("wall", pi, P, N))
    fm, cm = house["lm"]["floor"], house["lm"]["ceil"]
    for name, m, z, nrm, doors in (("floor", fm, 0.001, (0, 0, 1), True), ("ceil", cm, ceil - 0.001, (0, 0, -1), False)):
        valid = raster_valid(house, m, doors)
        xs = m["x0"] + (np.arange(m["tw"]) + 0.5) * m["w"] / m["tw"]
        ys = m["y0"] + (1 - (np.arange(m["th"]) + 0.5) / m["th"]) * m["h"]
        X, Y = np.meshgrid(xs, ys)
        P = np.stack([X[valid], Y[valid], np.full(int(valid.sum()), z)], axis=1)
        jobs.append((name, valid, P, np.tile(np.array(nrm, dtype=float), (len(P), 1))))
    step = 3000
    for ji, (_, _, P, N) in enumerate(jobs):
        for s in range(0, len(P), step):
            batches.append((len(batches), P[s:s + step].astype(np.float32), N[s:s + step].astype(np.float32), nsamp if ji < len(house["patches"]) else max(64, nsamp // 2), nb))
    print("texels", sum(len(b[1]) for b in batches), "batches", len(batches), "boxes", len(SCENE.b), "sun el/az", round(el, 2), round(az, 2), "procs", procs)
    results = [None] * len(batches)
    with mp.get_context("fork").Pool(procs) as pool:
        for k, (bi, base, sunf) in enumerate(pool.imap_unordered(work, batches, chunksize=1)):
            results[bi] = (base, sunf)
            if k % 20 == 0:
                print("  batch", k + 1, "/", len(batches), "%.0fs" % (time.time() - t0), flush=True)
    wall_base = np.zeros((AH, AW, 3), dtype=np.float32)
    wall_sun = np.zeros((AH, AW), dtype=np.float32)
    cursor = 0
    for ji, (name, key, P, N) in enumerate(jobs):
        parts_b, parts_s = [], []
        for s in range(0, len(P), step):
            parts_b.append(results[cursor][0])
            parts_s.append(results[cursor][1])
            cursor += 1
        base = np.concatenate(parts_b, axis=0)
        sunf = np.concatenate(parts_s, axis=0)
        if name == "wall":
            px, py, pw, ph = house["patches"][key]["r"]
            sub = base.reshape(ph, pw, 3)
            wall_base[py:py + ph, px:px + pw] = adaptive_blur(sub, sub.sum(axis=2) > 0, 1.6, 4.5)
            ss = ndimage.gaussian_filter(sunf.reshape(ph, pw), sigma=0.8, mode="nearest")
            wall_sun[py:py + ph, px:px + pw] = ss
            for arr in (wall_base, wall_sun):   # replicate edge texels into the 1 px gutter of this rect
                core = arr[py:py + ph, px:px + pw]
                pad = np.pad(core, ((1, 1), (1, 1)) + (((0, 0),) if core.ndim == 3 else ()), mode="edge")
                y0, y1, x0, x1 = max(py - 1, 0), min(py + ph + 1, AH), max(px - 1, 0), min(px + pw + 1, AW)
                arr[y0:y1, x0:x1] = pad[y0 - (py - 1):y1 - (py - 1), x0 - (px - 1):x1 - (px - 1)]
        else:
            m = fm if name == "floor" else cm
            bimg = np.zeros((m["th"], m["tw"], 3), dtype=np.float32)
            simg = np.zeros((m["th"], m["tw"]), dtype=np.float32)
            bimg[key] = base
            simg[key] = sunf
            bimg = adaptive_blur(bimg, key, 1.5, 4.0)
            vf = key.astype(np.float32)
            den = ndimage.gaussian_filter(vf, sigma=1.5)
            simg = np.where(den > 1e-3, ndimage.gaussian_filter(simg * vf, sigma=0.6) / np.maximum(ndimage.gaussian_filter(vf, sigma=0.6), 1e-6), 0.0)
            if name == "floor":
                floor_base, floor_sun, floor_valid = bimg, simg, key
            else:
                ceil_base = bimg
    lit = wall_base.sum(axis=2) > 0
    print("atlas: lit texels", int(lit.sum()), "of", AW * AH, "| black texels touching lit ones", int((ndimage.binary_dilation(lit) & ~lit).sum()))
    enc = lambda a: (np.sqrt(np.clip(a / BASE_MAX, 0.0, 1.0)) * 255.0 + 0.5).astype(np.uint8)
    Image.fromarray(enc(wall_base)).save(os.path.join(out_dir, "lm_wall_base.png"), optimize=True)
    Image.fromarray((np.clip(wall_sun, 0, 1) * 255 + 0.5).astype(np.uint8)).save(os.path.join(out_dir, "lm_wall_sun.png"), optimize=True)
    Image.fromarray(enc(floor_base)).save(os.path.join(out_dir, "lm_floor_base.png"), optimize=True)
    Image.fromarray((np.clip(floor_sun, 0, 1) * 255 + 0.5).astype(np.uint8)).save(os.path.join(out_dir, "lm_floor_sun.png"), optimize=True)
    Image.fromarray(enc(ceil_base)).save(os.path.join(out_dir, "lm_ceil_base.png"), optimize=True)

    # probes for fixtures and frames
    rng = np.random.default_rng([SEED, 999])
    fix = {}
    for f in house["fixtures"]:
        x0, y0, x1, y1 = f["rect"]
        h = f["h"]
        e = 0.04
        top = np.array([[x0 + e, y0 + e, h], [x1 - e, y0 + e, h], [x0 + e, y1 - e, h], [x1 - e, y1 - e, h], [(x0 + x1) / 2, (y0 + y1) / 2, h]], dtype=np.float32)
        sides_p = np.array([[x0, (y0 + y1) / 2, h / 2], [x1, (y0 + y1) / 2, h / 2], [(x0 + x1) / 2, y0, h / 2], [(x0 + x1) / 2, y1, h / 2]], dtype=np.float32)
        sides_n = np.array([[-1, 0, 0], [1, 0, 0], [0, -1, 0], [0, 1, 0]], dtype=np.float32)
        tb = shade(SCENE, top, np.tile(np.array([0, 0, 1], dtype=np.float32), (5, 1)), 64, nb, rng, SUN).mean(axis=0)
        ts = float(sun_at(SCENE, top, np.tile(np.array([0, 0, 1], dtype=np.float32), (5, 1)), rng, SUN).mean())
        sb = shade(SCENE, sides_p, sides_n, 64, nb, rng, SUN)
        ss = sun_at(SCENE, sides_p, sides_n, rng, SUN)
        fix[f["id"]] = {"top": enc(tb).tolist(), "sunTop": round(ts, 4), "sides": enc(sb).tolist(), "sunSides": [round(float(v), 4) for v in ss]}
    ops = {}
    for o in house["windows"] + house["doors"]:
        x0, y0, x1, y1 = o["rect"]
        c = np.array([[(x0 + x1) / 2, (y0 + y1) / 2, (o["z0"] + o["z1"]) / 2]], dtype=np.float32)
        ns = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0]], dtype=np.float32)
        b = shade(SCENE, np.repeat(c, 4, axis=0), ns, 64, nb, rng, SUN).mean(axis=0)
        s = float(sun_at(SCENE, np.repeat(c, 4, axis=0), ns, rng, SUN).mean())
        ops[o["id"]] = {"base": enc(b).tolist(), "sun": round(s, 4)}

    Etot = floor_base[floor_valid] + floor_sun[floor_valid][:, None] * SUN_COLOR * SUN_E
    lum = Etot @ np.array([0.2126, 0.7152, 0.0722])
    light = {"baseMax": BASE_MAX, "sunE": SUN_E, "sunColor": SUN_COLOR.tolist(), "sunDir": SUN.tolist(), "sunElevation": el, "sunAzimuth": az,
             "floorMedian": float(np.median(lum)), "floorP95": float(np.percentile(lum, 95)), "floorSunArea": float((floor_sun[floor_valid] > 0.05).mean()),
             "fixtures": fix, "openings": ops, "samples": nsamp, "bounces": nb}
    json.dump(light, open(os.path.join(out_dir, "light.json"), "w"), separators=(",", ":"))
    print("done %.0fs" % (time.time() - t0), "floor median E", round(light["floorMedian"], 4), "p95", round(light["floorP95"], 4), "sunlit floor fraction", round(light["floorSunArea"], 3))
    for f in sorted(os.listdir(out_dir)):
        if f.startswith("lm_") or f == "light.json":
            print(" ", f, os.path.getsize(os.path.join(out_dir, f)))


if __name__ == "__main__":
    main()
