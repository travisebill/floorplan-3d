#!/usr/bin/env python3
"""Read a FreeCAD .FCStd without FreeCAD: ZIP -> Document.xml + ASCII BRep shapes.

Usage: fcstd_probe.py FILE.FCStd OUT.png
Writes a top-view preview PNG and prints a JSON summary on stdout.
Only straight edges are used for the preview; curved edges are drawn as chords.
"""
import sys, json, math, zipfile, collections
import xml.etree.ElementTree as ET
from PIL import Image, ImageDraw, ImageFont


def parse_locations(lines, start):
    n = int(lines[start].split()[1])
    mats = [None]
    i = start + 1
    for _ in range(n):
        kind = lines[i].strip()
        i += 1
        if kind != "1":
            raise ValueError("composite location not supported: " + kind)
        vals = []
        while len(vals) < 12:
            vals += [float(x) for x in lines[i].split()]
            i += 1
        mats.append(vals)
    return mats


def parse_brp(text):
    lines = text.split("\n")
    mats = parse_locations(lines, next(k for k, l in enumerate(lines) if l.startswith("Locations")))
    ti = next(k for k, l in enumerate(lines) if l.startswith("TShapes"))
    n_shapes = int(lines[ti].split()[1])
    shapes, cur = [], None
    for l in lines[ti + 1:]:
        s = l.strip()
        if cur is None:
            if s == "":
                continue
            cur = [s]
        else:
            cur.append(s)
        if s.endswith("*"):
            shapes.append(cur)
            cur = None
    if len(shapes) != n_shapes:
        raise ValueError("TShapes count mismatch: header %d, parsed %d" % (n_shapes, len(shapes)))
    verts, edges, wires, faces = {}, {}, {}, {}
    for pos, sh in enumerate(shapes):
        idx = n_shapes - pos
        kind = sh[0]
        last = sh[-1]
        refs = [] if last == "*" else last.replace("*", "").split()
        pairs = [(int(refs[k]), int(refs[k + 1])) for k in range(0, len(refs) - 1, 2)]
        if kind == "Ve":
            verts[idx] = tuple(float(v) for v in sh[2].split()[:3])
        elif kind == "Ed":
            edges[idx] = pairs
        elif kind == "Wi":
            wires[idx] = pairs
        elif kind == "Fa":
            faces[idx] = pairs
    return mats, verts, edges, wires, faces


def xf(m, p):
    if m is None:
        return p
    x, y, z = p
    return (m[0] * x + m[1] * y + m[2] * z + m[3], m[4] * x + m[5] * y + m[6] * z + m[7], m[8] * x + m[9] * y + m[10] * z + m[11])


def vpoint(verts, mats, ref):
    vi, li = ref
    return xf(mats[li], verts[abs(vi)])


def face_loops(face_refs, wires, edges, verts, mats):
    """Return (loops, closed_ok). Each loop is a list of 3D points."""
    loops, ok = [], True
    for wi, wl in face_refs:
        segs = []
        for ei, el in wires.get(abs(wi), []):
            pr = edges.get(abs(ei), [])
            if len(pr) < 2:
                continue
            a, b = vpoint(verts, mats, pr[0]), vpoint(verts, mats, pr[1])
            segs.append((a, b) if ei > 0 else (b, a))
        if not segs:
            continue
        chain, used = [segs[0][0], segs[0][1]], {0}
        while len(used) < len(segs):
            last = chain[-1]
            nxt = None
            for k, (a, b) in enumerate(segs):
                if k in used:
                    continue
                if a == last:
                    nxt = (k, b)
                    break
                if b == last:
                    nxt = (k, a)
                    break
            if nxt is None:
                ok = False
                break
            used.add(nxt[0])
            chain.append(nxt[1])
        if chain[0] != chain[-1]:
            ok = False
        loops.append(chain[:-1] if chain[0] == chain[-1] else chain)
    return loops, ok


def min_area_rect(poly):
    best = None
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        ang = math.atan2(y2 - y1, x2 - x1)
        c, s = math.cos(-ang), math.sin(-ang)
        xs = [c * x - s * y for x, y in poly]
        ys = [s * x + c * y for x, y in poly]
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        if best is None or w * h < best[0]:
            best = (w * h, max(w, h), min(w, h), math.degrees(ang) % 180)
    return best[1], best[2], best[3]


def line_intervals(poly, y0):
    xs = []
    n = len(poly)
    for i in range(n):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % n]
        if (y1 <= y0 < y2) or (y2 <= y0 < y1):
            xs.append(x1 + (y0 - y1) * (x2 - x1) / (y2 - y1))
    xs.sort()
    return [(xs[k], xs[k + 1]) for k in range(0, len(xs) - 1, 2)]


CJK_FONTS = [
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Supplemental/Songti.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
]


def font(size, cjk=False):
    if cjk:
        for path in CJK_FONTS:
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()


