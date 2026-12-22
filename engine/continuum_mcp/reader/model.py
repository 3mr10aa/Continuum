# SPDX-License-Identifier: GPL-3.0-or-later
"""One drawing in, one model out: the numbers, the ledger, and the drawing of what was read.

This is the single entry point the Core page and the MCP tools both call, so a drawing has
one reading and one set of numbers. `build_model` returns a dict with the canonical model
(`canonical-bim/1`), what the drawing was classified as and why, the counts printed on the
page, the coverage ledger, and the SVG of the plan the reader understood.
"""
from __future__ import annotations

import math

from .classify import classify
from .drawing import open_drawing
from .plan import recognise
from .render import plan_svg
from .solid import view3d_svg

SCHEMA = "canonical-bim/1"


def build_model(path, wall_height: float = 3000.0, svg_path: str | None = None,
                pdf_scale: float | None = None, keep: bool = False,
                svg3d_path: str | None = None):
    """A drawing's path -> the model, the counts, the ledger and (optionally) the SVG file."""
    drawing = open_drawing(path, pdf_scale=pdf_scale)
    # A printed sheet is read and drawn, but it is not the building: the same plan printed at
    # 1:100 has its own frame, its own title block and its own copies of the walls, and a wall
    # read off the sheet is a wall on a sheet. The model is recognised from model space alone,
    # and the sheet's share of the read is said out loud rather than quietly dropped.
    on_sheet = [p for p in drawing.prims if p.get("space") == "paper"]
    if on_sheet:
        from .drawing import Drawing

        drawing.notes.append(
            f"{len(on_sheet)} of {len(drawing.prims)} primitives sit on the printed sheet "
            f"(paper space): they are drawn with the sheet, and the model is built from the "
            f"{len(drawing.prims) - len(on_sheet)} in model space")
        model_only = Drawing(drawing.path, [p for p in drawing.prims if p.get("space") != "paper"],
                             drawing.layers, drawing.meta, drawing.notes)
        model_only.sheet_prims = on_sheet
    else:
        model_only = drawing
    plan = recognise(model_only, wall_height=wall_height)
    if not plan.get("walls"):
        # Two recognisers read a plan in this tree. When the one this page draws from finds no
        # wall at all and the other one reads the same lines into walls, the drawing is not
        # empty - and a page that says "nothing to build" over a plan full of walls is the
        # worse of the two answers. The model says which one drew it.
        from ..programs.autodesk.tools import model as autodesk_model

        try:
            # The two readers name the same shapes differently - one says "line", the other
            # "LINE" - and a recogniser fed the wrong names finds nothing and blames the file.
            names = {"line": "LINE", "poly": "LWPOLYLINE", "circle": "CIRCLE", "text": "TEXT",
                     "insert": "INSERT", "point": "POINT", "solid": "SOLID"}
            other = autodesk_model.recognize(
                [{**dict(prim), "type": names.get(str(prim.get("type")).lower(), str(prim.get("type")).upper())}
                 for prim in model_only.prims])
        except Exception:
            other = {}
        if other.get("walls"):
            plan["walls"] = [
                {"id": w["id"], "level": "L1", "start": tuple(w["start"]), "end": tuple(w["end"]),
                 "thickness": w["thickness"], "height": wall_height, "layer": w["layer"],
                 "form": "straight", "path": [tuple(w["start"]), tuple(w["end"])],
                 "length": math.hypot(w["end"][0] - w["start"][0], w["end"][1] - w["start"][1]),
                 "source": {"layer": w["layer"], "form": "straight"}}
                for w in other["walls"]]
            plan["openings"] = [
                {"id": o["id"], "kind": o["kind"], "host": o.get("host"), "offset": o.get("offset"),
                 "width": o["width"], "height": o.get("height", 2100.0), "sill": o.get("sill", 0.0),
                 "level": "L1", "layer": o.get("layer", ""),
                 # The page marks an opening at the point it was drawn at; an opening read
                 # without one is placed at the middle of the wall it sits in.
                 "center": o.get("center") or ((o.get("host_wall") or {}).get("center") if isinstance(o.get("host_wall"), dict) else None)
                           or (0.0, 0.0),
                 "symbol": o.get("symbol")}
                for o in (other.get("openings") or [])]
            plan["recogniser"] = "programs/autodesk/tools/model.py"
            # The counts were taken before the fallback ran, so they still say zero walls while
            # the model carries twelve. A number on the page that disagrees with the model under
            # it is worse than no number.
            plan["counts"] = {**plan.get("counts", {}), "walls": len(plan["walls"]),
                              "openings": len(plan["openings"]),
                              "doors": sum(1 for o in plan["openings"] if o["kind"] == "door"),
                              "windows": sum(1 for o in plan["openings"] if o["kind"] == "window")}
            drawing.notes.append(
                f"{len(plan['walls'])} walls and {len(plan['openings'])} openings were read by "
                f"programs/autodesk/tools/model.py: the page's own recogniser found none in this file")
    verdict = classify(drawing, plan)

    walls = [{"id": w["id"], "level": "L1", "start": w["start"], "end": w["end"],
              "thickness": w["thickness"], "height": wall_height, "layer": w["layer"],
              "form": w["form"], "path": w.get("path") or [w["start"], w["end"]],
              "length": w.get("length") or math.hypot(w["end"][0] - w["start"][0],
                                                      w["end"][1] - w["start"][1]),
              "source": {"layer": w["layer"], "form": w["form"]}}
             for w in plan["walls"]]
    openings = [{"id": f"{'D' if o['kind'] == 'door' else 'O'}{index:03d}",
                 "kind": o["kind"], "host": o.get("host"), "offset": o.get("offset"),
                 "width": o["width"], "height": 2100.0 if o["kind"] == "door" else 1200.0,
                 "sill": 0.0 if o["kind"] == "door" else 900.0,
                 "center": o["center"], "layer": o["layer"], "symbol": o.get("symbol"),
                 "source": {"layer": o["layer"], "symbol": o.get("symbol")}}
                for index, o in enumerate(plan["openings"], start=1)]
    columns = [{"id": f"C{index:03d}", "level": "L1", "center": c["center"],
                "width": c["width"], "depth": c["depth"], "height": wall_height,
                "block": c["block"], "layer": c["layer"]}
               for index, c in enumerate(plan["columns"], start=1)]
    stairs = [{"id": f"S{index:03d}", "bbox": s["bbox"], "width": s["width"],
               "length": s["length"], "treads": s["treads"]}
              for index, s in enumerate(plan["stairs"], start=1)]

    plates = [{"id": p["id"], "kind": p.get("kind", "slab_edge"), "start": p["start"],
               "end": p["end"], "thickness": p["thickness"], "length": p["length"],
               "layer": p["layer"]} for p in plan.get("plates") or []]
    counts = dict(plan["counts"])
    counts["plates"] = len(plates)
    counts["openings_without_host"] = sum(1 for o in openings if not o["host"])

    model = {
        "schema": SCHEMA,
        "units": "mm",
        "name": drawing.name,
        "path": str(drawing.path),
        "kind": verdict["kind"],
        "confidence": verdict["confidence"],
        "evidence": verdict["evidence"],
        "levels": [{"id": "L1", "name": "Level 1", "elevation": 0.0}],
        "walls": walls,
        "plates": plates,
        "openings": openings,
        "columns": columns,
        "stairs": stairs,
        "suspects": plan.get("suspects") or [],
        "slabs": plan.get("slabs") or [],
        "curved_walls": plan["curved_walls"],
        "rooms": plan["rooms"],
        "grid": plan["grid"],
        "counts": counts,
        "ledger": plan["ledger"],
        "layers": {name: {"role": state.get("role"), "off": state.get("off", False),
                          "frozen": state.get("frozen", False)}
                   for name, state in drawing.layers.items()},
        "notes": list(drawing.notes),
        "meta": drawing.meta,
        "wall_height": wall_height,
    }
    if svg_path:
        svg = plan_svg(model, drawing)
        with open(svg_path, "w", encoding="utf-8") as handle:
            handle.write(svg)
        model["svg"] = str(svg_path)
    if svg3d_path:
        # the same model standing up: no second reading, no second set of numbers
        with open(svg3d_path, "w", encoding="utf-8") as handle:
            handle.write(view3d_svg(model, drawing))
        model["svg3d"] = str(svg3d_path)
    # `keep` hands back the drawing and the recognition that produced the numbers, so a caller
    # that also wants the plan does not read and recognise the file a second time.
    return (model, drawing, plan) if keep else model
