# SPDX-License-Identifier: GPL-3.0-or-later
"""One drawing in, one model out: the numbers, the ledger, and the drawing of what was read.

This is the single entry point the Core page and the MCP tools both call, so a drawing has
one reading and one set of numbers. `build_model` returns a dict with the canonical model
(`canonical-bim/1`), what the drawing was classified as and why, the counts printed on the
page, the coverage ledger, and the SVG of the plan the reader understood.
"""
from __future__ import annotations

import math
from collections import defaultdict

from .classify import classify
from .drawing import open_drawing
from .plan import recognise
from .render import plan_svg
from .solid import view3d_svg

SCHEMA = "canonical-bim/1"



import re  # noqa: E402  (the height patterns sit above the rest of the imports)

_HEIGHT_PATTERNS = (
    # A level marker is signed and usually carries two decimals ("+18.00", "±0.00", "-0.20").
    # A bare number is a dimension, not a height, and is left out.
    ("level", re.compile(r"^\s*([±+\-]\s*\d+(?:[.,]\d{1,3})?)\s*$")),
    # "7 m clear" is the clear height; "15 m internal" in the same sentence is the width. The
    # keyword has to follow the metres, and "clear" is tried before the weaker words.
    ("clear", re.compile(r"(?i)(\d+(?:[.,]\d+)?)\s*m\s+clear")),
    ("clear", re.compile(r"(?i)(\d+(?:[.,]\d+)?)\s*m\s+(?:high|internal)")),
    ("stage", re.compile(r"(?i)stage\s*(\d+(?:[.,]\d+)?)\s*m")),
)


def _heights(texts):
    """Every height the drawing states, with the words it was read from and where it sits."""
    found = []
    for text in texts or ():
        body = (text.get("text") or "").strip()
        if not body or len(body) > 90:
            continue
        for kind, pattern in _HEIGHT_PATTERNS:
            match = pattern.search(body)
            if not match:
                continue
            try:
                value = float(match.group(1).replace(",", ".").replace("±", "").replace("+", "").replace(" ", ""))
            except (TypeError, ValueError):
                continue
            if kind != "level":
                value *= 1000.0        # "7 m" is metres; the model is millimetres
            found.append({"kind": kind, "value_mm": round(value, 1), "text": body,
                          "at": [round(v, 1) for v in
                                 (text.get("pts") or [text.get("at") or [0.0, 0.0]])[0][:2]]})
            break
    return found



