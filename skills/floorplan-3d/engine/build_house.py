#!/usr/bin/env python3
"""FreeCAD plan (.FCStd) + unit spec -> house.json + dimensioned plan PNG.

Usage: build_house.py FILE.FCStd UNIT.json OUT_DIR

Everything that belongs to one unit lives in UNIT.json: room names and floor finishes, the unmarked
openings that stay passable, the walls that are added or closed, the orientation, the entrance and
every height the plan does not carry. This script only turns that into geometry.
"""
import sys, os, json, math, bisect
import numpy as np
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import dijkstra
from skimage import measure
from PIL import Image, ImageDraw, ImageFont

sys.dont_write_bytecode = True          # the installed package is read-only: never write into it
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import planfile

PING = 3.305785
TW, TF, TC = 0.04, 0.03, 0.06          # lightmap texel sizes (m): walls, floor, ceiling
ATLAS_W = 1024


def poly_area(p):
    return 0.5 * sum(p[i][0] * p[(i + 1) % len(p)][1] - p[(i + 1) % len(p)][0] * p[i][1] for i in range(len(p)))


def point_in_poly(pt, poly):
    x, y = pt
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def union_loops(rects):
    """Exact rectilinear union of axis-aligned rectangles -> boundary loops (solid on the left)."""
    xs = sorted({round(r[0], 4) for r in rects} | {round(r[2], 4) for r in rects})
    ys = sorted({round(r[1], 4) for r in rects} | {round(r[3], 4) for r in rects})
    xi = {v: i for i, v in enumerate(xs)}
    yi = {v: i for i, v in enumerate(ys)}
    grid = np.zeros((len(ys) - 1, len(xs) - 1), dtype=bool)
    for (x0, y0, x1, y1) in rects:
        grid[yi[round(y0, 4)]:yi[round(y1, 4)], xi[round(x0, 4)]:xi[round(x1, 4)]] = True
    edges = []
    nj, ni = grid.shape
    for j in range(nj):
        for i in range(ni):
            if not grid[j, i]:
                continue
            if j == 0 or not grid[j - 1, i]:
                edges.append(((xs[i], ys[j]), (xs[i + 1], ys[j])))
            if j == nj - 1 or not grid[j + 1, i]:
                edges.append(((xs[i + 1], ys[j + 1]), (xs[i], ys[j + 1])))
            if i == 0 or not grid[j, i - 1]:
                edges.append(((xs[i], ys[j + 1]), (xs[i], ys[j])))
            if i == ni - 1 or not grid[j, i + 1]:
                edges.append(((xs[i + 1], ys[j]), (xs[i + 1], ys[j + 1])))
    nxt = {}
    for a, b in edges:
        nxt.setdefault(a, []).append(b)
    loops, used = [], set()
    for a, b in edges:
        if (a, b) in used:
            continue
        loop, ca, cb = [a], a, b
        while True:
            used.add((ca, cb))
            loop.append(cb)
            if cb == loop[0]:
                break
            cands = [c for c in nxt.get(cb, []) if (cb, c) not in used]
            if not cands:
                raise RuntimeError("open loop in union")
            ca, cb = cb, cands[0]
        loops.append(loop[:-1])
    if len(used) != len(edges):
        raise RuntimeError("union edges not fully consumed")
    out = []
    for lp in loops:  # merge collinear runs
        m = []
        n = len(lp)
        for i in range(n):
            p0, p1, p2 = lp[i - 1], lp[i], lp[(i + 1) % n]
            if abs((p1[0] - p0[0]) * (p2[1] - p1[1]) - (p1[1] - p0[1]) * (p2[0] - p1[0])) > 1e-9:
                m.append(p1)
        out.append(m)
    return out


def largest_rect(m):
    """Largest axis-aligned rectangle of True cells: returns (r0, c0, r1, c1) with r1/c1 exclusive."""
    H, W = m.shape
    heights = np.zeros(W, dtype=int)
    best = (0, None)
    for r in range(H):
        heights = np.where(m[r], heights + 1, 0)
        st = []
        for c in range(W + 1):
            h = int(heights[c]) if c < W else 0
            start = c
            while st and st[-1][1] >= h:
                i, hh = st.pop()
                area = hh * (c - i)
                if area > best[0]:
                    best = (area, (r - hh + 1, i, r + 1, c))
                start = i
            st.append((start, h))
    return best[1]


def cut_diag(poly, p0, p1):
    """Replace the staircase of a rasterised diagonal by the exact segment p0-p1."""
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    L = math.hypot(dx, dy)
    near = []
    for i, (x, y) in enumerate(poly):
        t = ((x - p0[0]) * dx + (y - p0[1]) * dy) / (L * L)
        if -0.02 <= t <= 1.02 and abs(dy * x - dx * y + p1[0] * p0[1] - p1[1] * p0[0]) / L < 0.012:
            near.append(i)
    if not near:
        return poly
    n = len(poly)
    i0 = near[0]
    while (i0 - 1) % n in near:
        i0 = (i0 - 1) % n
    i1 = near[0]
    while (i1 + 1) % n in near:
        i1 = (i1 + 1) % n
    before = poly[(i0 - 1) % n]
    first = p0 if math.hypot(before[0] - p0[0], before[1] - p0[1]) <= math.hypot(before[0] - p1[0], before[1] - p1[1]) else p1
    second = p1 if first is p0 else p0
    out = []
    i = (i1 + 1) % n
    while i != i0:
        out.append(poly[i])
        i = (i + 1) % n
    return out + [first, second]


# every character the plan draws whatever the unit is; the unit's own text is added per build
GLYPHS = set("｜空屋平面（標尺寸）"
             "單位：室內淨寬／淨深為公尺（m），門窗與尺寸鏈為公釐（mm）｜下方尺寸鏈自建物左緣至右緣，加總即總寬｜"
             "為假設值為已確認值、"
             "淨高門高窗台窗高"
             "牆／柱新增窗門未標記開口（可通行）固定廚衛木地板磚"
             "資料來源：（FreeCAD）"
             "北坪²123456789.m")


FONTS = ("/System/Library/Fonts/Hiragino Sans GB.ttc", "/System/Library/Fonts/STHeiti Medium.ttc",
         "/System/Library/Fonts/Supplemental/Songti.ttc", "/Library/Fonts/Arial Unicode.ttf")


