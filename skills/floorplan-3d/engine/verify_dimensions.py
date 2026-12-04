#!/usr/bin/env python3
"""Compare the source .FCStd with the model. Every geometric difference must be an intended fix.

Usage: verify_dimensions.py FILE.FCStd UNIT.json data/house.json

Checks:
  * every plan object is in the model with the same rectangle, except the ids in the spec's fixes
  * the solids the model adds are exactly the spec's added fixes
  * the ceiling matches the file's CeilingClearHeight when the file declares one
  * every entry in the spec's "checks" compares a value the file declares with the model's

Exits non-zero when something does not match.
"""
import sys, os, json

sys.dont_write_bytecode = True          # the installed package is read-only: never write into it
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import planfile

src, spec_path, house_path = sys.argv[1], sys.argv[2], sys.argv[3]
spec = json.load(open(spec_path, encoding="utf-8"))
plan = planfile.load(src)
house = json.load(open(house_path, encoding="utf-8"))
fixed = {f["id"] for f in spec.get("fixes", [])}
added = {f["id"] for f in spec.get("fixes", []) if f["id"] not in plan["items"]}
model = {s["id"]: s["rect"] for s in house["solids"] + house["windows"] + house["doors"] + house["fixtures"]}

bad, changed = 0, []
for n, it in sorted(plan["items"].items()):
    m = model.get(n)
    if m is None:
        print("%-16s MISSING in model" % n)
        bad += 1
        continue
    if max(abs(a / 1000.0 - b) for a, b in zip(it["rect"], m)) >= 1e-4:
        changed.append(n)
        if n not in fixed:
            bad += 1
print("objects compared:", len(plan["items"]), "| changed:", changed, "| intended fixes:", sorted(fixed))
extra = sorted(set(model) - set(plan["items"]))
print("added in model:", extra, "| intended:", sorted(added))
bad += len(set(extra) ^ added)
print("unintended geometric changes:", bad)

if plan["declared"]["ceiling"] is not None:
    ceil_src = plan["declared"]["ceiling"] / 1000.0
    print("clear ceiling: source %.3f m, model %.3f m" % (ceil_src, house["ceiling"]))
    if abs(ceil_src - house["ceiling"]) >= 1e-6:
        bad += 1
else:
    print("clear ceiling: not declared in the file, model uses %.3f m" % house["ceiling"])

for c in spec.get("checks", []):
    vals = [k["value"] for k in plan["declared"]["constraints"] if k["object"] == c["object"] and k["type"] == c.get("type", 6)]
    rm = next((r for r in house["rooms"] if r["name"] == c["room"]), None)
    if not vals or rm is None:
        print("%s: cannot compare (constraint or room not found)" % c["label"])
        bad += 1
        continue
    field = rm.get(c.get("field", "clear"))
    mod = field[c.get("index", 0)] if isinstance(field, list) else field
    ok = abs(vals[0] / 1000.0 - mod) <= c.get("tol", 0.011)
    print("%s: source %.3f m, model %.3f m%s" % (c["label"], vals[0] / 1000.0, mod, "" if ok else "  MISMATCH"))
    if not ok:
        bad += 1

print("total interior: model %.2f m2 (%.2f ping) over %d rooms" % (sum(r["area"] for r in house["rooms"]), sum(r["ping"] for r in house["rooms"]), len(house["rooms"])))
print("pass" if bad == 0 else "FAIL")
sys.exit(1 if bad else 0)
