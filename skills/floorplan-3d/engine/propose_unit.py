#!/usr/bin/env python3
"""Draft a unit spec from a FreeCAD plan, or recompute the room seeds of a spec already worked on.

Usage: propose_unit.py FILE.FCStd OUT.json [AUDIT.png] [SPEC.json]

Without SPEC.json this writes a draft: what the file already says, plus a todo list of the decisions
a person has to make. A draft is not buildable - build_house.py refuses a spec whose status is not
"confirmed".

With SPEC.json the output is that same spec with its room seeds recomputed from its own passages,
splits and diagonal, so a room keeps its name in the space nearest to its old seed. Everything else
in the spec is left as it was.
"""
import sys, os, json, math
import numpy as np
from scipy import ndimage

sys.dont_write_bytecode = True          # the installed package is read-only: never write into it
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import planfile
import fcstd_audit as audit
import build_house as bh


def flat_mask(solids, grow=0.3, res=0.01):
    """A raster that is True inside the flat: solid, or free space the outside cannot reach.

    The solids are grown only to find the enclosure, so slits and gaps up to 2 * grow in the outer
    wall do not leak the inside to the outside; the grown halo itself does not count as inside. A
    plan whose outer wall has a wider unmarked opening still leaks, which is why the entrance is
    only ever a proposal.
    """
    xs = [r[0] for r in solids] + [r[2] for r in solids]
    ys = [r[1] for r in solids] + [r[3] for r in solids]
    bx0, by0, bx1, by1 = min(xs) - 1.0, min(ys) - 1.0, max(xs) + 1.0, max(ys) + 1.0
    W, H = int(round((bx1 - bx0) / res)), int(round((by1 - by0) / res))
    grown = np.zeros((H, W), dtype=bool)
    solid = np.zeros((H, W), dtype=bool)
    for r in solids:
        c0, c1 = int(round((r[0] - bx0) / res)), int(round((r[2] - bx0) / res))
        r0, r1 = int(round((r[1] - by0) / res)), int(round((r[3] - by0) / res))
        solid[max(r0, 0):max(r1, 0), max(c0, 0):max(c1, 0)] = True
        c0, c1 = int(round((r[0] - grow - bx0) / res)), int(round((r[2] + grow - bx0) / res))
        r0, r1 = int(round((r[1] - grow - by0) / res)), int(round((r[3] + grow - by0) / res))
        grown[max(r0, 0):max(r1, 0), max(c0, 0):max(c1, 0)] = True
    labels, _ = ndimage.label(~grown)
    inside = ((labels != labels[0, 0]) & ~grown) | solid
    return inside, bx0, by0, res


def exterior_side(d, mask):
    """+1 / -1 when exactly one side of the door is outside the flat, 0 when both are inside."""
    inside, bx0, by0, res = mask
    cx, cy = (d[0] + d[2]) / 2, (d[1] + d[3]) / 2
    a, b = ((cx, cy - 0.5), (cx, cy + 0.5)) if (d[2] - d[0]) >= (d[3] - d[1]) else ((cx - 0.5, cy), (cx + 0.5, cy))

    def cell(p):
        c, r = int(round((p[0] - bx0) / res)), int(round((p[1] - by0) / res))
        return bool(inside[r, c]) if 0 <= r < inside.shape[0] and 0 <= c < inside.shape[1] else False

    ia, ib = cell(a), cell(b)
    return 1 if ib and not ia else -1 if ia and not ib else 0


def facing(ra, rb):
    """The corner of ra nearest to rb and the corner of rb nearest to ra."""
    ca = (min(max(rb[0], ra[0]), ra[2]), min(max(rb[1], ra[1]), ra[3]))
    cb = (min(max(ra[0], rb[0]), rb[2]), min(max(ra[1], rb[1]), rb[3]))
    return ca, cb