def pick_font(extra=""):
    """First installed font that has every glyph the plan draws; extra carries the unit's own text."""
    need = set(GLYPHS) | set(extra)
    for path in FONTS:
        try:
            f = ImageFont.truetype(path, 40)
        except Exception:
            continue
        nd = f.getmask("\uffff").getbbox()
        if all(ch == " " or (f.getmask(ch).getbbox() is not None and f.getmask(ch).getbbox() != nd) for ch in need):
            return path
    return None


FONT = pick_font()
AREA = "m\u00b2" if FONT else "m2"


def font(size):
    if FONT:
        return ImageFont.truetype(FONT, size)
    return ImageFont.load_default(size=size)


def entrance_point(d, bbox):
    """A point 0.35 m inside the flat, from the middle of the entrance door's inner edge."""
    cx, cy = (d[0] + d[2]) / 2, (d[1] + d[3]) / 2
    if (d[2] - d[0]) >= (d[3] - d[1]):          # the door sits in a wall that runs along x
        inner, sgn = (d[1], -1) if cy > (bbox[1] + bbox[3]) / 2 else (d[3], 1)
        return (cx, inner + sgn * 0.35)
    inner, sgn = (d[0], -1) if cx > (bbox[0] + bbox[2]) / 2 else (d[2], 1)
    return (inner + sgn * 0.35, cy)


