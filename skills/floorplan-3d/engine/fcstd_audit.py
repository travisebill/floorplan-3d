#!/usr/bin/env python3
"""Consistency audit of a FreeCAD plan: overlaps, gaps, enclosed rooms.

Usage: fcstd_audit.py FILE.FCStd OUT.png

Prints a JSON report and writes a raster map of solids / exterior / enclosed spaces. Openings count
as solid for enclosure, since the plan stores them in the wall gaps. Nothing here decides anything:
the report is the raw material for propose_unit.py and for the questions the user has to answer.
"""
import sys, os, json, math
import numpy as np
from scipy import ndimage
from PIL import Image, ImageDraw, ImageFont

sys.dont_write_bytecode = True          # the installed package is read-only: never write into it
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import planfile

PING = 3.305785
SOLID = ("wall", "column", "window", "door")
STRUCT = ("wall", "column")
OPENING = ("window", "door")


def ov(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return max(0.0, w) * max(0.0, h)


def gap(a, b):
    dx = max(0.0, max(a[0] - b[2], b[0] - a[2]))
    dy = max(0.0, max(a[1] - b[3], b[1] - a[3]))
    return math.hypot(dx, dy), dx, dy


def opening_ends(n, it, solids):
    r = it["rect"]
    horiz = (r[2] - r[0]) >= (r[3] - r[1])
    out = {}
    for side in ("lo", "hi"):
        best = None
        for m, s in solids.items():
            if m == n:
                continue
            q = s["rect"]
            if horiz:
                band = min(r[3], q[3]) - max(r[1], q[1])
                if band < 0.5 * (r[3] - r[1]):
                    continue
                d = (r[0] - q[2]) if side == "lo" else (q[0] - r[2])
            else:
                band = min(r[2], q[2]) - max(r[0], q[0])
                if band < 0.5 * (r[2] - r[0]):
                    continue
                d = (r[1] - q[3]) if side == "lo" else (q[1] - r[3])
            if d < -1.0:
                continue
            if best is None or d < best[1]:
                best = (m, d)
        out[side] = None if best is None else {"solid": best[0], "gap_mm": round(best[1], 1)}
    return out


def analyse(items):
    """-> the audit report; every rectangle is in millimetres."""
    solids = {n: it for n, it in items.items() if it["cat"] in SOLID and it["rect"] is not None}
    report = {"non_rectangular": [n for n, it in items.items() if it["rect"] is not None and not it["is_rect"]],
              "opening_ends": {}, "fixture_conflicts": [], "near_gaps": [], "rooms": [], "exterior": {}, "rects_m": {}}
    for n, it in items.items():
        if it["rect"] is None:
            continue
        if it["cat"] in OPENING:
            report["opening_ends"][n] = opening_ends(n, it, solids)
        elif it["cat"] == "fixture":
            for m, s in solids.items():
                a = ov(it["rect"], s["rect"])
                if a > 100.0:
                    report["fixture_conflicts"].append({"fixture": n, "solid": m, "overlap_m2": round(a / 1e6, 3)})

    names = sorted(solids)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            ar, br = solids[a]["rect"], solids[b]["rect"]
            if ov(ar, br) > 100.0:
                continue
            d, dx, dy = gap(ar, br)
            if 1.0 < d < 400.0:
                report["near_gaps"].append({"a": a, "b": b, "gap_mm": round(d, 1), "dx": round(dx, 1), "dy": round(dy, 1)})
    report["near_gaps"].sort(key=lambda g: g["gap_mm"])

    struct = {n: it for n, it in items.items() if it["cat"] in STRUCT and it["rect"] is not None}
    ops = {n: it for n, it in items.items() if it["cat"] in OPENING and it["rect"] is not None}
    report["unmarked_openings"] = []
    report["corridors"] = []
    sn = sorted(struct)
    for i, a in enumerate(sn):
        for b in sn[i + 1:]:
            ra, rb = struct[a]["rect"], struct[b]["rect"]
            ha = (ra[2] - ra[0]) >= (ra[3] - ra[1])
            hb = (rb[2] - rb[0]) >= (rb[3] - rb[1])
            xo = min(ra[2], rb[2]) - max(ra[0], rb[0])          # how far the two overlap in x
            yo = min(ra[3], rb[3]) - max(ra[1], rb[1])          # and in y
            if ha and hb and yo > 0 and xo <= 0:               # two slabs of one horizontal wall line
                width = -xo
                if yo < 0.5 * min(ra[3] - ra[1], rb[3] - rb[1]):
                    continue
                box = (min(ra[2], rb[2]), max(ra[1], rb[1]), max(ra[0], rb[0]), min(ra[3], rb[3]))
                axis = "x"
            elif (not ha) and (not hb) and xo > 0 and yo <= 0:  # two slabs of one vertical wall line
                width = -yo
                if xo < 0.5 * min(ra[2] - ra[0], rb[2] - rb[0]):
                    continue
                box = (max(ra[0], rb[0]), min(ra[3], rb[3]), min(ra[2], rb[2]), max(ra[1], rb[1]))
                axis = "y"
            elif ha and hb and xo > 0 and yo <= 0:             # two parallel walls with a space between them
                width = -yo
                if xo < 0.5 * min(ra[2] - ra[0], rb[2] - rb[0]):
                    continue
                box = (max(ra[0], rb[0]), min(ra[3], rb[3]), min(ra[2], rb[2]), max(ra[1], rb[1]))
                axis = "y"
            elif (not ha) and (not hb) and yo > 0 and xo <= 0:
                width = -xo
                if yo < 0.5 * min(ra[3] - ra[1], rb[3] - rb[1]):
                    continue
                box = (min(ra[2], rb[2]), max(ra[1], rb[1]), max(ra[0], rb[0]), min(ra[3], rb[3]))
                axis = "x"
            else:
                continue
            if not (300.0 <= width <= 2500.0):
                continue
            if any(ov(box, o["rect"]) > 0.5 * ov(box, box) for o in ops.values()):
                continue
            if any(ov(box, s["rect"]) > 500.0 for m, s in struct.items() if m not in (a, b)):
                continue                                        # another wall already fills this gap
            entry = {"between": [a, b], "width_mm": round(width, 1), "axis": axis, "box_m": [round(v / 1000, 3) for v in box]}
            if (ha and hb and yo > 0) or ((not ha) and (not hb) and xo > 0):
                report["unmarked_openings"].append(entry)       # a gap in a wall line
            elif min(box[2] - box[0], box[3] - box[1]) < 1200.0:
                report["corridors"].append(entry)               # a narrow space between two parallel walls: usually a room, sometimes a cut

    res, margin = 10.0, 500.0
    x0 = min(it["rect"][0] for it in solids.values()) - margin
    y0 = min(it["rect"][1] for it in solids.values()) - margin
    x1 = max(it["rect"][2] for it in solids.values()) + margin
    y1 = max(it["rect"][3] for it in solids.values()) + margin
    W, H = int(round((x1 - x0) / res)), int(round((y1 - y0) / res))
    grid = np.zeros((H, W), dtype=np.uint8)
    grow = 15.0  # closes slits up to ~30 mm between estimated segments
    for s in solids.values():
        r = s["rect"]
        grid[int(round((r[1] - grow - y0) / res)):int(round((r[3] + grow - y0) / res)), int(round((r[0] - grow - x0) / res)):int(round((r[2] + grow - x0) / res))] = 1
    labels, nlab = ndimage.label(grid == 0)
    ext = labels[0, 0]
    for k in range(1, nlab + 1):
        if k == ext:
            continue
        m = labels == k
        area = float(m.sum()) * res * res / 1e6
        if area < 0.05:
            continue
        ys, xs = np.nonzero(m)
        cx, cy = x0 + xs.mean() * res, y0 + ys.mean() * res
        report["rooms"].append({"id": "R%d" % (len(report["rooms"]) + 1), "area_m2": round(area, 2), "ping": round(area / PING, 2),
                                "center_m": [round(cx / 1000, 2), round(cy / 1000, 2)],
                                "bbox_m": [round((x0 + xs.min() * res) / 1000, 2), round((y0 + ys.min() * res) / 1000, 2), round((x0 + xs.max() * res) / 1000, 2), round((y0 + ys.max() * res) / 1000, 2)]})
    ext_area = float((labels == ext).sum()) * res * res / 1e6
    outside = (W * H * res * res / 1e6) - ((x1 - x0 - 2 * margin) * (y1 - y0 - 2 * margin) / 1e6)
    report["exterior"] = {"area_m2": round(ext_area, 2), "outside_margin_m2": round(outside, 2), "leak_m2": round(ext_area - outside, 2)}
    for n, it in sorted(items.items()):
        if it["rect"] is not None:
            report["rects_m"][n] = [round(v / 1000, 3) for v in it["rect"]]
    return report


def draw(items, report, out_png):
    solids = {n: it for n, it in items.items() if it["cat"] in SOLID and it["rect"] is not None}
    res, margin = 10.0, 500.0
    x0 = min(it["rect"][0] for it in solids.values()) - margin
    y0 = min(it["rect"][1] for it in solids.values()) - margin
    x1 = max(it["rect"][2] for it in solids.values()) + margin
    y1 = max(it["rect"][3] for it in solids.values()) + margin
    W, H = int(round((x1 - x0) / res)), int(round((y1 - y0) / res))
    grid = np.zeros((H, W), dtype=np.uint8)
    for s in solids.values():
        r = s["rect"]
        grid[int(round((r[1] - 15.0 - y0) / res)):int(round((r[3] + 15.0 - y0) / res)), int(round((r[0] - 15.0 - x0) / res)):int(round((r[2] + 15.0 - x0) / res))] = 1
    labels, nlab = ndimage.label(grid == 0)
    ext = labels[0, 0]
    pal = [(255, 236, 179), (200, 230, 201), (197, 202, 233), (255, 205, 210), (178, 235, 242), (248, 206, 140), (225, 190, 231), (220, 237, 200), (255, 218, 185), (190, 220, 255), (240, 240, 200), (255, 200, 220)]
    rgb = np.zeros((H, W, 3), dtype=np.uint8)
    rgb[grid == 1] = (50, 50, 50)
    rgb[labels == ext] = (205, 228, 246)
    for k in range(1, nlab + 1):
        if k == ext:
            continue
        m = labels == k
        rgb[m] = (235, 235, 235) if float(m.sum()) * res * res / 1e6 < 0.05 else pal[(k - 1) % len(pal)]
    img = Image.fromarray(rgb[::-1])
    dr = ImageDraw.Draw(img)
    try:
        f = ImageFont.load_default(size=24)
    except Exception:
        f = ImageFont.load_default()
    for r in report["rooms"]:
        px, py = (r["center_m"][0] * 1000 - x0) / res, H - (r["center_m"][1] * 1000 - y0) / res
        dr.text((px - 60, py - 12), "%s %.1f m2" % (r["id"], r["area_m2"]), fill=(20, 20, 20), font=f)
    for n, it in solids.items():
        if it["cat"] not in OPENING:
            continue
        r = it["rect"]
        dr.rectangle([(r[0] - x0) / res, H - (r[3] - y0) / res, (r[2] - x0) / res, H - (r[1] - y0) / res],
                     fill=(59, 130, 246) if it["cat"] == "window" else (245, 158, 11))
    img.save(out_png)


def main():
    src, out_png = sys.argv[1], sys.argv[2]
    plan = planfile.load(src)
    problems = planfile.check(plan)
    for w in problems["warnings"]:
        print("WARN", w, file=sys.stderr)
    if problems["errors"]:
        raise SystemExit("the plan does not match the input contract: " + "; ".join(problems["errors"]))
    report = analyse(plan["items"])
    draw(plan["items"], report, out_png)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
