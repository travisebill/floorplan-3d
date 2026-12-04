#!/usr/bin/env python3
"""Check that the package carries no unit-specific text.

Every word a unit's spec introduces - its name, room names, fixture labels, passage names, the plan
note, the source file name, the walls it adds - must appear only in that spec, never in the engine,
the viewer, the prebuilt bundle or SKILL.md. Otherwise the next unit needs a code change, and on a
machine without the right font the plan build fails for someone else's glyphs.

Usage: check_package.py [SKILL_DIR]

Exits non-zero when a unit word is found outside its spec.
"""
import glob, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
root = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else HERE      # the skill directory, where engine/ and examples/ live
SCAN = ("engine/*.py", "engine/viewer/src/*.js", "engine/viewer/*.html", "engine/viewer/app.js", "SKILL.md", "check_package.py")


def words_of(spec):
    out = set()
    for s in (spec.get("name", ""), spec.get("plan", {}).get("source", ""), spec.get("plan", {}).get("note", "")):
        out.add(s)
        out |= {t for t in s.split() if len(t) >= 2 and any(ord(c) > 0x2E80 for c in t)}   # a leak of part of the name must count too; short ASCII tokens collide with code
    out |= {r["name"] for r in spec.get("rooms", [])}
    fx = spec.get("fixtures", {})
    out |= {f.get("label", "") for f in fx.values()}
    out |= set(fx)
    out |= {p["name"] for p in spec.get("passages", [])}
    out |= {f["id"] for f in spec.get("fixes", [])}
    return {w for w in out if len(w) >= 2}


def main():
    files = [p for pat in SCAN for p in glob.glob(os.path.join(root, pat))]
    text = {p: open(p, encoding="utf-8").read() for p in files}
    hits = []
    for spec_path in sorted(glob.glob(os.path.join(root, "examples", "*.unit.json"))):
        spec = json.load(open(spec_path, encoding="utf-8"))
        for word in sorted(words_of(spec)):
            for p, t in text.items():
                if word in t:
                    hits.append("%s: %r from %s" % (os.path.relpath(p, root), word, os.path.basename(spec_path)))
    specs = sorted(glob.glob(os.path.join(root, "examples", "*.unit.json")))
    if not files or not specs:
        raise SystemExit("nothing to check: %d files and %d example specs under %s" % (len(files), len(specs), root))
    print("scanned %d files against %d example specs" % (len(files), len(specs)))
    if hits:
        print("UNIT WORDS OUTSIDE THEIR SPEC:")
        for h in hits:
            print("  ", h)
    else:
        print("no unit word outside its spec")
    sys.exit(1 if hits else 0)


if __name__ == "__main__":
    main()