def main():
    global FONT, AREA
    src, spec_path, out_dir = sys.argv[1], sys.argv[2], sys.argv[3]
    os.makedirs(os.path.join(out_dir, "data"), exist_ok=True)
    os.makedirs(os.path.join(out_dir, "dist"), exist_ok=True)
    spec = json.load(open(spec_path, encoding="utf-8"))
    if spec.get("status") != "confirmed":
        raise SystemExit("%s is not confirmed (status=%r): answer its todo list first" % (spec_path, spec.get("status")))
    plan = planfile.load(src)
    ov = spec.get("openings", {})
    problems = planfile.check(plan, ov)
    for w in problems["warnings"]:
        print("WARN", w)
    if problems["errors"]:
        raise SystemExit("the plan does not match the input contract:\n  " + "\n  ".join(problems["errors"]))
    items = {n: {"cat": it["cat"], "rect": tuple(v / 1000.0 for v in it["rect"])} for n, it in plan["items"].items() if it["rect"] is not None}
    for n, o in ov.items():                     # an opening whose name does not start with V or D
        if n in items and o.get("kind") in ("window", "door"):
            items[n]["cat"] = o["kind"]
    R = {n: it["rect"] for n, it in items.items()}

    # ---- walls the spec closes or adds ---------------------------------------------------
    for fx in spec.get("fixes", []):
        R[fx["id"]] = tuple(fx["rect"])
        if fx["id"] in items:
            items[fx["id"]]["rect"] = tuple(fx["rect"])
        else:
            items[fx["id"]] = {"cat": "wall", "rect": tuple(fx["rect"]), "added": True}
    added_ids = sorted(n for n, it in items.items() if it.get("added"))

    CEIL = spec.get("ceiling") or ((plan["declared"]["ceiling"] or 0.0) / 1000.0)
    if not CEIL:
        raise SystemExit("no ceiling height: the file has no CeilingClearHeight and the spec has no ceiling")
    DOOR_H, SILL, WIN_H = spec.get("doorH", 2.1), spec.get("sill", 0.9), spec.get("winH", 1.2)
    ROOMS = spec["rooms"]
    FX = spec.get("fixtures", {})
    entrance_id = spec["entrance"]
    if entrance_id not in items or items[entrance_id]["cat"] != "door":
        raise SystemExit("entrance %s is not a door in the plan" % entrance_id)

    # ---- the plan's own text, generated from the spec ------------------------------------
    pl = spec.get("plan", {})
    wall_note = pl.get("wallNote", "牆位為圖面估計值，非施工依據")
    assumed = pl.get("assumed", ["doorH", "sill", "winH"])
    NAMES = {"ceiling": ("淨高", CEIL), "doorH": ("門高", DOOR_H), "sill": ("窗台", SILL), "winH": ("窗高", WIN_H)}

    def clause(keys, tail):
        return "、".join("%s %d" % (NAMES[k][0], round(NAMES[k][1] * 1000)) for k in NAMES if k in keys) + " 為" + tail

    a_txt = clause(assumed, "假設值") if assumed else ""
    c_txt = clause([k for k in NAMES if k not in assumed], "已確認值") if len(assumed) < len(NAMES) else ""
    own = [n for n, o in ov.items() if any(k in o for k in ("sill", "winH", "doorH"))]
    if own and a_txt:
        a_txt += "（%d 個開口另有尺寸）" % len(own)
    head = spec["name"] + "｜空屋平面（標尺寸）"
    sub_txt = "單位：室內淨寬／淨深為公尺（m），門窗與尺寸鏈為公釐（mm）｜下方尺寸鏈自建物左緣至右緣，加總即總寬｜" + wall_note + "｜" + "，".join(x for x in (a_txt, c_txt) if x)
    source_name = pl.get("source") or os.path.basename(src)      # the spec names the file to print, so the path it was read from does not leak into the plan
    foot = "資料來源：" + source_name + "（FreeCAD）" + ("｜" + pl["note"] if pl.get("note") else "")
    note = wall_note + ("；" + a_txt if a_txt else "")
    FONT = pick_font(spec["name"] + "".join(r["name"] for r in ROOMS) + "".join(v.get("label", "") for v in FX.values())
                     + "".join(p["name"] for p in spec.get("passages", [])) + wall_note + pl.get("note", "") + "".join(added_ids)
                     + "".join(sorted(items)))          # the plan's own object names are drawn as labels
    AREA = "m\u00b2" if FONT else "m2"

    walls = {n: R[n] for n, it in items.items() if it["cat"] in ("wall", "column")}
    windows = {n: R[n] for n, it in items.items() if it["cat"] == "window"}
    doors = {n: R[n] for n, it in items.items() if it["cat"] == "door"}
    fixtures = {n: R[n] for n, it in items.items() if it["cat"] == "fixture"}

    passages = [(p["name"], tuple(p["rect"])) for p in spec.get("passages", [])]   # unmarked openings that stay passable
    dg = spec.get("diagonal")
    diag = (tuple(dg["seg"][:2]), tuple(dg["seg"][2:])) if dg else None
    splits = [tuple(s["rect"]) for s in spec.get("splits", [])]                   # cut a wide opening into two rooms

    # ---- exact union of everything that is solid in plan ---------------------------------
    solid_rects = list(walls.values()) + list(windows.values()) + list(doors.values())
    loops = union_loops(solid_rects)
    outer = max(loops, key=lambda l: abs(poly_area(l)))
    holes = [l for l in loops if l is not outer]
    bbox = (min(p[0] for p in outer), min(p[1] for p in outer), max(p[0] for p in outer), max(p[1] for p in outer))

    # ---- rooms: raster segmentation at 1 cm ----------------------------------------------
    res = 0.01
    bx0 = math.floor(bbox[0] * 100) / 100 - 0.5
    by0 = math.floor(bbox[1] * 100) / 100 - 0.5
    bx1 = math.ceil(bbox[2] * 100) / 100 + 0.5
    by1 = math.ceil(bbox[3] * 100) / 100 + 0.5
    W, H = int(round((bx1 - bx0) / res)), int(round((by1 - by0) / res))

    def px(r):
        return (int(round((r[1] - by0) / res)), int(round((r[3] - by0) / res)), int(round((r[0] - bx0) / res)), int(round((r[2] - bx0) / res)))

    def block(mask, r):
        r0, r1, c0, c1 = px(r)
        mask[max(r0, 0):max(r1, 0), max(c0, 0):max(c1, 0)] = False

    free = np.ones((H, W), dtype=bool)
    for r in solid_rects:
        block(free, r)
    for _, r in passages:
        block(free, r)
    for s_ in splits:
        block(free, s_)
    if diag:
        t = np.linspace(0.0, 1.0, 400)
        for k in range(len(t)):  # diagonal opening: 2 cm strip
            x = diag[0][0] + (diag[1][0] - diag[0][0]) * t[k]
            y = diag[0][1] + (diag[1][1] - diag[0][1]) * t[k]
            c, rr = int(round((x - bx0) / res)), int(round((y - by0) / res))
            free[max(rr - 1, 0):rr + 2, max(c - 1, 0):c + 2] = False

    labels, nlab = ndimage.label(free)
    ext = labels[0, 0]
    xs_exact = sorted({round(v, 4) for r in list(walls.values()) + list(windows.values()) + list(doors.values()) + [p[1] for p in passages] + splits for v in (r[0], r[2])})
    ys_exact = sorted({round(v, 4) for r in list(walls.values()) + list(windows.values()) + list(doors.values()) + [p[1] for p in passages] + splits for v in (r[1], r[3])})

    def snap(v, arr, tol=0.006):
        i = bisect.bisect_left(arr, v)
        cands = arr[max(0, i - 1):i + 1]
        best = min(cands, key=lambda a: abs(a - v))
        return best if abs(best - v) <= tol else v

    def clean(poly):
        pts = []  # drop consecutive duplicates first: marching squares cuts corners by half a pixel
        for q in poly:
            if not pts or abs(q[0] - pts[-1][0]) > 1e-9 or abs(q[1] - pts[-1][1]) > 1e-9:
                pts.append(q)
        if len(pts) > 1 and abs(pts[0][0] - pts[-1][0]) < 1e-9 and abs(pts[0][1] - pts[-1][1]) < 1e-9:
            pts.pop()
        out = []
        n = len(pts)
        for i in range(n):
            p0, p1, p2 = pts[i - 1], pts[i], pts[(i + 1) % n]
            cross = (p1[0] - p0[0]) * (p2[1] - p1[1]) - (p1[1] - p0[1]) * (p2[0] - p1[0])
            dot = (p1[0] - p0[0]) * (p2[0] - p1[0]) + (p1[1] - p0[1]) * (p2[1] - p1[1])
            if abs(cross) > 1e-9 or dot < 0:
                out.append(p1)
        return out

    comps = []
    for k in range(1, nlab + 1):
        if k == ext:
            continue
        m = labels == k
        area = float(m.sum()) * res * res
        if area < 0.02:
            continue
        cs = measure.find_contours(m.astype(np.float32), 0.5)
        c = max(cs, key=len)
        poly = [(snap(bx0 + (cc + 0.5) * res, xs_exact), snap(by0 + (rr + 0.5) * res, ys_exact)) for rr, cc in c[:-1]]
        if diag:
            poly = cut_diag(poly, diag[0], diag[1])
        poly = clean(poly)
        ys_, xs_ = np.nonzero(m)
        r0, r1, c0, c1 = ys_.min(), ys_.max() + 1, xs_.min(), xs_.max() + 1
        rect = largest_rect(m[r0:r1, c0:c1])
        clear = ((rect[3] - rect[1]) * res, (rect[2] - rect[0]) * res)
        centre = (bx0 + (c0 + (rect[1] + rect[3]) / 2) * res, by0 + (r0 + (rect[0] + rect[2]) / 2) * res)
        comps.append({"area_raster": area, "poly": poly, "area": abs(poly_area(poly)), "clear": clear, "centre": centre})

    for c in comps:
        name = None
        for zn in spec.get("zones", []):
            box = zn["box"]
            if box[0] <= c["centre"][0] <= box[2] and box[1] <= c["centre"][1] <= box[3]:
                name = zn["room"]
        if name is None:
            name = min(ROOMS, key=lambda r: math.hypot(c["centre"][0] - r["seed"][0], c["centre"][1] - r["seed"][1]))["name"]
        c["room"] = name
    for c in comps:
        print("COMP", c["room"], "centre", [round(v, 2) for v in c["centre"]], "area", round(c["area"], 2), "raster", round(c["area_raster"], 2), "clear", [round(v, 2) for v in c["clear"]], "verts", len(c["poly"]))
    for rm_ in ROOMS:                     # the seeds must still describe the spaces the plan gives
        mine = [c for c in comps if c["room"] == rm_["name"]]
        if mine and not any(point_in_poly(rm_["seed"], c["poly"]) for c in mine):
            print("WARN the seed of %s %s is not inside the space the plan gives it: check the seeds, splits and zones" % (rm_["name"], rm_["seed"]))
    for c in comps:
        seeds_in = [rm_["name"] for rm_ in ROOMS if point_in_poly(rm_["seed"], c["poly"])]
        if len(seeds_in) > 1:
            print("WARN one space holds several room seeds (%s): add a split box between them" % ", ".join(seeds_in))
    rooms = []
    for rm_ in ROOMS:
        name, floor = rm_["name"], rm_["floor"]
        mine = sorted([c for c in comps if c["room"] == name], key=lambda c: -c["area"])
        if not mine:
            raise RuntimeError("room not found: " + name)
        main = mine[0]
        rooms.append({"id": "R%02d" % (len(rooms) + 1), "name": name, "floor": floor,
                      "area": round(sum(c["area"] for c in mine), 2), "ping": round(sum(c["area"] for c in mine) / PING, 2),
                      "clear": [round(main["clear"][0], 2), round(main["clear"][1], 2)], "label": [round(main["centre"][0], 3), round(main["centre"][1], 3)],
                      "polys": [[[round(x, 4), round(y, 4)] for x, y in c["poly"]] for c in mine]})

    # ---- walking routes on a 2 cm grid ----------------------------------------------------
    res2 = 0.02
    gw, gh = int(math.ceil((bx1 - bx0) / res2)), int(math.ceil((by1 - by0) / res2))
    walk = np.ones((gh, gw), dtype=bool)

    def block2(r):
        walk[max(int(round((r[1] - by0) / res2)), 0):max(int(round((r[3] - by0) / res2)), 0), max(int(round((r[0] - bx0) / res2)), 0):max(int(round((r[2] - bx0) / res2)), 0)] = False

    for n, r in walls.items():
        block2(r)
    for r in windows.values():
        block2(r)
    block2(doors[entrance_id])
    for r in fixtures.values():
        block2(r)
    yy, xx = np.mgrid[-11:12, -11:12]
    disk = (xx * xx + yy * yy) <= 11 * 11
    walk = ndimage.binary_erosion(walk, structure=disk)
    idx = -np.ones((gh, gw), dtype=np.int64)
    nodes = np.argwhere(walk)
    idx[walk] = np.arange(len(nodes))
    rows, cols, wts = [], [], []
    for dr, dc, w in ((0, 1, 1.0), (1, 0, 1.0), (1, 1, 1.4142), (1, -1, 1.4142)):
        a = idx[max(-dr, 0):gh - max(dr, 0), max(-dc, 0):gw - max(dc, 0)]
        b = idx[max(dr, 0):gh + min(dr, 0), max(dc, 0):gw + min(dc, 0)]
        ok = (a >= 0) & (b >= 0)
        rows.append(a[ok])
        cols.append(b[ok])
        wts.append(np.full(int(ok.sum()), w * res2))
    g = coo_matrix((np.concatenate(wts), (np.concatenate(rows), np.concatenate(cols))), shape=(len(nodes), len(nodes))).tocsr()
    entrance = entrance_point(doors[entrance_id], bbox)
    _, nearest = ndimage.distance_transform_edt(~walk, return_indices=True)

    def cell(p):
        ri, ci = int(round((p[1] - by0) / res2)), int(round((p[0] - bx0) / res2))
        r, c = int(nearest[0][ri, ci]), int(nearest[1][ri, ci])
        return int(idx[r, c]), (bx0 + (c + 0.5) * res2, by0 + (r + 0.5) * res2)

    start, _ = cell(entrance)
    dist, pred = dijkstra(g, directed=False, indices=start, return_predecessors=True)
    routes = {}
    for rm in rooms:
        ti, _ = cell(rm["label"])
        path, cur = [], ti
        while cur != start and cur >= 0:
            path.append(cur)
            cur = int(pred[cur])
        path.append(start)
        pts = [(bx0 + (nodes[i][1] + 0.5) * res2, by0 + (nodes[i][0] + 0.5) * res2) for i in reversed(path)]
        keep = [0]
        for i in range(1, len(pts) - 1):  # thin out collinear points
            (ax, ay), (bx_, by_), (cx, cy) = pts[keep[-1]], pts[i], pts[i + 1]
            if abs((bx_ - ax) * (cy - ay) - (by_ - ay) * (cx - ax)) > 1e-4:
                keep.append(i)
        keep.append(len(pts) - 1)
        routes[rm["id"]] = {"length": round(float(dist[ti]), 1), "path": [[round(pts[i][0], 3), round(pts[i][1], 3)] for i in keep]}

    # ---- wall faces, reveals, lightmap layout ---------------------------------------------
    def axis(rect):
        return "x" if (rect[2] - rect[0]) >= (rect[3] - rect[1]) else "y"

    def zrange(n, kind):
        o = ov.get(n, {})
        if kind == "window":
            s, h = o.get("sill", SILL), o.get("winH", WIN_H)
            return s, s + h
        return 0.0, o.get("doorH", DOOR_H)

    ops = [(n, r, axis(r)) + zrange(n, "window") for n, r in windows.items()] + [(n, r, axis(r)) + zrange(n, "door") for n, r in doors.items()]
    zr = {n: (z0, z1) for n, _, _, z0, z1 in ops}
    rects = []   # (kind, payload, pw, ph)
    quads = []
    patches = []

    def add_patch(o, u, v, lu, lv, n, pw, ph):
        rects.append([pw, ph])
        patches.append({"o": o, "u": u, "v": v, "n": n, "lu": lu, "lv": lv, "r": None})
        return len(patches) - 1

    def add_quad(kind, o, u, v, lu, lv, n, pw, ph, uv_rect=None, patch=None):
        if patch is None:
            patch = add_patch(o, u, v, lu, lv, n, pw, ph)
        quads.append({"k": kind, "p": patch, "o": o, "u": u, "v": v, "lu": round(lu, 4), "lv": round(lv, 4), "n": n, "sub": uv_rect})

    print("loops", len(loops), "edges", sum(len(l) for l in loops), "outer area", round(poly_area(outer), 2), "hole areas", [round(poly_area(h), 2) for h in holes])
    inner_len = 0.0
    for lp in loops:
        n = len(lp)
        for i in range(n):
            a, b = lp[i], lp[(i + 1) % n]
            dx, dy = b[0] - a[0], b[1] - a[1]
            L = math.hypot(dx, dy)
            if L < 1e-6:
                continue
            nx, ny = dy / L, -dx / L
            mid = ((a[0] + b[0]) / 2 + nx * 0.05, (a[1] + b[1]) / 2 + ny * 0.05)
            if not point_in_poly(mid, outer):
                continue
            inner_len += L
            cuts = []
            for name, r, ax, z0, z1 in ops:
                if ax == "x" and abs(dy) < 1e-9:
                    if abs(a[1] - r[1]) < 2e-4 and ny < 0 or abs(a[1] - r[3]) < 2e-4 and ny > 0:   # outline coordinates are rounded to 0.1 mm
                        lo, hi = (max(a[0], r[0]), min(b[0], r[2])) if a[0] < b[0] else (max(b[0], r[0]), min(a[0], r[2]))
                        if hi - lo > 1e-6:   # edge parameter runs from a, whatever the edge direction
                            cuts.append((*sorted((abs(lo - a[0]), abs(hi - a[0]))), z0, z1))
                elif ax == "y" and abs(dx) < 1e-9:
                    if abs(a[0] - r[0]) < 2e-4 and nx < 0 or abs(a[0] - r[2]) < 2e-4 and nx > 0:
                        lo, hi = (max(a[1], r[1]), min(b[1], r[3])) if a[1] < b[1] else (max(b[1], r[1]), min(a[1], r[3]))
                        if hi - lo > 1e-6:
                            cuts.append((*sorted((abs(lo - a[1]), abs(hi - a[1]))), z0, z1))
            cuts.sort()
            pw, ph = max(2, int(math.ceil(L / TW))), int(math.ceil(CEIL / TW))
            u = (dx / L, dy / L, 0.0)
            v = (0.0, 0.0, 1.0)
            nrm = (nx, ny, 0.0)
            pi = add_patch((a[0], a[1], 0.0), u, v, L, CEIL, nrm, pw, ph)
            cur = 0.0
            for s0, s1, z0, z1 in cuts:
                if s0 - cur > 1e-3:   # 1 mm: slivers come from the 0.1 mm rounding of the outline
                    add_quad("w", (a[0] + u[0] * cur, a[1] + u[1] * cur, 0.0), u, v, s0 - cur, CEIL, nrm, pw, ph, (cur / L, s0 / L, 0.0, 1.0), pi)
                if z0 > 1e-6:
                    add_quad("w", (a[0] + u[0] * s0, a[1] + u[1] * s0, 0.0), u, v, s1 - s0, z0, nrm, pw, ph, (s0 / L, s1 / L, 0.0, z0 / CEIL), pi)
                if CEIL - z1 > 1e-6:
                    add_quad("w", (a[0] + u[0] * s0, a[1] + u[1] * s0, z1), u, v, s1 - s0, CEIL - z1, nrm, pw, ph, (s0 / L, s1 / L, z1 / CEIL, 1.0), pi)
                cur = s1
            if L - cur > 1e-3:
                add_quad("w", (a[0] + u[0] * cur, a[1] + u[1] * cur, 0.0), u, v, L - cur, CEIL, nrm, pw, ph, (cur / L, 1.0, 0.0, 1.0), pi)

    for name, r, ax, z0, z1 in ops:  # reveals: sill, head, two jambs
        x0, y0, x1, y1 = r
        if ax == "x":
            if z0 > 1e-6:   # doors have no sill; their threshold is a floor strip
                add_quad("r", (x0, y0, z0), (1, 0, 0), (0, 1, 0), x1 - x0, y1 - y0, (0, 0, 1), max(2, math.ceil((x1 - x0) / TW)), max(2, math.ceil((y1 - y0) / TW)))
            add_quad("r", (x0, y0, z1), (0, 1, 0), (1, 0, 0), y1 - y0, x1 - x0, (0, 0, -1), max(2, math.ceil((y1 - y0) / TW)), max(2, math.ceil((x1 - x0) / TW)))
            add_quad("r", (x0, y0, z0), (0, 1, 0), (0, 0, 1), y1 - y0, z1 - z0, (1, 0, 0), max(2, math.ceil((y1 - y0) / TW)), max(2, math.ceil((z1 - z0) / TW)))
            add_quad("r", (x1, y1, z0), (0, -1, 0), (0, 0, 1), y1 - y0, z1 - z0, (-1, 0, 0), max(2, math.ceil((y1 - y0) / TW)), max(2, math.ceil((z1 - z0) / TW)))
        else:
            if z0 > 1e-6:
                add_quad("r", (x0, y0, z0), (0, 1, 0), (-1, 0, 0), y1 - y0, x1 - x0, (0, 0, 1), max(2, math.ceil((y1 - y0) / TW)), max(2, math.ceil((x1 - x0) / TW)))
            add_quad("r", (x0, y0, z1), (1, 0, 0), (0, 1, 0), x1 - x0, y1 - y0, (0, 0, -1), max(2, math.ceil((x1 - x0) / TW)), max(2, math.ceil((y1 - y0) / TW)))
            add_quad("r", (x0, y0, z0), (1, 0, 0), (0, 0, 1), x1 - x0, z1 - z0, (0, 1, 0), max(2, math.ceil((x1 - x0) / TW)), max(2, math.ceil((z1 - z0) / TW)))
            add_quad("r", (x1, y1, z0), (-1, 0, 0), (0, 0, 1), x1 - x0, z1 - z0, (0, -1, 0), max(2, math.ceil((x1 - x0) / TW)), max(2, math.ceil((z1 - z0) / TW)))

    order = sorted(range(len(rects)), key=lambda i: -rects[i][1])
    x, y, shelf = 1, 1, 0
    for i in order:
        pw, ph = rects[i][0], rects[i][1]
        if x + pw + 1 > ATLAS_W:
            x, y, shelf = 1, y + shelf + 2, 0
        if ph > shelf:
            shelf = ph
        patches[i]["r"] = [x, y, pw, ph]
        x += pw + 2
    atlas_h = 1
    while atlas_h < y + shelf + 1:
        atlas_h *= 2
    for q in quads:
        px_, py_, pw, ph = patches[q["p"]]["r"]
        sub = q.pop("sub")
        if sub is None:
            sub = (0.0, 1.0, 0.0, 1.0)
        ua, ub, va, vb = sub   # va/vb are fractions of the ceiling height measured from the floor
        q["uv"] = [round((px_ + ua * pw) / ATLAS_W, 5), round(1 - (py_ + (1 - va) * ph) / atlas_h, 5),
                   round((px_ + ub * pw) / ATLAS_W, 5), round(1 - (py_ + (1 - va) * ph) / atlas_h, 5),
                   round((px_ + ub * pw) / ATLAS_W, 5), round(1 - (py_ + (1 - vb) * ph) / atlas_h, 5),
                   round((px_ + ua * pw) / ATLAS_W, 5), round(1 - (py_ + (1 - vb) * ph) / atlas_h, 5)]

    fmap = {"x0": bx0, "y0": by0, "w": W * res, "h": H * res, "tw": int(math.ceil(W * res / TF)), "th": int(math.ceil(H * res / TF))}
    cmap = {"x0": bx0, "y0": by0, "w": W * res, "h": H * res, "tw": int(math.ceil(W * res / TC)), "th": int(math.ceil(H * res / TC))}

    strips = [{"id": "P%02d" % (i + 1), "rect": [round(v, 4) for v in r], "floor": "wood", "ceil": True} for i, (_, r) in enumerate(passages)]
    strips += [{"id": "S%02d" % (i + 1), "rect": [round(v, 4) for v in s_], "floor": "wood", "ceil": True} for i, s_ in enumerate(splits)]
    strips += [{"id": n, "rect": [round(v, 4) for v in r], "floor": "wood", "ceil": False} for n, r in sorted(doors.items())]

    # floor coverage: rooms + strips must tile everything inside the outer wall line
    cov = Image.new("L", (W, H), 0)
    cd = ImageDraw.Draw(cov)
    for rm in rooms:
        for poly in rm["polys"]:
            cd.polygon([((x - bx0) / res, H - (y - by0) / res) for x, y in poly], fill=255)
    for s_ in strips:
        r = s_["rect"]
        cd.rectangle([(r[0] - bx0) / res, H - (r[3] - by0) / res, (r[2] - bx0) / res, H - (r[1] - by0) / res], fill=255)
    got = np.array(cov)[::-1] > 0   # PIL rows run top-down, the masks bottom-up
    want = np.ones((H, W), dtype=bool)
    for r in list(walls.values()) + list(windows.values()):
        block(want, r)
    inner = np.zeros((H, W), dtype=bool)
    im2 = Image.new("L", (W, H), 0)
    ImageDraw.Draw(im2).polygon([((x - bx0) / res, H - (y - by0) / res) for x, y in outer], fill=255)
    inner = np.array(im2)[::-1] > 0
    want &= ndimage.binary_erosion(inner, iterations=2)   # ignore the fill rule along the outer boundary
    missing = want & ~got
    extra = got & ~want
    core_missing = missing & ~ndimage.binary_dilation(got, iterations=2)
    core_extra = extra & ~ndimage.binary_dilation(want, iterations=2)
    print("floor coverage: want %.2f m2, got %.2f m2, IoU %.4f, core missing %.3f m2, core extra %.3f m2" % (want.sum() * res * res, got.sum() * res * res, (want & got).sum() / (want | got).sum(), core_missing.sum() * res * res, core_extra.sum() * res * res))
    lab_, n_ = ndimage.label(core_missing)
    holes_ = []
    for k_ in range(1, n_ + 1):
        m_ = lab_ == k_
        a_ = float(m_.sum()) * res * res
        if a_ >= 0.01:
            ys_, xs_ = np.nonzero(m_)
            holes_.append((round(a_, 3), [round(bx0 + xs_.min() * res, 2), round(by0 + ys_.min() * res, 2), round(bx0 + xs_.max() * res, 2), round(by0 + ys_.max() * res, 2)]))
    holes_.sort(reverse=True)
    print("  core missing components (m2, bbox)", holes_[:8])
    for nm_, mm_ in (("missing", core_missing), ("extra", core_extra)):
        if mm_.any():
            ys_, xs_ = np.nonzero(mm_)
            print("  core", nm_, "bbox m", [round(bx0 + xs_.min() * res, 2), round(by0 + ys_.min() * res, 2), round(bx0 + xs_.max() * res, 2), round(by0 + ys_.max() * res, 2)])

    house = {
        "meta": {"name": spec["name"], "units": "m", "north": spec.get("north", "+Y"), "source": source_name, "note": note,
                 "display": {"fill": spec.get("display", {}).get("fill", 0.018), "exposure": spec.get("display", {}).get("exposure")}},
        "ceiling": CEIL, "doorH": DOOR_H, "sill": SILL, "winH": WIN_H,
        "bbox": [round(v, 4) for v in bbox],
        "solids": [{"id": n, "kind": "added" if items[n].get("added") else items[n]["cat"], "rect": [round(v, 4) for v in r]} for n, r in sorted(walls.items())],
        "windows": [{"id": n, "rect": [round(v, 4) for v in r], "axis": axis(r), "z0": zr[n][0], "z1": zr[n][1]} for n, r in sorted(windows.items())],
        "doors": [{"id": n, "rect": [round(v, 4) for v in r], "axis": axis(r), "z0": zr[n][0], "z1": zr[n][1]} for n, r in sorted(doors.items())],
        "passages": [{"id": "P%02d" % (i + 1), "name": nm, "rect": [round(v, 4) for v in r]} for i, (nm, r) in enumerate(passages)]
                    + ([{"id": "P%02d" % (len(passages) + 1), "name": dg["name"], "seg": [round(v, 4) for v in diag[0] + diag[1]]}] if diag else []),
        "fixtures": [{"id": n, "label": FX.get(n, {}).get("label", n), "rect": [round(v, 4) for v in r], "h": FX.get(n, {}).get("h", 0.9)} for n, r in sorted(fixtures.items())],
        "strips": strips, "rooms": rooms, "routes": routes, "entrance": [round(entrance[0], 3), round(entrance[1], 3)],
        "cap": {"outer": [[round(x_, 4), round(y_, 4)] for x_, y_ in outer], "holes": [[[round(x_, 4), round(y_, 4)] for x_, y_ in h] for h in holes]},
        "quads": quads, "patches": patches,
        "lm": {"atlas": {"w": ATLAS_W, "h": atlas_h}, "floor": fmap, "ceil": cmap},
    }
    with open(os.path.join(out_dir, "data", "house.json"), "w", encoding="utf-8") as f:
        json.dump(house, f, ensure_ascii=False, separators=(",", ":"))

    # ---- report ---------------------------------------------------------------------------
    print("walls+columns", len(walls), "| windows", len(windows), "| doors", len(doors), "| passages", len(passages) + 1, "| fixtures", len(fixtures))
    print("bbox m", [round(v, 3) for v in bbox], "size", [round(bbox[2] - bbox[0], 3), round(bbox[3] - bbox[1], 3)])
    tot = 0.0
    for rm in rooms:
        tot += rm["area"]
        print("room %-6s %-6s area %6.2f m2 (%5.2f 坪) clear %.2f x %.2f  polys %d  route %.1f m" % (rm["id"], rm["name"], rm["area"], rm["ping"], rm["clear"][0], rm["clear"][1], len(rm["polys"]), routes[rm["id"]]["length"]))
    print("total interior %.2f m2 (%.2f 坪)" % (tot, tot / PING))
    for c in comps:
        if abs(c["area"] - c["area_raster"]) / c["area_raster"] > 0.01:
            print("WARN area mismatch", c["room"], c["area"], c["area_raster"])
    print("inner face length m", round(inner_len, 2))
    print("quads", len(quads), "atlas", ATLAS_W, "x", atlas_h, "floor map", fmap["tw"], "x", fmap["th"], "ceil map", cmap["tw"], "x", cmap["th"])
    print("house.json bytes", os.path.getsize(os.path.join(out_dir, "data", "house.json")))

    # ---- dimensioned plan -------------------------------------------------------------------
    S = 200.0
    ml, mr, mt, mb = 2.6, 1.6, 2.4, 2.9
    IW, IH = int((bbox[2] - bbox[0] + ml + mr) * S), int((bbox[3] - bbox[1] + mt + mb) * S)
    img = Image.new("RGB", (IW, IH), (255, 255, 255))
    dr = ImageDraw.Draw(img, "RGBA")
    missing_glyphs = set()

    def check(s, size):
        f = font(size)
        nd = f.getmask("\uffff").getbbox()
        for ch in s:
            if ch != " " and f.getmask(ch).getbbox() == nd:
                missing_glyphs.add(ch)

    def P(x, y):
        return ((x - bbox[0] + ml) * S, (bbox[3] - y + mt) * S)

    def box(r, fill, outline=None, width=1):
        dr.rectangle([P(r[0], r[3]), P(r[2], r[1])], fill=fill, outline=outline, width=width)

    def text(x, y, s, size, fill=(30, 30, 30, 255), anchor="mm"):
        check(s, size)
        dr.text(P(x, y), s, fill=fill, font=font(size), anchor=anchor)

    tint = {"wood": (250, 240, 222, 255), "tile": (232, 238, 242, 255)}
    for rm in rooms:
        for poly in rm["polys"]:
            dr.polygon([P(x, y) for x, y in poly], fill=tint[rm["floor"]])
    for s_ in strips:
        box(s_["rect"], tint[s_["floor"]])
    for n, r in fixtures.items():
        box(r, (214, 236, 214, 255), (90, 150, 90, 255), 2)
    for n, r in walls.items():
        box(r, (47, 47, 47, 255) if items[n]["cat"] == "wall" else (17, 17, 17, 255))
    for n in added_ids:
        box(R[n], (192, 57, 43, 255))
    for n, r in windows.items():
        box(r, (59, 130, 246, 255))
        if axis(r) == "x":
            dr.line([P((r[0] + r[2]) / 2, r[1]), P((r[0] + r[2]) / 2, r[3])], fill=(255, 255, 255, 255), width=3)
        else:
            dr.line([P(r[0], (r[1] + r[3]) / 2), P(r[2], (r[1] + r[3]) / 2)], fill=(255, 255, 255, 255), width=3)
    for n, r in doors.items():
        box(r, (245, 158, 11, 255))
    for nm, r in passages:
        dr.rectangle([P(r[0], r[3]), P(r[2], r[1])], outline=(245, 158, 11, 255), width=2)
    if diag:
        dr.line([P(*diag[0]), P(*diag[1])], fill=(245, 158, 11, 255), width=3)

    def dim(x0, y0, x1, y1, label, off=0.0, col=(30, 64, 175, 255), size=24, t=0.5):
        ax, ay = P(x0, y0)
        bx, by = P(x1, y1)
        dr.line([(ax, ay), (bx, by)], fill=col, width=2)
        d = math.hypot(bx - ax, by - ay) or 1
        ux, uy = (bx - ax) / d, (by - ay) / d
        for qx, qy in ((ax, ay), (bx, by)):
            dr.line([(qx - uy * 9, qy + ux * 9), (qx + uy * 9, qy - ux * 9)], fill=col, width=2)
        mx, my = ax + (bx - ax) * t - uy * off, ay + (by - ay) * t + ux * off
        tw = dr.textlength(label, font=font(size))
        dr.rectangle([mx - tw / 2 - 5, my - size / 2 - 4, mx + tw / 2 + 5, my + size / 2 + 6], fill=(255, 255, 255, 235))
        check(label, size)
        dr.text((mx, my), label, fill=col, font=font(size), anchor="mm")

    blocks = []
    for rm in rooms:
        cx, cy = rm["label"]
        cw, cd = rm["clear"]
        x0, x1, y0, y1 = cx - cw / 2, cx + cw / 2, cy - cd / 2, cy + cd / 2
        s1 = int(max(26, min(40, 40 * min(1.0, cw / 2.2))))
        s2 = int(s1 * 0.68)
        if cd < 2.5:
            lines = [(rm["name"], s1), ("%.2f %s，%.2f 坪" % (rm["area"], AREA, rm["ping"]), s2)]
        else:
            lines = [(rm["name"], s1), ("%.2f %s" % (rm["area"], AREA), s2), ("%.2f 坪" % rm["ping"], s2)]
        bw = max(dr.textlength(s_, font=font(sz)) for s_, sz in lines) / S
        bx, by = x0 + 0.56 * cw, y0 + (0.62 if cd < 2.5 else 0.70) * cd
        tdim = 0.25 if cd < 1.8 else 0.40
        obs = list(fixtures.values()) + [(x0 + 0.23, y0 + tdim * cd - 0.07, x0 + 0.63, y0 + tdim * cd + 0.07)]
        for _ in range(5):
            top = by + 0.5 * s1 / S
            bot = by - (0.5 * s1 + (len(lines) - 1) * 1.05 * s2 + 0.5 * s2) / S
            if not any(r[0] < bx + bw / 2 and r[2] > bx - bw / 2 and r[1] < top and r[3] > bot for r in obs):
                break
            by -= 0.25
        blocks.append((bx - bw / 2 - 0.05, bot - 0.03, bx + bw / 2 + 0.05, top + 0.03))
        blocks.append((x0 + cw / 2 - 0.2, y0 + 0.23, x0 + cw / 2 + 0.2, y0 + 0.37))
        blocks.append((x0 + 0.23, y0 + tdim * cd - 0.07, x0 + 0.63, y0 + tdim * cd + 0.07))
        dim(x0, y0 + 0.18, x1, y0 + 0.18, "%.2f m" % cw, off=-24, size=22)
        dim(x0 + 0.18, y0, x0 + 0.18, y1, "%.2f m" % cd, off=50, size=22, t=tdim)
        for k, (s_, sz) in enumerate(lines):
            text(bx, by - k * 1.05 * s2 / S - (0.5 * (s1 - s2) / S if k else 0), s_, sz)
    for n, r in list(windows.items()) + list(doors.items()):
        col = (30, 64, 175, 255) if n.startswith("V") else (160, 90, 0, 255)
        lab = "%s %d" % (n, round(((r[2] - r[0]) if axis(r) == "x" else (r[3] - r[1])) * 1000))
        if axis(r) == "x":
            text((r[0] + r[2]) / 2, r[1] - 0.22 if r[1] < 1 else r[3] + 0.22, lab, 20, col)
        else:
            ym = (r[1] + r[3]) / 2
            sides = [r[0] - 0.42, r[2] + 0.42] if r[0] < 0 else [r[2] + 0.42, r[0] - 0.42]
            xm, ym2 = sides[0], ym
            for cand, cy_ in [(s_, ym) for s_ in sides] + [(sides[0], r[3] + 0.2), (sides[0], r[1] - 0.2), (sides[1], r[3] + 0.2), (sides[1], r[1] - 0.2)]:
                if not any(b[0] < cand + 0.35 and b[2] > cand - 0.35 and b[1] < cy_ + 0.1 and b[3] > cy_ - 0.1 for b in blocks):
                    xm, ym2 = cand, cy_
                    break
            text(xm, ym2, lab, 20, col)
    for n, r in fixtures.items():
        text((r[0] + r[2]) / 2, (r[1] + r[3]) / 2, FX.get(n, {}).get("label", n), 18, (40, 100, 40, 255))
    for n in added_ids:
        text((R[n][0] + R[n][2]) / 2, R[n][1] - 0.2, "%s 新增" % n, 20, (192, 57, 43, 255))

    ch = spec.get("chain", {})
    south = sorted([(r[0], r[2]) for n, r in list(walls.items()) + list(windows.items())
                    if items[n]["cat"] in ("wall", "window") and axis(r) == "x" and abs((r[1] + r[3]) / 2 - ch.get("y", 0.0)) < ch.get("tol", 0.2)])
    # the chain spans the whole building: the left pier starts at the column's outer face, the right one ends at the east wall's outer face
    south[0] = (bbox[0], south[0][1])
    south[-1] = (south[-1][0], bbox[2])
    holes_ = [(round(a_[1], 3), round(b_[0], 3)) for a_, b_ in zip(south, south[1:]) if b_[0] - a_[1] > 1e-3]
    if holes_:
        print("WARN the dimension chain has gaps:", holes_)
    yd = bbox[1] - 0.95
    chain = [round((b - a) * 1000) for a, b in south]
    for (a, b), lab in zip(south, chain):
        dim(a, yd, b, yd, "%d" % lab, off=-24, col=(60, 60, 60, 255), size=20)
    dim(bbox[0], yd - 0.55, bbox[2], yd - 0.55, "%d" % sum(chain), off=-26, col=(60, 60, 60, 255), size=24)   # overall width = sum of the chain
    xd = bbox[0] - 0.9
    dim(xd, bbox[1], xd, bbox[3], "%d" % round((bbox[3] - bbox[1]) * 1000), off=-60, col=(60, 60, 60, 255), size=24)

    check(head, 64)
    check(sub_txt, 28)
    dr.text((60, 40), head, fill=(20, 20, 20, 255), font=font(64))
    dr.text((60, 130), sub_txt, fill=(80, 80, 80, 255), font=font(28))
    lx, ly = 60, 200
    legend = [("牆／柱", (47, 47, 47, 255))]
    if added_ids:
        legend.append(("新增牆 " + "、".join(added_ids), (192, 57, 43, 255)))
    legend += [("窗", (59, 130, 246, 255)), ("門", (245, 158, 11, 255)), ("未標記開口（可通行）", (245, 158, 11, 255)), ("固定廚衛", (214, 236, 214, 255)), ("木地板", (250, 240, 222, 255)), ("地磚", (232, 238, 242, 255))]
    for name, col in legend:
        check(name, 26)
        dr.rectangle([lx, ly, lx + 30, ly + 22], fill=col, outline=(120, 120, 120, 255))
        dr.text((lx + 40, ly - 2), name, fill=(40, 40, 40, 255), font=font(26))
        lx += 60 + dr.textlength(name, font=font(26)) + 30
    nx_, ny_ = IW - 190, 230
    dr.polygon([(nx_, ny_ - 70), (nx_ - 26, ny_ + 30), (nx_, ny_ + 10), (nx_ + 26, ny_ + 30)], fill=(30, 30, 30, 255))
    dr.text((nx_, ny_ + 62), "北", fill=(30, 30, 30, 255), font=font(34), anchor="mm")
    sx, sy = IW - 560, IH - 90
    dr.line([(sx, sy), (sx + S, sy)], fill=(20, 20, 20, 255), width=6)
    dr.text((sx + S + 16, sy), "1 m", fill=(20, 20, 20, 255), font=font(30), anchor="lm")
    check(foot, 24)
    dr.text((60, IH - 70), foot, fill=(110, 110, 110, 255), font=font(24))
    img.save(os.path.join(out_dir, "dist", "plan-dimensioned.png"))
    print("plan", img.size, "font", FONT, "missing glyphs", sorted(missing_glyphs))
    if missing_glyphs:
        raise SystemExit("the plan font has no glyph for " + "".join(sorted(missing_glyphs)) + ": change the text or add a font")


if __name__ == "__main__":
    main()