def _origin_suspects(prims):
    """A primitive with a corner at the drawing's origin while it reaches far across the sheet.

    That is not a shape a draughtsman draws: it is the signature of a transform that started
    from an unset point, and it stretches any frame fitted to the content. Such a primitive is
    marked and named, never passed on silently.
    """
    diagonals = []
    for prim in prims or ():
        points = prim.get("pts") or ()
        if len(points) < 2:
            continue
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        diagonals.append(math.hypot(max(xs) - min(xs), max(ys) - min(ys)))
    if not diagonals:
        return []
    # The drawing's own origin corner is shared: several primitives meet at (0, 0) because that
    # is where the building is. A corner no other primitive shares is the suspicious one.
    touching = sum(1 for prim in prims or ()
                   if any(abs(p[0]) < 1e-9 and abs(p[1]) < 1e-9 for p in (prim.get("pts") or ())))
    if touching > 1:
        return []
    diagonals.sort()
    median = diagonals[len(diagonals) // 2] or 1.0
    found = []
    for prim in prims or ():
        points = prim.get("pts") or ()
        if len(points) < 2:
            continue
        if not any(abs(p[0]) < 1e-9 and abs(p[1]) < 1e-9 for p in points):
            continue
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        diagonal = math.hypot(max(xs) - min(xs), max(ys) - min(ys))
        if diagonal > 10.0 * median:
            prim["suspect_origin_vertex"] = True
            found.append({"reason": "suspect_origin_vertex", "handle": prim.get("handle"),
                          "layer": prim.get("layer"), "type": prim.get("type"),
                          "diagonal_mm": round(diagonal, 1), "median_mm": round(median, 1)})
    return found


def _unclassified(drawing) -> list:
    """Layers no rule named, with how much of the drawing sits on them.

    "other" is a role like any other and a reader that stops there is hiding its own blind
    spot: a drawing in a language the rules do not know reads as zero walls with no reason.
    """
    counts = defaultdict(int)
    for prim in drawing.prims:
        counts[prim["layer"]] += 1
    rows = []
    for name, state in drawing.layers.items():
        if (state or {}).get("role") not in (None, "other"):
            continue
        rows.append({"layer": name, "primitives": counts.get(name, 0)})
    rows.sort(key=lambda row: -row["primitives"])
    return rows


def _meta_with_wall_form(meta: dict, plan: dict) -> dict:
    """The drawing's own meta, with the form its walls take written into it once.

    The form is a property of the file, not of one frame: two faces paired, one line per wall,
    or none. It is written here as well as at the top of the model so that anything reading the
    file's meta - a shell, a report, the next reader - gets it without knowing where to look,
    and gets the reason with it.
    """
    out = dict(meta or {})
    out["wall_form"] = plan.get("wall_form")
    out["wall_form_reason"] = plan.get("wall_form_reason")
    # The scale the drawing was read at, with the evidence that chose it: a file read at 1:100
    # and a file read at 1:1 give different numbers for the same lines, and a number that does
    # not say which reading it came from cannot be checked.
    scale = plan.get("plot_scale") or {}
    out["plot_scale"] = scale.get("plot_scale_value", scale.get("factor", 1.0))
    out["plot_scale_source"] = scale.get("source")
    out["plot_scale_signals"] = scale.get("signals") or {}
    out["plot_scale_ambiguous"] = bool(scale.get("ambiguous"))
    # Where the unit came from: the file's header or the geometry. The header is a claim - one
    # model arrived as inches and as metres and read differently - so when they disagree the
    # geometry is the source and the table of what was tried travels with it.
    out["units_source"] = scale.get("units_source") or "file_header"
    out["assumed_unit_mm"] = scale.get("assumed_unit")
    if scale.get("units_evidence"):
        out["units_evidence"] = scale["units_evidence"]
    return out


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
              "axis": w.get("axis"), "face_left": w.get("face_left"),
              "face_right": w.get("face_right"),
              "thickness": w["thickness"], "height": wall_height, "layer": w["layer"],
              "form": w["form"], "path": w.get("path") or [w["start"], w["end"]],
              "length": w.get("length") or math.hypot(w["end"][0] - w["start"][0],
                                                      w["end"][1] - w["start"][1]),
              "prims": w.get("prims") or [], "certainty": "observed",
              "source": {"layer": w["layer"], "form": w["form"]}}
             for w in plan["walls"]]
    openings = [{"id": f"{'D' if o['kind'] == 'door' else 'O'}{index:03d}",
                 "kind": o["kind"], "host": o.get("host"), "offset": o.get("offset"),
                 "host_type": o.get("host_type"), "station_mm": o.get("station_mm"),
                 "axis_point": o.get("axis_point"), "lateral_mm": o.get("lateral_mm"),
                 "clear_width_mm": o.get("clear_width_mm"),
                 "inside_wall": o.get("inside_wall", False),
                 "width": o["width"], "height": 2100.0 if o["kind"] == "door" else 1200.0,
                 "sill": 0.0 if o["kind"] == "door" else 900.0,
                 "center": o["center"], "layer": o["layer"], "symbol": o.get("symbol"),
                 "prims": o.get("prims") or [], "certainty": "observed",
                 "source": {"layer": o["layer"], "symbol": o.get("symbol")}}
                for index, o in enumerate(plan["openings"], start=1)]
    columns = [{"id": f"C{index:03d}", "level": "L1", "center": c["center"],
                "width": c["width"], "depth": c["depth"], "height": wall_height,
                "block": c["block"], "layer": c["layer"], "prims": c.get("prims") or [],
               "certainty": "observed"}
               for index, c in enumerate(plan["columns"], start=1)]
    stairs = [{"id": f"S{index:03d}", "prims": s.get("prims") or [], "certainty": "observed",
               "bbox": s["bbox"], "width": s["width"],
               "length": s["length"], "treads": s["treads"]}
              for index, s in enumerate(plan["stairs"], start=1)]

    plates = [{"id": p["id"], "kind": p.get("kind", "slab_edge"), "prims": p.get("prims") or [],
               "certainty": "observed",
               "start": p["start"],
               "end": p["end"], "thickness": p["thickness"], "length": p["length"],
               "layer": p["layer"]} for p in plan.get("plates") or []]
    legend_items = [{"id": f"G{index:03d}", "kind": "legend", "center": o["center"],
                     "width": o["width"], "layer": o["layer"], "symbol": o.get("symbol"),
                     "source": {"layer": o["layer"], "symbol": o.get("symbol")}}
                    for index, o in enumerate(plan.get("legend_items") or [], start=1)]
    # Everything in the file is in the model: what is not a solid is a line or a text.
    # A model that keeps only the structural elements quietly deletes the drawing - the
    # dimensions, the hatching, the court lines, the floor covering, the furniture, the grid.
    modelled = set()
    for group in (walls, plates, openings, columns, stairs, legend_items):
        for element in group:
            modelled.update(element.get("prims") or [])
    lines, texts = [], []
    for prim in drawing.prims:
        pts = prim.get("pts") or []
        role = (drawing.layers.get(prim["layer"]) or {}).get("role")
        if prim["type"] == "text":
            texts.append({"id": prim.get("id"), "text": prim.get("text") or "",
                          "at": [round(pts[0][0], 1), round(pts[0][1], 1)] if pts else None,
                          "height": prim.get("height"), "rotation": prim.get("rotation"),
                          "layer": prim["layer"], "role": role})
            continue
        if prim.get("id") in modelled:
            continue
        if not pts:
            centre = prim.get("center")
            pts = [centre] if centre else []
        if not pts:
            continue
        if prim.get("fill"):
            kind = "hatch"
        elif role == "dimension":
            kind = "dimension"
        elif role == "axis":
            kind = "axis"
        elif role == "fill":
            kind = "covering"
        else:
            kind = f"{prim['type']}"
        lines.append({"id": prim.get("id"), "k": kind, "type": prim["type"],
                      "layer": prim["layer"], "role": role,
                      "pts": [[round(x, 1), round(y, 1)] for x, y in pts],
                      "r": prim.get("r"), "name": prim.get("name"),
                      "closed": bool(prim.get("closed"))})
    counts = dict(plan["counts"])
    counts["plates"] = len(plates)
    counts["legend_items"] = len(legend_items)
    counts["lines"] = len(lines)
    counts["texts"] = len(texts)
    # A wall is two faces paired; the faces are what a drawing carries and the wall is what it
    # means. Both numbers are reported, because two readers counting the same drawing must be
    # able to say which unit they are counting in.
    # Two numbers, two meanings: how many primitives the file gave the reader, and how many
    # items the page draws. The difference is what the solids claimed - a wall's faces, an
    # opening's jambs - and reading one as the other is how a 243-item difference looks like
    # 243 lost items.
    counts["prims_total"] = len(drawing.prims)
    counts["wall_faces"] = sum(len(w.get("prims") or []) for w in walls)
    counts["solids"] = len(walls) + len(plates) + len(openings) + len(columns) + len(stairs)
    # Nothing may fall between the three lists: a primitive in none of them was dropped, and
    # a model with a dropped primitive is refused, not accepted with a note.
    named = modelled | {t["id"] for t in texts} | {l["id"] for l in lines}
    counts["dropped"] = sum(1 for prim in drawing.prims if prim.get("id") not in named)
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
        # Walls read as one line each, with no thickness in the drawing, and the form this
        # drawing's walls take: two faces, one axis, or none at all.
        "axis_walls": plan.get("axis_walls") or [],
        "wall_form": plan.get("wall_form"),
        "wall_form_reason": plan.get("wall_form_reason"),
        "plot_scale": plan.get("plot_scale") or {"factor": 1.0},
        "openings": openings,
        "legend_items": legend_items,
        "lines": lines,
        "texts": texts,
        "columns": columns,
        "stairs": stairs,
        "suspects": plan.get("suspects") or [],
        "slabs": plan.get("slabs") or [],
        "curved_walls": plan["curved_walls"],
        # A room is not drawn as a room: it is closed out of the walls around it, so it is
        # derived, not observed, and it carries that word wherever it is used.
        # Heights written on the drawing: a level marker ("+18.00"), a clear height ("7 m clear"),
        # a stage ("stage 1.0 m high"). They are read as text, so they are reported as text with
        # the number taken out of them, and the number keeps the words it came from. A height
        # nobody wrote is not guessed: the model carries what the drawing says and nothing else.
        "heights": _heights(texts),
        "origin_suspects": _origin_suspects(drawing.prims),
        "rooms": [dict(room, id=room.get("id") or f"R{index:03d}", certainty=room.get("certainty") or "derived")
                  for index, room in enumerate(plan["rooms"], start=1)],
        "grid": plan["grid"],
        # A dimension states a number the drawing already carries; a chain is the line of them.
        "dimensions": plan.get("dimensions") or [],
        "dimension_chains": plan.get("dimension_chains") or [],
        # A grid with no names is a grid nobody can read: each bubble is tied to its line.
        "axis_labels": plan.get("axis_labels") or [],
        "counts": counts,
        "ledger": plan["ledger"],
        "layers": {name: {"role": state.get("role"), "off": state.get("off", False),
                          "frozen": state.get("frozen", False)}
                   for name, state in drawing.layers.items()},
        "notes": list(drawing.notes),
        "meta": _meta_with_wall_form(drawing.meta, plan),
        "wall_height": wall_height,
        # Two units, two fields: the model's and the sheet's. A number that does not say which
        # one it is in cannot be checked, and the sheet is not drawn in the model's unit.
        "scale_mm": drawing.meta.get("scale_mm"),
        "paper_scale_mm": drawing.meta.get("paper_scale_mm", 1.0),
        # A drawing turned against the world is read in its own axes; this says so, and says
        # whether the turn was applied, so nobody has to infer it from the numbers.
        "rotation": plan.get("rotation") or {"deg": 0.0, "source": "none", "applied": False},
        # A layer the reader could not name is not silently "other": it is listed with what it
        # carries, so an unknown naming convention shows up as a number instead of a zero.
        "unclassified_layers": _unclassified(drawing),
        # Which layers the walls were read from, and whether the names or the geometry found
        # them: a layer named for walls that carries none is a fact the sheet has to show.
        "walls_by_geometry": plan.get("walls_by_geometry") or {},
        # Which rule found each of those layers: a capped face pair, or faces that run together
        # without caps. A layer read by the second rule is a weaker reading and says so.
        "walls_by_geometry_rule": plan.get("walls_by_geometry_rule") or {},
        "wall_layer_warnings": plan.get("wall_layer_warnings") or [],
        "layers_used": plan.get("layers_used") or {},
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