def main():
    src, out_png = sys.argv[1], sys.argv[2]
    z = zipfile.ZipFile(src)
    root = ET.fromstring(z.read("Document.xml"))
    otypes = {o.get("name"): o.get("type") for o in root.find("Objects").findall("Object")}
    objs = {}
    for o in root.find("ObjectData").findall("Object"):
        d = {}
        for p in o.find("Properties"):
            k = list(p)
            d[p.get("name")] = k[0] if k else None
        objs[o.get("name")] = d

    def label(n):
        e = objs[n].get("Label")
        return e.get("value") if e is not None else n

    def cat(n):
        if n.startswith("W"):
            return "wall"
        if n.startswith("C"):
            return "column"
        if n.startswith("V"):
            return "opening_V"
        if n.startswith("D"):
            return "opening_D"
        return "fixture"

    items, problems = [], []
    for n, d in objs.items():
        if otypes[n] != "Part::Feature":
            continue
        shp = d.get("Shape")
        if shp is None:
            problems.append(n + ": no Shape")
            continue
        try:
            mats, verts, edges, wires, faces = parse_brp(z.read(shp.get("file")).decode("utf-8", "replace"))
            pts = [xf(mats[li], p) for p in verts.values() for li in [0]]
            loops_ok, tops, segs = True, [], []
            for fi, frefs in faces.items():
                loops, ok = face_loops(frefs, wires, edges, verts, mats)
                loops_ok = loops_ok and ok
                for lp in loops:
                    if len(lp) >= 3 and max(p[2] for p in lp) - min(p[2] for p in lp) < 0.01:
                        tops.append(lp)
            for ei, pr in edges.items():
                if len(pr) >= 2:
                    segs.append((vpoint(verts, mats, pr[0]), vpoint(verts, mats, pr[1])))
            allp = [vpoint(verts, mats, pr[0]) for pr in edges.values() if pr] + [vpoint(verts, mats, pr[1]) for pr in edges.values() if len(pr) > 1]
            bb = [min(p[k] for p in allp) for k in range(3)] + [max(p[k] for p in allp) for k in range(3)]
            items.append({"name": n, "label": label(n), "cat": cat(n), "bbox": bb, "tops": tops, "segs": segs,
                          "closed": loops_ok, "faces": len(faces), "edges": len(edges), "verts": len(verts),
                          "non_identity_loc": any(m is not None and any(abs(m[k] - (1.0 if k in (0, 5, 10) else 0.0)) > 1e-9 for k in range(12)) for m in mats)})
        except Exception as e:
            problems.append(n + ": " + repr(e))

    walls = [it for it in items if it["cat"] in ("wall", "column")]
    struct_bb = [min(it["bbox"][k] for it in walls) for k in range(3)] + [max(it["bbox"][k + 3] for it in walls) for k in range(3)]

    # LivingClearWidth sketch line
    lc = None
    for n, d in objs.items():
        if otypes[n] == "Sketcher::SketchObject":
            g = d.get("Geometry")
            for geo in list(g) if g is not None else []:
                for ch in geo:
                    if ch.tag == "LineSegment":
                        lc = (float(ch.get("StartX")), float(ch.get("StartY")), float(ch.get("EndX")), float(ch.get("EndY")))
    lc_gap = None
    if lc:
        y0 = lc[1]
        occ = []
        for it in walls:
            for tp in it["tops"]:
                for a, b in line_intervals([(p[0], p[1]) for p in tp], y0):
                    occ.append((a, b, it["name"]))
        left = max([o for o in occ if o[1] <= lc[0] + 1.0], default=None, key=lambda o: o[1])
        right = min([o for o in occ if o[0] >= lc[2] - 1.0], default=None, key=lambda o: o[0])
        if left and right:
            lc_gap = {"left_wall": left[2], "left_face_x": round(left[1], 1), "right_wall": right[2], "right_face_x": round(right[0], 1),
                      "gap_mm": round(right[0] - left[1], 1), "sketch_mm": round(lc[2] - lc[0], 1)}

    # ---- preview ----
    allbb = [min(it["bbox"][k] for it in items) for k in range(3)] + [max(it["bbox"][k + 3] for it in items) for k in range(3)]
    xmin, ymin, xmax, ymax = allbb[0], allbb[1], allbb[3], allbb[4]
    W, H, ml, mr, mt, mb = 1800, 1400, 90, 40, 130, 70
    s = min((W - ml - mr) / (xmax - xmin), (H - mt - mb) / (ymax - ymin))
    ox, oy = ml + ((W - ml - mr) - (xmax - xmin) * s) / 2, mt + ((H - mt - mb) - (ymax - ymin) * s) / 2

    def P(x, y):
        return (ox + (x - xmin) * s, oy + (ymax - y) * s)

    img = Image.new("RGB", (W, H), (250, 249, 246))
    dr = ImageDraw.Draw(img, "RGBA")
    f_small, f_mid, f_big = font(13), font(20, True), font(28, True)
    step = 1000.0
    gx = math.floor(xmin / step) * step
    while gx <= xmax:
        dr.line([P(gx, ymin), P(gx, ymax)], fill=(225, 222, 215, 255), width=1)
        dr.text((P(gx, ymin)[0] - 14, P(gx, ymin)[1] + 8), "%g" % (gx / 1000.0), fill=(120, 120, 120, 255), font=f_small)
        gx += step
    gy = math.floor(ymin / step) * step
    while gy <= ymax:
        dr.line([P(xmin, gy), P(xmax, gy)], fill=(225, 222, 215, 255), width=1)
        dr.text((P(xmin, gy)[0] - 46, P(xmin, gy)[1] - 8), "%g" % (gy / 1000.0), fill=(120, 120, 120, 255), font=f_small)
        gy += step

    fill = {"wall": (64, 64, 64, 255), "column": (20, 20, 20, 255), "fixture": (134, 197, 138, 230),
            "opening_V": (59, 130, 246, 150), "opening_D": (245, 158, 11, 170)}
    for c in ("fixture", "wall", "column", "opening_V", "opening_D"):
        for it in items:
            if it["cat"] != c:
                continue
            for tp in it["tops"]:
                dr.polygon([P(p[0], p[1]) for p in tp], fill=fill[c])
            if c in ("fixture", "opening_V", "opening_D") or not it["tops"]:
                for a, b in it["segs"]:
                    dr.line([P(a[0], a[1]), P(b[0], b[1])], fill=fill[c], width=2)
    f_tiny = font(11)
    ink = {"wall": (255, 255, 255, 255), "column": (255, 255, 255, 255), "opening_V": (10, 40, 110, 255),
           "opening_D": (110, 60, 0, 255), "fixture": (20, 60, 20, 255)}
    for it in items:
        cx = (it["bbox"][0] + it["bbox"][3]) / 2
        cy = (it["bbox"][1] + it["bbox"][4]) / 2
        tw = dr.textlength(it["name"], font=f_tiny)
        dr.text((P(cx, cy)[0] - tw / 2, P(cx, cy)[1] - 7), it["name"], fill=ink[it["cat"]], font=f_tiny)
    if lc:
        dr.line([P(lc[0], lc[1]), P(lc[2], lc[3])], fill=(220, 30, 30, 255), width=3)
        dr.text((P((lc[0] + lc[2]) / 2, lc[1])[0] - 40, P(0, lc[1])[1] - 26), "LivingClearWidth %d mm" % round(lc[2] - lc[0]), fill=(200, 20, 20, 255), font=f_mid)

    dr.text((ml, 24), "Jingmei-A5-existing-v01：直接從 .FCStd 讀出的俯視圖", fill=(30, 30, 30, 255), font=f_big)
    dr.text((ml, 66), "單位：公尺（格線每 1 m）｜座標為 FreeCAD 模型座標，X 向右、Y 向上", fill=(90, 90, 90, 255), font=f_mid)
    lx, ly = ml, 98
    for name, col in (("牆 W01–W33", fill["wall"]), ("柱 C01–C04", fill["column"]), ("開口 V01–V07", fill["opening_V"]), ("開口 D01–D04", fill["opening_D"]), ("固定廚衛", fill["fixture"])):
        dr.rectangle([lx, ly, lx + 22, ly + 16], fill=col)
        dr.text((lx + 30, ly - 3), name, fill=(40, 40, 40, 255), font=f_mid)
        lx += 30 + dr.textlength(name, font=f_mid) + 34
    bx, by = ml, H - 34
    dr.line([(bx, by), (bx + 1000 * s, by)], fill=(30, 30, 30, 255), width=4)
    dr.text((bx + 1000 * s + 8, by - 10), "1 m", fill=(30, 30, 30, 255), font=f_mid)
    img.save(out_png)

    summary = {
        "objects_read": len(items),
        "problems": problems,
        "all_loops_closed": all(it["closed"] for it in items),
        "structure_bbox_mm": [round(v, 1) for v in struct_bb],
        "structure_size_mm": [round(struct_bb[3] - struct_bb[0], 1), round(struct_bb[4] - struct_bb[1], 1), round(struct_bb[5] - struct_bb[2], 1)],
        "walls": [],
        "openings": [],
        "fixtures": [],
        "living_clear_width": lc_gap,
    }
    for it in sorted(items, key=lambda i: i["name"]):
        w = [round(it["bbox"][3] - it["bbox"][0], 1), round(it["bbox"][4] - it["bbox"][1], 1), round(it["bbox"][5] - it["bbox"][2], 1)]
        rec = {"name": it["name"], "size_xyz": w, "z": [round(it["bbox"][2], 1), round(it["bbox"][5], 1)]}
        if it["cat"] in ("wall", "column"):
            if it["tops"]:
                L, T, A = min_area_rect([(p[0], p[1]) for p in max(it["tops"], key=len)])
                rec.update({"len": round(L, 1), "thick": round(T, 1), "angle": round(A, 1), "corners": len(max(it["tops"], key=len))})
            summary["walls"].append(rec)
        elif it["cat"].startswith("opening"):
            summary["openings"].append(rec)
        else:
            summary["fixtures"].append(rec)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