def guess_height(name):
    s = name.lower()
    return 0.42 if ("wc" in s or "toilet" in s) else 0.82 if ("basin" in s or "sink" in s) else 0.55 if ("tub" in s or "bath" in s) else 0.90


def room_seeds(solids, blocks, segs=(), res=0.01):
    """Enclosed spaces once the openings are closed: one seed per space, nearest cell to its centroid.

    blocks are rectangles (openings and splits), segs are slanted openings, blocked as a 2 cm strip.
    """
    xs = [r[0] for r in solids] + [r[2] for r in solids]
    ys = [r[1] for r in solids] + [r[3] for r in solids]
    bx0, by0, bx1, by1 = min(xs) - 0.5, min(ys) - 0.5, max(xs) + 0.5, max(ys) + 0.5
    W, H = int(round((bx1 - bx0) / res)), int(round((by1 - by0) / res))
    free = np.ones((H, W), dtype=bool)
    for r in list(solids) + list(blocks):
        c0, c1 = int(round((r[0] - bx0) / res)), int(round((r[2] - bx0) / res))
        r0, r1 = int(round((r[1] - by0) / res)), int(round((r[3] - by0) / res))
        free[max(r0, 0):max(r1, 0), max(c0, 0):max(c1, 0)] = False
    for a, b in segs:
        for k in range(400):
            t = k / 399.0
            c, r = int(round((a[0] + (b[0] - a[0]) * t - bx0) / res)), int(round((a[1] + (b[1] - a[1]) * t - by0) / res))
            free[max(r - 1, 0):r + 2, max(c - 1, 0):c + 2] = False
    labels, nlab = ndimage.label(free)
    ext = labels[0, 0]
    out = []
    for k in range(1, nlab + 1):
        if k == ext:
            continue
        m = labels == k
        area = float(m.sum()) * res * res
        if area < 0.5:
            continue
        ys_, xs_ = np.nonzero(m)
        i = int(np.argmin((ys_ - ys_.mean()) ** 2 + (xs_ - xs_.mean()) ** 2))
        out.append({"seed": [round(float(bx0 + (xs_[i] + 0.5) * res), 2), round(float(by0 + (ys_[i] + 0.5) * res), 2)], "area_m2": round(area, 2)})
    return out


def name_rooms(seeds, given_rooms):
    """The given rooms in their own order, each moved to the space nearest its old seed; unnamed spaces follow."""
    rooms, owner, unnamed = [], {}, 0
    for g in given_rooms:
        i = min(range(len(seeds)), key=lambda k: (seeds[k]["seed"][0] - g["seed"][0]) ** 2 + (seeds[k]["seed"][1] - g["seed"][1]) ** 2)
        if i in owner:
            print("WARN %s and %s are both nearest to the space at %s: add a cut between them" % (owner[i], g["name"], seeds[i]["seed"]))
        owner[i] = g["name"]
        rooms.append({"name": g["name"], "seed": seeds[i]["seed"], "floor": g.get("floor", "wood")})
    for i, s in enumerate(seeds):
        if i not in owner:
            rooms.append({"name": "房間 %d" % (len(rooms) + 1), "seed": s["seed"], "floor": "wood"})
            unnamed += 1
    return rooms, unnamed


