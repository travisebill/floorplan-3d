#!/usr/bin/env python3
"""Inline one unit's data and the prebuilt viewer bundle into a single HTML file.

Usage: build_html.py PROJECT_DIR [OUT.html]

PROJECT_DIR holds data/house.json, data/light.json and the five data/lm_*.png lightmaps. The viewer
code is the prebuilt viewer/app.js, so no Node.js is needed; run rebuild_bundle.py after editing
viewer/src. The result has no external requests and can be embedded with an iframe.
"""
import base64, html, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
VIEWER = os.path.join(HERE, "viewer")
LIGHTMAPS = (("wallBase", "wall_base"), ("wallSun", "wall_sun"), ("floorBase", "floor_base"),
             ("floorSun", "floor_sun"), ("ceilBase", "ceil_base"))


def data_url(path):
    return "data:image/png;base64," + base64.b64encode(open(path, "rb").read()).decode("ascii")


def main():
    project = sys.argv[1]
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(project, "dist", "house.html")
    data = os.path.join(project, "data")
    house = json.load(open(os.path.join(data, "house.json"), encoding="utf-8"))
    light = json.load(open(os.path.join(data, "light.json"), encoding="utf-8"))
    unit = {"house": house, "light": light,
            "lms": {key: data_url(os.path.join(data, "lm_%s.png" % fn)) for key, fn in LIGHTMAPS}}
    blob = json.dumps(unit, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    tpl = open(os.path.join(VIEWER, "index.template.html"), encoding="utf-8").read()
    js = open(os.path.join(VIEWER, "app.js"), encoding="utf-8").read().replace("</script", "<\\/script")
    name = html.escape(house["meta"]["name"], quote=True)
    if "__UNIT_NAME__" not in tpl or "/*__UNIT__*/" not in tpl or "/*__APP__*/" not in tpl:
        raise SystemExit("the template is missing one of __UNIT_NAME__, /*__UNIT__*/ or /*__APP__*/")
    page = tpl.replace("__UNIT_NAME__", name).replace("/*__UNIT__*/null", blob).replace("/*__APP__*/", js)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(page)
    print(out, len(page.encode("utf-8")), "bytes")


if __name__ == "__main__":
    main()
