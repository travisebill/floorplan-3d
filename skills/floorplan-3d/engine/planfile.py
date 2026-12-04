#!/usr/bin/env python3
"""Read a FreeCAD plan (.FCStd) into plan items, and check that the file matches the input contract.

Imported by the other tools in this directory; not run on its own.

What the file must look like:
  * a ZIP holding Document.xml; every Part::Feature object is a thin axis-aligned slab whose footprint
    is the plan rectangle, in millimetres
  * objects are grouped into Structure / Openings / Fixtures (App::DocumentObjectGroup); the group
    decides the category, the name prefix only splits walls from columns and windows from doors
  * heights are not in the plan: door height, sill, window height and fixture heights come from the
    unit spec. CeilingClearHeight is read from the file when it is there.
"""
import os, sys, zipfile
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True          # the installed package is read-only: never write into it
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fcstd_probe as fp

GROUP_CAT = {"Structure": "structure", "Openings": "opening", "Fixtures": "fixture"}


def _category(name, group):
    if group == "Structure":
        return "column" if name.startswith("C") else "wall"
    if group == "Openings":
        return "door" if name.startswith("D") else "window"
    if group == "Fixtures":
        return "fixture"
    return "wall" if name.startswith("W") else "column" if name.startswith("C") else "window" if name.startswith("V") else "door" if name.startswith("D") else "fixture"


def load(path):
    """-> {"items": {name: {...}}, "groups": {group: [names]}, "declared": {...}}"""
    z = zipfile.ZipFile(path)
    root = ET.fromstring(z.read("Document.xml"))
    otypes = {o.get("name"): o.get("type") for o in root.find("Objects").findall("Object")}
    props = {}
    for o in root.find("ObjectData").findall("Object"):
        d = {}
        for p in o.find("Properties"):
            k = list(p)
            d[p.get("name")] = k[0] if k else None
        props[o.get("name")] = d
    groups = {}
    for n, d in props.items():
        if otypes.get(n) == "App::DocumentObjectGroup" and d.get("Group") is not None:
            groups[n] = [l.get("value") for l in d["Group"]]
    member = {}
    for g, names in groups.items():
        for m in names:
            member[m] = g
    items = {}
    for n, d in props.items():
        if otypes.get(n) != "Part::Feature" or d.get("Shape") is None:
            continue
        mats, verts, edges, wires, faces = fp.parse_brp(z.read(d["Shape"].get("file")).decode("utf-8", "replace"))
        best = None
        for frefs in faces.values():
            loops, _ = fp.face_loops(frefs, wires, edges, verts, mats)
            for lp in loops:
                if len(lp) >= 3 and max(p[2] for p in lp) - min(p[2] for p in lp) < 0.01 and (best is None or len(lp) > len(best)):
                    best = lp
        if best is None:
            items[n] = {"cat": "unknown", "rect": None, "is_rect": False, "area": 0.0, "group": member.get(n)}
            continue
        poly = [(p[0], p[1]) for p in best]
        xs, ys = [p[0] for p in poly], [p[1] for p in poly]
        rect = (min(xs), min(ys), max(xs), max(ys))
        area = abs(sum(poly[i][0] * poly[(i + 1) % len(poly)][1] - poly[(i + 1) % len(poly)][0] * poly[i][1] for i in range(len(poly)))) / 2
        is_rect = len(poly) == 4 and abs(area - (rect[2] - rect[0]) * (rect[3] - rect[1])) < 1e-3 * max(area, 1)
        items[n] = {"cat": _category(n, member.get(n)), "rect": rect, "is_rect": is_rect, "area": area, "group": member.get(n)}
    declared = {"ceiling": None, "constraints": []}
    for n, d in props.items():
        if d.get("CeilingClearHeight") is not None:
            declared["ceiling"] = float(d["CeilingClearHeight"].get("value"))
        if d.get("Constraints") is not None:
            for c in d["Constraints"]:
                declared["constraints"].append({"object": n, "type": int(c.get("Type")), "value": float(c.get("Value"))})
    return {"items": items, "groups": groups, "declared": declared, "types": otypes}


def check(plan, kinds=None):
    """-> {"errors": [...], "warnings": [...], "notes": [...]} for the loaded plan.

    kinds is the spec's "openings" block: an opening whose name does not say window or door is only
    accepted when the spec names its kind.
    """
    errors, warnings, notes = [], [], []
    items = plan["items"]
    for n, it in sorted(items.items()):
        if it["cat"] == "unknown":
            errors.append("%s: no horizontal footprint, cannot be placed in the plan" % n)
        elif not it["is_rect"]:
            errors.append("%s: footprint is not an axis-aligned rectangle" % n)
    known = [it for it in items.values() if it["rect"] is not None]
    if known:
        w = max(it["rect"][2] for it in known) - min(it["rect"][0] for it in known)
        if w < 100.0:
            errors.append("the plan is %.1f wide: it looks like metres, but the reader expects millimetres" % w)
    have = [g for g in ("Structure", "Openings", "Fixtures") if g in plan["groups"]]
    if len(have) < 3:
        warnings.append("the file has no Structure/Openings/Fixtures groups; categories were inferred from the name prefixes W/C/V/D - confirm them")
    else:
        loose = sorted(n for n, it in items.items() if it["group"] is None)
        if loose:
            warnings.append("not in any group, category inferred from the name: " + ", ".join(loose))
    for n, it in sorted(items.items()):
        if it["cat"] in ("window", "door") and not (n.startswith("V") or n.startswith("D")) and not (kinds or {}).get(n, {}).get("kind"):
            errors.append("%s: an opening whose name does not start with V or D; set \"kind\" for it in the spec under \"openings\"" % n)
    if plan["declared"]["ceiling"] is None:
        notes.append("no CeilingClearHeight in the file: the ceiling height must come from the spec")
    else:
        notes.append("ceiling %.0f mm read from the file" % plan["declared"]["ceiling"])
    return {"errors": errors, "warnings": warnings, "notes": notes}