def main():
    src, out = sys.argv[1], sys.argv[2]
    rest = sys.argv[3:]
    audit_png = next((a for a in rest if not a.endswith(".json")), None)
    given_path = next((a for a in rest if a.endswith(".json")), None)
    plan = planfile.load(src)
    problems = planfile.check(plan)
    for w in problems["warnings"]:
        print("WARN", w)
    if problems["errors"]:
        raise SystemExit("the plan does not match the input contract: " + "; ".join(problems["errors"]))
    items = plan["items"]
    report = audit.analyse(items)
    if audit_png:
        audit.draw(items, report, audit_png)

    rects_m = {n: tuple(v / 1000.0 for v in it["rect"]) for n, it in items.items() if it["rect"] is not None}
    solids = [rects_m[n] for n, it in items.items() if it["cat"] in ("wall", "column", "window", "door")]
    loops = bh.union_loops(solids)
    outer = max(loops, key=lambda l: abs(bh.poly_area(l)))
    mask = flat_mask(solids)
    doors = {n: rects_m[n] for n, it in items.items() if it["cat"] == "door"}
    ext_doors = sorted(n for n, d in doors.items() if exterior_side(d, mask))
    entrance = ext_doors[0] if len(ext_doors) == 1 else max(ext_doors, key=lambda n: doors[n][2] - doors[n][0] + doors[n][3] - doors[n][1]) if ext_doors else None

    given = json.load(open(given_path, encoding="utf-8")) if given_path else None

    if given:                                   # reseed: keep every decision, recompute the room seeds
        fixed = dict(rects_m)
        for fx in given.get("fixes", []):
            fixed[fx["id"]] = tuple(fx["rect"])
        solids = [fixed[n] for n, it in items.items() if it["cat"] in ("wall", "column", "window", "door")]
        solids += [fixed[fx["id"]] for fx in given.get("fixes", []) if fx["id"] not in items]   # walls the spec adds
        blocks = [tuple(p["rect"]) for p in given.get("passages", [])] + [tuple(s["rect"]) for s in given.get("splits", [])]
        segs = []
        if given.get("diagonal"):
            sg = given["diagonal"]["seg"]
            segs.append(((sg[0], sg[1]), (sg[2], sg[3])))
        zones = given.get("zones", [])
        seeds = [s for s in room_seeds(solids, blocks, segs)          # a space inside a zone box belongs to that zone's room
                 if not any(z["box"][0] <= s["seed"][0] <= z["box"][2] and z["box"][1] <= s["seed"][1] <= z["box"][3] for z in zones)]
        rooms, unnamed = name_rooms(seeds, given.get("rooms", []))
        spec = dict(given)
        spec["rooms"] = rooms
        todo = []
        if unnamed:
            todo.append("%d spaces still have no name: %s" % (unnamed, [r["name"] for r in rooms if r["name"].startswith("房間")]))
        if spec.get("status") != "confirmed":
            todo.append('set "status" to "confirmed" when every open question is answered')
        spec["todo"] = todo
    else:                                       # draft: what the file says, plus what a person must decide
        passages = [{"name": "開口 %d" % (i + 1), "rect": o["box_m"]} for i, o in enumerate(report["unmarked_openings"])]
        seeds = room_seeds(solids, [tuple(p["rect"]) for p in passages])
        rooms = [{"name": "房間 %d" % (i + 1), "seed": s["seed"], "floor": "wood"} for i, s in enumerate(seeds)]
        struct = [n for n, it in items.items() if it["cat"] in ("wall", "column") and it["rect"] is not None]
        diagonals = []
        for i, a in enumerate(struct):
            for b in struct[i + 1:]:
                ra, rb = rects_m[a], rects_m[b]
                if ((ra[2] - ra[0]) >= (ra[3] - ra[1])) == ((rb[2] - rb[0]) >= (rb[3] - rb[1])):
                    continue
                _, dx, dy = audit.gap(ra, rb)
                if 0.3 <= dx <= 2.0 and 0.3 <= dy <= 2.0 and math.hypot(dx, dy) < 1.5:
                    ca, cb = facing(ra, rb)
                    diagonals.append({"between": [a, b], "seg": [round(ca[0], 4), round(ca[1], 4), round(cb[0], 4), round(cb[1], 4)]})
        horiz = sorted(((it["rect"][1] + it["rect"][3]) / 2000.0, n) for n, it in items.items()
                       if it["rect"] is not None and it["cat"] in ("wall", "window") and (it["rect"][2] - it["rect"][0]) >= (it["rect"][3] - it["rect"][1]))
        groups = []
        for cy, n in horiz:
            if groups and cy - groups[-1][-1][0] < 0.25:
                groups[-1].append((cy, n))
            else:
                groups.append([(cy, n)])
        best = max(groups, key=lambda g: (sum(1 for _, n in g if items[n]["cat"] == "window"), len(g)))
        slits = [g for g in report["near_gaps"] if g["gap_mm"] < 30.0]
        spec = {
            "status": "draft",
            "name": os.path.splitext(os.path.basename(src))[0],
            "north": "+Y",
            "entrance": entrance,
            "ceiling": (plan["declared"]["ceiling"] / 1000.0) if plan["declared"]["ceiling"] is not None else None,
            "doorH": 2.1, "sill": 0.9, "winH": 1.2,
            "rooms": rooms, "zones": [], "openings": {},
            "fixtures": {n: {"h": guess_height(n), "label": n} for n, it in items.items() if it["cat"] == "fixture"},
            "fixes": [], "passages": passages, "diagonal": None, "diagonalCandidates": diagonals, "splits": [],
            "chain": {"y": round(sum(cy for cy, _ in best) / len(best), 2), "tol": 0.2},
            "plan": {"source": os.path.basename(src), "note": "", "wallNote": "牆位為圖面估計值，非施工依據", "assumed": ["doorH", "sill", "winH"]},
            "checks": [], "display": {"fill": 0.018, "exposure": None},
        }
        todo = [
            "name the rooms and set each floor finish (wood or tile): the draft calls them 房間 1..%d" % len(rooms),
            "confirm the entrance door: %s" % (entrance or "none found - set it by hand"),
            "decide each unmarked opening: leave it in passages (passable, no door leaf) or close it with a fix",
            "the audit finds gaps in wall lines and narrow spaces between parallel walls; a door-less opening where two walls meet at a corner is not detected - look at the audit image",
            "write plan.note, for example which side the windows face",
            "give the heights you know: doorH / sill / winH, per opening under openings, and the fixture heights",
            'set "status" to "confirmed" when every item above is answered',
        ]
        if report.get("corridors"):
            todo.insert(3, "a narrow space between two parallel walls is usually a room, sometimes a cut that separates two rooms: check these against the audit image: "
                        + "; ".join("%s-%s at %s" % (c["between"][0], c["between"][1], c["box_m"]) for c in report["corridors"]))
        if diagonals:
            todo.insert(3, "the audit only sees axis-aligned gaps: look at the audit image for slanted openings and put one under diagonal (seg = the two corners it runs between); candidates: "
                        + "; ".join("%s-%s at %s" % (d["between"][0], d["between"][1], d["seg"]) for d in diagonals))
        if slits:
            todo.insert(3, "close the slits the audit found: " + "; ".join("%s-%s %s mm" % (g["a"], g["b"], g["gap_mm"]) for g in slits))
        big = sorted(seeds, key=lambda s: -s["area_m2"])[:1]
        if big and big[0]["area_m2"] > 2.5 * (sum(s["area_m2"] for s in seeds) / len(seeds)):
            todo.insert(3, "one space is much larger than the others (%.1f m2 at %s): it probably holds several rooms - add passages or splits to separate them, then run this again with the spec as the fourth argument" % (big[0]["area_m2"], big[0]["seed"]))
        spec["todo"] = todo

    with open(out, "w", encoding="utf-8") as f:
        print(json.dumps(spec, ensure_ascii=False, indent=2), file=f)
    print("wrote", out)
    print("spaces", len(spec["rooms"]), "| passages", len(spec.get("passages", [])), "| entrance", spec.get("entrance"), "| status", spec.get("status"))
    area_of = {tuple(s["seed"]): s["area_m2"] for s in seeds}
    for r in spec["rooms"]:
        print("  %-10s seed %s area %.2f m2" % (r["name"], r["seed"], area_of.get(tuple(r["seed"]), 0.0)))
    for t in spec["todo"]:
        print("  TODO", t)


if __name__ == "__main__":
    main()
