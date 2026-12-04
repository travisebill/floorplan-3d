---
name: floorplan-3d
description: Turn a FreeCAD plan (.FCStd) of one dwelling unit into a walkable 3D empty flat as a single self-contained HTML file plus a dimensioned plan PNG, with offline baked daylight. Use when the user supplies a floor plan file or asks for a 3D walkthrough, a space/circulation check, or a 標尺寸平面圖 of a unit. Not for furnishing, rendering, or plans that are not axis-aligned boxes.
---

# Floor plan to 3D walkthrough

`engine/` turns a FreeCAD plan plus a per-unit spec into two deliverables:

- `<project>/dist/house.html` — one self-contained file: arrow keys walk, M toggles the top view, no external requests
- `<project>/dist/plan-dimensioned.png` — the dimensioned plan

Nothing about a unit may live in the engine. When you find yourself editing a script to describe a
particular flat, that description belongs in that unit's `unit.json`.

## Input contract

`engine/planfile.py` reads the file and refuses anything else:

- a ZIP holding `Document.xml`; every `Part::Feature` is a thin axis-aligned slab whose footprint is the plan rectangle, in millimetres
- objects grouped into Structure / Openings / Fixtures; without those groups the category is inferred from the name prefixes W/C/V/D and has to be confirmed
- heights are not in the plan: door height, sill, window height and fixture heights come from the spec; `CeilingClearHeight` is read from the file when it has one

If `planfile.check` reports an error — a footprint that is not an axis-aligned rectangle, a plan in
metres, an opening whose name says neither window nor door — stop and ask. Do not bend a rotated or
slanted plan into the engine.

## Steps

`ENGINE` is the `engine/` directory next to this file. `PROJECT` is a folder in the session
workspace; the spec lives at `PROJECT/unit.json`.

1. Draft the spec and look at what the file says:

   ```bash
   python3 $ENGINE/propose_unit.py PLAN.FCStd PROJECT/unit.json PROJECT/audit.png
   ```

   Read the `todo` list and `PROJECT/audit.png`. A draft is not buildable: `build_house.py` refuses
   a spec whose `status` is not `confirmed`.

2. Ask the user the decisions the draft leaves open, in one questionnaire, with the audit image:

   - room names and floor finishes (the draft lists each space with its area and a seed point)
   - which unmarked openings stay passable (`passages`) and which are closed with a wall (`fixes`)
   - the entrance door
   - the orientation and a short note for the plan footer (`plan.note`, for example which side the windows face)
   - the heights they know: `doorH`, `sill`, `winH`, per opening under `openings`, and the fixture heights; whatever is not given stays an assumption and the plan says so

   Edit `unit.json`, then recompute the room seeds with the cuts in place and set
   `"status": "confirmed"`:

   ```bash
   python3 $ENGINE/propose_unit.py PLAN.FCStd PROJECT/unit.json PROJECT/unit.json
   ```

   The second call keeps every decision and only moves each room's seed into the space nearest its old
   one. A worked example is `examples/jingmei-a5.unit.json`.

3. Build, preview the light, then bake it properly:

   ```bash
   python3 $ENGINE/build_house.py PLAN.FCStd PROJECT/unit.json PROJECT
   python3 $ENGINE/bake.py PROJECT/data/house.json PROJECT/data 4 2 8        # 20 s preview
   python3 $ENGINE/bake.py PROJECT/data/house.json PROJECT/data 256 10 8     # the real bake, 7-9 min
   python3 $ENGINE/build_html.py PROJECT
   python3 $ENGINE/verify_dimensions.py PLAN.FCStd PROJECT/unit.json PROJECT/data/house.json
   ```

   `build_house.py` warns when a room seed no longer sits inside its space, when one space holds
   several seeds, when the dimension chain has a gap, or when the plan font lacks a glyph (that last
   one fails the build). Fix the spec, not the script.

4. Check it in the in-app browser. Serve `PROJECT/dist` with `python3 -m http.server` and open
   `house.html?test=1&selftest=1`, then read `window.__report`:

   | field | must be |
   |---|---|
   | `externalRequests` | empty |
   | `determinism.*.differingBytes` | 0 |
   | `frame.darkShare` | 0 |
   | `frame.blownShare` | <= 0.02 |
   | `topView.expectedCovered`, `topView.renderedCovered` | >= 0.995 |
   | `shimmer.*.temporalExcessMax` | <= 0.002 |

   The raw `topView.iou` is capped by edge rasterisation, so read the two coverages instead. Then look
   at the pictures: every room, the top view, each window wall (no seam at the opening edges) and the
   rooms without windows (no mottling). A number that passes with a picture that looks wrong is a
   failure.

   If the windowless rooms read too dark or the bright ones blow out, change `display.fill` and
   `display.exposure` in the spec and compare with `house.html?test=1&selftest=frame`.

5. Deliver `dist/house.html` and `dist/plan-dimensioned.png`, and say what was verified, what is an
   assumption (heights, wall positions) and what the user still has to confirm.

## Environment notes

- On an exFAT workspace headless Chrome cannot run (no UNIX sockets), so use the in-app browser for
  every visual check. `rm -rf` fails there too: remove with Python's `shutil.rmtree` / `os.remove`.
- Python 3 with numpy, scipy, Pillow and scikit-image (`build_house.py` uses `skimage.measure`).
- The installed package is read-only, and every step writes into `PROJECT`, never into the engine.
  To change the viewer, copy `engine/` to a scratch directory, edit `viewer/src` there and run
  `rebuild_bundle.py NODE_MODULES_DIR` (needs Node.js with `three` and `esbuild`; keep the npm cache
  inside the project). The unit name must not appear in the bundle: it comes from `house.meta.name`.
- Clean up after a run: `node_modules`, the npm cache, temporary bake outputs and `._*` sidecars.

## What the model does not know

- Column and wall sizes are the file's estimates; there is no source drawing to calibrate against.
- The bake fixes one moment: equinox, 10:00 solar time, latitude 25.03 N. Change `LAT`, `DECL` or
  `HOUR` in `engine/bake.py` for another time or place.
- Surfaces are white walls, light wood floors and pale tiles in wet rooms and balconies.
