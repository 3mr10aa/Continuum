# SPDX-License-Identifier: GPL-3.0-or-later
"""The unified model: many 2D drawings (one per discipline and level) -> one 3D model.

Schema "unified-bim/1", millimetres. Every element is a solid: a plan footprint
extruded from z0 to z1, plus the source (drawing, layer, handle) it came from and
a list of what had to be ASSUMED because a 2D drawing does not carry it.
`to_canonical_bim1` writes Continuum's existing `canonical-bim/1` shape.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from . import geometry as g
from .dxf_reader import read_dxf
from .version import GENERATOR

SCHEMA = "continuum/model-1"   # the engine's own model file, the one Core reads
SCHEMA_VERSION = 1
LINEAR = ("beam", "duct", "pipe", "tray")

#: Why each fact an element carries had to be inferred rather than read off a drawing.
INFERENCE_REASONS = {
    "height": "a plan does not carry the element's height; the level height was used",
    "thickness": "the drawing gives no thickness for this element; the project default was used",
    "z": "the drawing gives no level for this element; the project default was used",
    "size": "the note gives no size; the project default section was used",
    "depth": "the section's depth is not drawn; the project default was used",
    "category": "the layer name matched a classification rule, it does not say what the element is",
    "discipline": "the rule that classified the layer also decided the discipline",
}

LAYER_RULES = [  # (regex, category, discipline or None = the drawing's own)
    # A grid line is a grid line whatever the drafter called its layer: the drawings in this
    # corpus name it A-GRID, AXIS, AXES, a_ad_axis_2ndrank_U2 and محاور, and a rule that only
    # knows the first spelling reports zero grids on the rest and says the drawing has none.
    (r"GRID|AXIS|AXES|محاور|محور", "grid", "G"),
    (r"DOOR|باب|أبواب|ابواب", "door", "arch"),
    (r"GLAZ|WIND|شباك|شبابيك|نوافذ", "window", "arch"),
    (r"WALL|حوائط|حائط|جدار|جدران|مباني", "wall", None),
    (r"COLUMN|(?<![A-Z])COLS?(?![A-Z])|أعمدة|اعمدة|عمود", "column", None),
    (r"BEAM|كمرات|كمر", "beam", "struct"),
    (r"SLAB|بلاطات|بلاطة", "slab", None),
    (r"AREA|ROOM|SPACE|فراغات|غرف", "space", "arch"),
    (r"DUCT|دكت|تكييف", "duct", "mech"),
    (r"TRAY|كابلات", "tray", "elec"),
    (r"SPRK|FIRE|حريق", "pipe", "fire"),
    (r"PIPE|DRAIN|DOMW|SANR|صرف|تغذية|مواسير", "pipe", "plumb"),
    (r"TEXT|ANNO|NOTE|TAG|DIM", "text", "G"),
]
ANNOTATION_LAYER = re.compile(r"TEXT|ANNO|DIMS?|NOTE|TITLE", re.I)

DEFAULTS = {
    "wall_t_min": 75, "wall_t_max": 600, "beam_width": 250, "beam_depth": 500,
    "duct_width": 400, "duct_height": 300, "duct_z": 2800, "pipe_dia": 100, "pipe_z": 2700,
    "tray_width": 300, "tray_height": 50, "tray_z": 2900, "slab_thickness": 200,
    "door_height": 2100, "window_height": 1200, "window_sill": 900, "annotation_reach": 800,
}

SIZE_RE = re.compile(r"(?<![\d.])(\d{2,4})\s*[xX×*]\s*(\d{2,4})(?![\d.])")
DIA_RE = re.compile(r"(?:DN|Ø|ø|⌀)\s*(\d{2,4})", re.I)
ELEV_RE = re.compile(r"(BOP|BOD|BOT|BOS|TOP|TOB|TOD|TOS|C/L|CL|@|منسوب)\s*[=:]?\s*\+?\s*(-?\d+(?:\.\d+)?)", re.I)


def parse_annotation(text: str) -> dict:
    """'DUCT 600x400 BOD=+2600' -> {'size': (600, 400), 'z': ('bottom', 2600)}."""
    found = {}
    size = SIZE_RE.search(text)
    if size:
        found["size"] = (float(size.group(1)), float(size.group(2)))
    dia = DIA_RE.search(text)
    if dia:
        found["dia"] = float(dia.group(1))
    elev = ELEV_RE.search(text)
    if elev:
        key, value = elev.group(1).upper(), float(elev.group(2))
        if abs(value) < 50:  # metres
            value *= 1000
        mode = "bottom" if key.startswith("BO") else "top" if key.startswith("TO") else "center"
        found["z"] = (mode, value)
    return found


# ------------------------------------------------------------------ project file
def _inside(path: Path, root: Path | None) -> Path:
    resolved = path.resolve()
    if root is not None and not resolved.is_relative_to(Path(root).resolve()):
        raise ValueError(f"path is outside the workspace: {path}")
    return resolved


def load_project(path, root=None) -> dict:
    path = _inside(Path(path), root)
    project = json.loads(path.read_text(encoding="utf-8"))
    levels = project.get("levels") or [{"id": "L00", "name": "L00", "elevation": 0, "height": 3200}]
    ids = [lv["id"] for lv in levels]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate level id")
    drawings, seen = [], set()
    for d in project.get("drawings") or []:
        d = dict(d)
        d.setdefault("discipline", "arch")
        d.setdefault("level", ids[0])
        if d["level"] not in ids:
            raise ValueError(f"drawing {d['file']}: unknown level {d['level']}")
        d.setdefault("id", f"{d['discipline']}-{d['level']}")
        if d["id"] in seen:
            raise ValueError(f"duplicate drawing id {d['id']!r}; give each drawing its own 'id'")
        seen.add(d["id"])
        d["path"] = str(_inside(path.parent / d["file"], root))
        drawings.append(d)
    if not drawings:
        raise ValueError("the project lists no drawings")
    return {"name": project.get("name", path.stem), "levels": sorted(levels, key=lambda lv: lv["elevation"]),
            "drawings": drawings, "layers": project.get("layers", []),
            "defaults": {**DEFAULTS, **project.get("defaults", {})}, "rules": project.get("rules", {}),
            "unit_rules": project.get("unit_rules", {})}


def _classifier(extra):
    rules = [(r["match"], r["category"], r.get("discipline")) for r in extra] + LAYER_RULES
    compiled = [(re.compile(p, re.I), c, d) for p, c, d in rules]

    def classify(layer):
        for pattern, category, discipline in compiled:
            if pattern.search(layer):
                return category, discipline, pattern.pattern
        return None, None, None
    return classify


# ------------------------------------------------------------------ line pairing
def _subtract(used, lo, hi):
    free = [(lo, hi)]
    for a, b in used:
        free = [piece for s, e in free for piece in ((s, min(e, a)), (max(s, b), e)) if piece[1] - piece[0] > 1]
    return free


def pair_segments(segments, t_min, t_max, min_overlap=100.0, _brute=False):
    """Parallel faces -> centreline pieces. Returns (pieces, indexes that paired)."""
    info = []
    for a, b, _ in segments:
        length = math.dist(a, b)
        info.append((a, g.unit(g.sub(b, a)), length))
    # Spatial hash so that only nearby lines are compared (the plain double loop is O(n^2)).
    # Cells are 2*t_max wide and every line is sampled every half cell, end points included.
    # Two parallel lines closer than t_max that overlap by any length share an end point of one of
    # them, and the other line has a sample within 0.56 cell of it: always the same or a next cell.
    cell = max(2.0 * t_max, 400.0)
    cells, grid = [], {}
    for index, (a, b, _) in enumerate(segments):
        steps = max(1, math.ceil(info[index][2] / (cell / 2)))
        mine = {(math.floor((a[0] + (b[0] - a[0]) * k / steps) / cell),
                 math.floor((a[1] + (b[1] - a[1]) * k / steps) / cell)) for k in range(steps + 1)}
        cells.append(mine)
        for key in mine:
            grid.setdefault(key, []).append(index)

    def nearby(index):
        found = set()
        for cx, cy in cells[index]:
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    found.update(grid.get((cx + dx, cy + dy), ()))
        if _brute:  # reference implementation, used by the tests
            return list(range(index + 1, len(segments)))
        return sorted(j for j in found if j > index)

    candidates = []
    for i, (a1, u, l1) in enumerate(info):
        n = (-u[1], u[0])
        for j in nearby(i):
            if abs(g.cross(u, info[j][1])) > 0.002:
                continue
            a2, b2, _ = segments[j]
            d = g.dot(g.sub(a2, a1), n)
            if not t_min <= abs(d) <= t_max:
                continue
            s0, s1 = sorted((g.dot(g.sub(a2, a1), u), g.dot(g.sub(b2, a1), u)))
            lo, hi = max(0.0, s0), min(l1, s1)
            if hi - lo >= min_overlap:
                candidates.append((round(abs(d), 1), lo - hi, i, j, d, lo, hi))
    used = [[] for _ in segments]
    pieces, paired = [], set()
    for _, _, i, j, d, lo, hi in sorted(candidates):
        a1, u, _ = info[i]
        a2, v, _ = info[j]
        n = (-u[1], u[0])

        def on_i(s):
            p = (a2[0] + v[0] * s, a2[1] + v[1] * s)
            return g.dot(g.sub(p, a1), u)
        taken_j = [tuple(sorted((on_i(s), on_i(e)))) for s, e in used[j]]
        for f0, f1 in _subtract(used[i] + taken_j, lo, hi):
            if f1 - f0 < min_overlap:
                continue
            ends = [(a1[0] + u[0] * s, a1[1] + u[1] * s) for s in (f0, f1)]
            start, end = ((p[0] + n[0] * d / 2, p[1] + n[1] * d / 2) for p in ends)
            used[i].append((f0, f1))
            used[j].append(tuple(sorted(g.dot(g.sub(p, a2), v) for p in ends)))
            pieces.append({"start": start, "end": end, "t": abs(d),
                           "handles": sorted({segments[i][2], segments[j][2]})})
            paired |= {i, j}
    return pieces, paired


def _canonical_direction(start, end):
    u = g.unit(g.sub(end, start))
    if u[0] < -1e-9 or (abs(u[0]) <= 1e-9 and u[1] < 0):
        u = (-u[0], -u[1])
    return u


def merge_walls(pieces, openings):
    """Join collinear pieces, bridging door/window gaps and T junctions.

    `openings` is a list of (centre, width). A door block's centre sits off the wall line by half
    its swing, so the sideways tolerance is half the wall plus 60 % of the opening width.
    """
    groups = []
    for p in pieces:
        u = _canonical_direction(p["start"], p["end"])
        offset = g.dot(p["start"], (-u[1], u[0]))
        span = sorted((g.dot(p["start"], u), g.dot(p["end"], u)))
        for group in groups:
            if abs(g.cross(u, group["u"])) < 0.003 and abs(offset - group["offset"]) < 5 and abs(p["t"] - group["t"]) < 5:
                group["spans"].append((span[0], span[1], p["handles"]))
                break
        else:
            groups.append({"u": u, "offset": offset, "t": p["t"], "spans": [(span[0], span[1], p["handles"])]})
    walls = []
    for group in groups:
        u, n = group["u"], (-group["u"][1], group["u"][0])
        spans = sorted(group["spans"])

        def bridged(a, b):
            gap = b - a
            for point, width in openings:
                if abs(g.dot(point, n) - group["offset"]) <= group["t"] / 2 + 0.6 * width \
                        and a - 50 <= g.dot(point, u) <= b + 50:
                    return gap <= 4000
            if gap > group["t"] and gap > 650:
                return False
            for other in pieces:  # a crossing wall explains a short break
                v = g.unit(g.sub(other["end"], other["start"]))
                if abs(g.cross(u, v)) < 0.5:
                    continue
                mid = (u[0] * (a + b) / 2 + n[0] * group["offset"], u[1] * (a + b) / 2 + n[1] * group["offset"])
                if g.point_segment_distance(mid, other["start"], other["end"]) <= group["t"] / 2 + 50:
                    return True
            return False

        current = [spans[0][0], spans[0][1], set(spans[0][2])]
        for s, e, handles in spans[1:]:
            if s - current[1] <= 1 or bridged(current[1], s):
                current[1] = max(current[1], e)
                current[2] |= set(handles)
            else:
                walls.append((u, n, group, current))
                current = [s, e, set(handles)]
        walls.append((u, n, group, current))
    out = []
    for u, n, group, (s, e, handles) in walls:
        def at(x, u=u, n=n, offset=group["offset"]):
            return (u[0] * x + n[0] * offset, u[1] * x + n[1] * offset)
        out.append({"start": at(s), "end": at(e), "t": group["t"], "handles": sorted(handles)})
    return out


def join_corners(walls):
    """Extend a wall end to the centreline of the wall it stops against."""
    original = [dict(w) for w in walls]
    for i, w in enumerate(walls):
        u = g.unit(g.sub(w["end"], w["start"]))
        for key, sign in (("start", -1), ("end", 1)):
            for j, other in enumerate(original):
                if i == j:
                    continue
                v = g.unit(g.sub(other["end"], other["start"]))
                denominator = g.cross(u, v)
                if abs(denominator) < 0.5:
                    continue
                point = w[key]
                s = g.cross(g.sub(other["start"], point), v) / denominator
                if not 0 < s * sign <= other["t"] / 2 + 5:
                    continue
                meet = (point[0] + u[0] * s, point[1] + u[1] * s)
                if g.point_segment_distance(meet, other["start"], other["end"]) <= w["t"] / 2 + 5:
                    w[key] = meet
                    break
    return walls


# ------------------------------------------------------------------ recognition
def _place(drawing_cfg):
    angle = math.radians(float(drawing_cfg.get("rotation", 0)))
    dx, dy = drawing_cfg.get("offset", [0, 0])
    cos, sin = math.cos(angle), math.sin(angle)

    def move(p):
        return (p[0] * cos - p[1] * sin + dx, p[0] * sin + p[1] * cos + dy)
    return move, angle


def _read_any(d, project):
    if d["path"].lower().endswith(".pdf"):
        from .pdf_reader import read_pdf
        return read_pdf(d["path"], d.get("scale", 0), d.get("layer", "0"), d.get("page", 0),
                        all_pages=str(d.get("pages", "")).lower() == "all")
    return read_dxf(d["path"], unitless_mm=float(d.get("unit_mm", 1.0)))


def _segments_of(entity):
    pts = entity["pts"]
    pairs = list(zip(pts, pts[1:]))
    if entity["closed"] and len(pts) > 2:
        pairs.append((pts[-1], pts[0]))
    return [(a, b) for a, b in pairs if math.dist(a, b) > 1]


def _xy(p):
    return [round(p[0], 1), round(p[1], 1)]


def build_model(project: dict, readings: dict | None = None) -> dict:
    """Drawings -> the element layer. `readings` lets a caller that already read the files
    hand them in, so one read feeds both the objects and the elements."""
    classify = _classifier(project["layers"])
    cfg = project["defaults"]
    levels = {lv["id"]: lv for lv in project["levels"]}
    model = {"schema": SCHEMA, "units": "mm", "project": {"name": project["name"]},
             "levels": project["levels"], "elements": [], "grids": [], "sources": [],
             "unrecognized": {}, "notes": [], "rules": project.get("rules", {})}
    used_ids = set()

    def add(drawing, category, discipline, footprint, z0, z1, handle, layer, assumed=(), handles=(), **props):
        base = f"{drawing['id']}:{category}:{handle}"
        element_id, n = base, 1
        while element_id in used_ids:
            n += 1
            element_id = f"{base}.{n}"
        used_ids.add(element_id)
        model["elements"].append({
            "id": element_id, "category": category, "discipline": discipline, "level": drawing["level"],
            "footprint": [_xy(p) for p in footprint], "z0": round(z0, 1), "z1": round(z1, 1),
            "source": {"drawing": drawing["id"], "layer": layer, "handle": handle,
                       "handles": sorted({h.split("#")[0] for h in (handles or [handle]) if h})},
            "assumed": sorted(assumed), "props": props})

    rules_by_layer = {}
    for d in project["drawings"]:
        data = readings[d["id"]] if readings and d["id"] in readings else _read_any(d, project)
        move, angle = _place(d)
        level = levels[d["level"]]
        floor, height = level["elevation"], level["height"]
        classed, texts, skip_parents = [], [], set()
        # The sheet is not the building, so nothing here is modelled from it. But a drawing laid
        # out on a sheet can carry its axes and their bubbles there and nothing in model space -
        # مشروع متحف 3 has 200 of its 265 axis entities and 916 of its 1,093 texts on the sheet -
        # and those two are the whole of what a grid is. They are kept aside and read only when
        # model space named no axis at all, and each axis says which space it came from.
        classed_paper, texts_paper = [], []
        # A sheet holds the same drawing printed: notes, the title block, dimensions placed on
        # the paper. It is drawn, but it is not the building - a wall read off a sheet is a
        # wall on a sheet. The model is built from model space alone.
        sheet_entities = [e for e in data["entities"] if e.get("space") == "paper"]
        if sheet_entities:
            model["notes"].append(
                f"{data['file']}: {len(sheet_entities)} entities sit on the printed sheet (paper "
                f"space) and are drawn with it; the model is built from the {len(data['entities']) - len(sheet_entities)} "
                f"in model space")
        for e in data["entities"]:
            e["pts"] = [move(p) for p in e["pts"]]
            if "center" in e:
                e["center"] = move(e["center"])
            if "angle" in e:
                e["angle"] += angle
            if e.get("space") == "paper":
                if e["type"] == "text":
                    texts_paper.append(e)
                else:
                    paper_category, paper_discipline, _ = classify(e["layer"])
                    if paper_category == "grid":
                        classed_paper.append((e, paper_category,
                                              paper_discipline or d["discipline"]))
                continue
            if e.get("parent") and any(e["parent"] == p or e["parent"].startswith(p + "/") for p in skip_parents):
                continue
            if e["type"] == "text":
                texts.append(e)
                continue
            if ANNOTATION_LAYER.search(e["layer"]):
                continue
            category, discipline, rule = classify(e["layer"])
            if e["type"] == "insert":
                if category is None:
                    category, discipline, rule = classify(e["name"])
                if category in ("door", "window", "column"):
                    skip_parents.add(e["handle"])
                    rules_by_layer[e["layer"]] = rule
                    classed.append((e, category, discipline or d["discipline"]))
                continue
            if category is None:
                model["unrecognized"][e["layer"]] = model["unrecognized"].get(e["layer"], 0) + 1
                continue
            rules_by_layer[e["layer"]] = rule
            classed.append((e, category, discipline or d["discipline"]))

        points = [p for e, _, _ in classed for p in e["pts"]]
        model["sources"].append({
            "id": d["id"], "file": data["file"], "sha256": data["sha256"], "discipline": d["discipline"],
            "level": d["level"], "entities": len(data["entities"]), "units_assumed": data["units_assumed"],
            "unsupported": data["unsupported"], "bbox": [round(v, 1) for v in g.bbox(points)] if points else None})

        mine_before = sum(1 for x in model["grids"] if x["drawing"] == d["id"])
        _grids(model, d, classed, texts)
        if (sum(1 for x in model["grids"] if x["drawing"] == d["id"]) == mine_before
                and classed_paper):
            # A sheet is measured in paper units, not in millimetres of the building: the same
            # grid line that spans 33 metres in model space is 28 mm across an A1 sheet, so the
            # metre floor above would refuse every axis on every sheet. Ten millimetres is the
            # paper floor, and the share of the sheet's own diagonal still does the work.
            _grids(model, d, classed_paper, texts_paper, space="paper", length_floor=10.0)
        _openings_and_walls(model, d, cfg, classed, floor, height, add)
        _areas(d, cfg, classed, texts, floor, height, add)
        _runs(model, d, cfg, classed, texts, floor, height, add)

    struct_levels = {e["level"] for e in model["elements"]
                     if e["category"] == "column" and e["discipline"] == "struct"}
    for e in model["elements"]:  # columns drawn by others are references, not second columns
        if e["category"] == "column" and e["discipline"] != "struct" and e["level"] in struct_levels:
            e["props"]["reference"] = True
    drawn_as = {s["id"]: s["discipline"] for s in model["sources"]}
    for e in model["elements"]:
        rule = rules_by_layer.get(e["source"]["layer"])
        e["source"]["rule"] = rule
        e["inferred"] = _inferred(e, rule, drawn_as.get(e["source"]["drawing"]))
    return model


def _inferred(element, rule, drawing_discipline=None):
    """Everything about this element the engine decided rather than read."""
    out = [{"fact": fact, "why": INFERENCE_REASONS.get(fact, "inferred by the model")}
           for fact in element.get("assumed", [])]
    if rule:
        out.append({"fact": "category", "why": f"{INFERENCE_REASONS['category']} (/{rule}/)"})
        if drawing_discipline and element["discipline"] != drawing_discipline:
            out.append({"fact": "discipline", "why": f"{INFERENCE_REASONS['discipline']} (/{rule}/)"})
    return out


#: What a grid line's label looks like: one or two letters (A, B, AA) or one to three digits
#: (1, 12, 101). "Any text of three characters or fewer beside the longest line" is what produced
#: `[`, `600`, `3M`, `20`, `2|3` and `C.J` as axis names - a dimension's number and a piece of a
#: mangled annotation are not the name of an axis, and a grid whose labels are those cannot be
#: compared with another sheet at all.
_AXIS_LABEL = re.compile(r"^(?:[A-Za-z]{1,2}|\d{1,3})$")


#: How far a label may sit from the end of the line it names, as a share of that line's own
#: length, with a floor in millimetres. A grid line on a site plan is 85 to 857 metres long and
#: its bubble sits 3 to 10 metres past the end - 0.3% to 1.2% of the line - while the same label
#: on a floor plan is 200 mm from a 20 m line. One number in millimetres cannot serve both:
#: 1,500 mm picked up the floor plan and missed every site plan, and a number large enough for a
#: site plan would reach into the title block. Measured on the drawings whose axis layers yielded
#: nothing: 4.0% on 26-3 (4,378 mm past a 108,553 mm line), 0.4% on eval2-20, 0.35-1.2% on the
#: rest, and 2% covers them with the floor still holding the small drawings.
_LABEL_REACH_SHARE = 0.02
_LABEL_REACH_FLOOR_MM = 1500.0

#: How long a line has to be before a label beside it names an axis: 1% of the drawing's own
#: diagonal, and never less than a metre. This is what takes `المدخل` (its longest line on the
#: axis layer is 26 mm) and `التفاصيل الانشائية` (19.9 mm) out without a list of file names - on
#: those drawings the "axis" layer holds ticks and text underlines, not axes - and it is applied
#: before any label is looked for, not as a filter on the labels found.
_AXIS_LENGTH_SHARE = 0.01
_AXIS_LENGTH_FLOOR_MM = 1000.0


def _grids(model, d, classed, texts, space="model", length_floor=_AXIS_LENGTH_FLOOR_MM):
    """The grid lines of one drawing, and the one test that says two sheets are not registered.

    A grid line is the longest line that carries a label in that drawing: a bubble leader, a tick
    or a break mark beside the same label is shorter, and a comparison against one of those
    measures nothing - on a real sheet it reported 247.7 mm between two identical copies.

    Two sheets are compared axis by axis, and only when the two lines run the same way: two lines
    that are not parallel are not one axis drawn twice, so they are named as not comparable rather
    than counted as a misregistration. The distance is the perpendicular distance from the second
    line to the first line itself, which is the same number wherever the line is measured from -
    a distance from one line's start to the other's middle is not.
    """
    lines = []
    for e, category, _ in classed:
        if category != "grid" or len(e["pts"]) < 2:
            continue
        a, b = e["pts"][0], e["pts"][-1]
        length = math.dist(a, b)
        if length < 1.0:      # a zero-length tick is not a line and has no direction to compare
            continue
        lines.append((length, a, b))
    if not lines:
        return
    points = [p for e, _, _ in classed for p in e["pts"]]
    box = g.bbox(points) if len(points) > 1 else None
    diagonal = math.dist((box[0], box[1]), (box[2], box[3])) if box else 0.0
    required = max(length_floor, _AXIS_LENGTH_SHARE * diagonal)
    longest = max(length for length, _, _ in lines)
    if longest < required:
        model["notes"].append(
            f"{d['id']}: the longest line on an axis layer is {longest:,.0f} mm and a grid line "
            f"has to span {required:,.0f} mm ({_AXIS_LENGTH_SHARE:g} of this "
            f"{'sheet' if space == 'paper' else 'drawing'}'s {diagonal:,.0f} mm diagonal, at "
            f"least {length_floor:,.0f} mm): this layer "
            "holds marks, not axes, and no axis was named from it")
        return
    here = {}
    for length, a, b in lines:
        reach = max(_LABEL_REACH_FLOOR_MM, _LABEL_REACH_SHARE * length)
        label, best = None, reach
        for t in texts:
            if _AXIS_LABEL.match((t["text"] or "").strip()):
                distance = min(math.dist(t["pts"][0], a), math.dist(t["pts"][0], b))
                if distance < best:
                    label, best = t["text"], distance
        if not label:
            continue
        known = here.get(label)
        if known is None or length > known["length"]:
            here[label] = {"start": _xy(a), "end": _xy(b), "length": round(length, 1),
                           "space": space}

    for label, mine in here.items():
        first = next((x for x in model["grids"] if x["label"] == label), None)
        if first is None:
            model["grids"].append({"label": label, "start": mine["start"], "end": mine["end"],
                                   "drawing": d["id"], "length": mine["length"],
                                   "space": mine.get("space", "model")})
            continue
        if first.get("drawing") == d["id"]:
            if mine["length"] > (first.get("length") or 0.0):
                first.update({"start": mine["start"], "end": mine["end"], "length": mine["length"],
                              "space": mine.get("space", first.get("space", "model"))})
            continue
        u = g.unit(g.sub(first["end"], first["start"]))
        v = g.unit(g.sub(mine["end"], mine["start"]))
        middle = ((mine["start"][0] + mine["end"][0]) / 2, (mine["start"][1] + mine["end"][1]) / 2)
        off_axis = math.degrees(math.acos(max(-1.0, min(1.0, abs(g.dot(u, v))))))
        if off_axis > 1.0:
            # not the same axis drawn twice (a label on a line that runs another way): named,
            # never counted as a misregistration, and never dropped without a word
            model.setdefault("grid_not_comparable", []).append(
                {"label": label, "drawing": d["id"], "against": first.get("drawing"),
                 "angle_deg": round(off_axis, 1), "at": _xy(middle), "level": d["level"]})
            model["notes"].append(
                f"{d['id']}: grid {label} runs {round(off_axis, 1)} degrees from the same label on "
                f"{first.get('drawing')}, so the two were not compared: a label on a line running "
                "another way is not the same axis")
            continue
        away = abs(g.cross(u, g.sub(middle, first["start"])))
        if away > 50.0:
            model.setdefault("grid_conflicts", []).append(
                {"label": label, "drawing": d["id"], "against": first.get("drawing"),
                 "distance_mm": round(away, 1), "at": _xy(middle), "level": d["level"]})


def _openings_and_walls(model, d, cfg, classed, floor, height, add):
    segments, layers = [], {}
    for e, category, discipline in classed:
        if category == "wall" and e["type"] != "insert":
            for i, (a, b) in enumerate(_segments_of(e)):
                key = f"{e['handle']}#{i}"
                segments.append((a, b, key))
                layers[key] = (e["layer"], discipline)
    openings = [(e, c) for e, c, _ in classed if c in ("door", "window") and e["type"] == "insert"]
    pieces, paired = pair_segments(segments, cfg["wall_t_min"], cfg["wall_t_max"])
    walls = join_corners(merge_walls(pieces, [(e["center"], e["width"] or 900.0) for e, _ in openings])) \
        if pieces else []
    leftover = sum(math.dist(a, b) for i, (a, b, _) in enumerate(segments)
                   if i not in paired and math.dist(a, b) > cfg["wall_t_max"])
    if leftover:
        model["notes"].append(f"{d['id']}: {leftover / 1000:.1f} m of wall linework has no opposite face "
                              "and was not turned into a wall")
    placed = []
    for w in walls:
        layer, discipline = layers[w["handles"][0]]
        handle = w["handles"][0].split("#")[0]
        add(d, "wall", discipline, g.run_footprint(w["start"], w["end"], w["t"]), floor, floor + height,
            handle, layer, assumed=("height",), handles=w["handles"], start=_xy(w["start"]), end=_xy(w["end"]),
            thickness=round(w["t"], 1))
        placed.append((model["elements"][-1]["id"], w))
    for e, category in openings:
        center, host, offset, best = e["center"], None, 0.0, float("inf")
        for wall_id, w in placed:
            u = g.unit(g.sub(w["end"], w["start"]))
            s = g.dot(g.sub(center, w["start"]), u)
            perpendicular = abs(g.cross(u, g.sub(center, w["start"])))
            local_x = (math.cos(e["angle"]), math.sin(e["angle"]))
            # A door's swing arc inflates its box across the wall, so allow up to the leaf width.
            reach = w["t"] / 2 + (e["width"] * 0.6 if category == "door" else 100)
            if abs(g.cross(u, local_x)) < 0.1 and -1 <= s <= math.dist(w["start"], w["end"]) + 1 \
                    and perpendicular <= reach and perpendicular < best:
                host, offset, best = (wall_id, w), s, perpendicular
        width = e["width"] or (900.0 if category == "door" else 1200.0)
        tall = cfg["door_height"] if category == "door" else cfg["window_height"]
        sill = 0 if category == "door" else cfg["window_sill"]
        if host:
            w = host[1]
            u = g.unit(g.sub(w["end"], w["start"]))
            c = (w["start"][0] + u[0] * offset, w["start"][1] + u[1] * offset)
            half = (u[0] * width / 2, u[1] * width / 2)
            footprint = g.run_footprint((c[0] - half[0], c[1] - half[1]), (c[0] + half[0], c[1] + half[1]), w["t"])
        else:
            footprint = g.run_footprint((center[0] - width / 2, center[1]), (center[0] + width / 2, center[1]), 100)
        add(d, category, "arch", footprint, floor + sill, floor + sill + tall, e["handle"], e["layer"],
            assumed=("height",), host=host[0] if host else None, offset=round(offset, 1),
            width=round(width, 1), sill=sill, block=e["name"])


def _areas(d, cfg, classed, texts, floor, height, add):
    for e, category, discipline in classed:
        if category not in ("column", "slab", "space"):
            continue
        if e["type"] == "insert":
            c, a = e["center"], e["angle"]
            u = (math.cos(a) * e["width"] / 2, math.sin(a) * e["width"] / 2)
            footprint = g.run_footprint((c[0] - u[0], c[1] - u[1]), (c[0] + u[0], c[1] + u[1]), e["depth"]) \
                if e["width"] > 1 and e["depth"] > 1 else []
        else:
            pts = list(e["pts"])
            closed = e["closed"] or (len(pts) > 3 and math.dist(pts[0], pts[-1]) < 2)
            if closed and math.dist(pts[0], pts[-1]) < 2:
                pts = pts[:-1]
            footprint = g.ccw(pts) if closed and len(pts) > 2 else []
        if not footprint or abs(g.area(footprint)) < 100:
            continue
        if category == "column":
            add(d, category, discipline, footprint, floor, floor + height, e["handle"], e["layer"],
                assumed=("height",))
        elif category == "slab":
            add(d, category, discipline, footprint, floor - cfg["slab_thickness"], floor, e["handle"],
                e["layer"], assumed=("thickness", "z"))
        else:
            name = next((t["text"] for t in texts if g.point_in_polygon(t["pts"][0], footprint)), "")
            add(d, category, discipline, footprint, floor, floor + height, e["handle"], e["layer"],
                name=name, area_m2=round(abs(g.area(footprint)) / 1e6, 2))


def _runs(model, d, cfg, classed, texts, floor, height, add):
    runs = [(e, c, disc) for e, c, disc in classed if c in LINEAR and e["type"] != "insert"]
    notes = [dict() for _ in runs]
    for t in texts:
        parsed = parse_annotation(t["text"])
        if not parsed:
            continue
        best, target = cfg["annotation_reach"], None
        for i, (e, category, _) in enumerate(runs):
            if ("dia" in parsed and category != "pipe") or ("size" in parsed and category == "pipe"):
                continue
            for a, b in _segments_of(e):
                distance = g.point_segment_distance(t["pts"][0], a, b)
                if distance < best:
                    best, target = distance, i
        if target is not None:
            notes[target].update(parsed)

    def emit(category, discipline, start, end, width, deep, note, handle, layer, assumed):
        assumed = set(assumed)
        mode, value = note.get("z", (None, None))
        if mode is None:
            assumed.add("z")
            if category == "beam":
                mode, value = "top", height
            else:
                mode, value = "center", cfg[f"{category}_z"]
        z0 = floor + value - (0 if mode == "bottom" else deep if mode == "top" else deep / 2)
        extra = {"diameter": width} if category == "pipe" else {}
        add(d, category, discipline, g.run_footprint(start, end, width), z0, z0 + deep, handle, layer,
            assumed=assumed, start=_xy(start), end=_xy(end), width=width, depth=deep, **extra)

    # Beams and ducts drawn as two faces (no size written) are paired like walls.
    paired_entities = set()
    for category, low, high in (("beam", 150, 800), ("duct", 100, 2000)):
        segments = [(a, b, f"{i}#{k}") for i, (e, c, _) in enumerate(runs)
                    if c == category and "size" not in notes[i]
                    for k, (a, b) in enumerate(_segments_of(e))]
        for piece in pair_segments(segments, low, high, min_overlap=300)[0]:
            members = [int(h.split("#")[0]) for h in piece["handles"]]
            e, _, discipline = runs[members[0]]
            note = {k: v for i in members for k, v in notes[i].items()}
            emit(category, discipline, piece["start"], piece["end"], round(piece["t"], 1),
                 cfg["beam_depth"] if category == "beam" else cfg["duct_height"], note, e["handle"],
                 e["layer"], {"depth"})
            paired_entities.update(members)

    for i, (e, category, discipline) in enumerate(runs):
        if i in paired_entities:
            continue
        note, assumed = notes[i], set()
        if category == "pipe":
            width = deep = note.get("dia", cfg["pipe_dia"])
            if "dia" not in note:
                assumed.add("size")
        else:
            keys = ("beam_width", "beam_depth") if category == "beam" else \
                (f"{category}_width", f"{category}_height")
            width, deep = note.get("size", (cfg[keys[0]], cfg[keys[1]]))
            if "size" not in note:
                assumed.add("size")
        for a, b in _segments_of(e):
            emit(category, discipline, a, b, width, deep, note, e["handle"], e["layer"], assumed)


# ------------------------------------------------------------------ outputs
def quantities(model: dict) -> dict:
    out = {}
    openings = [e for e in model["elements"] if e["category"] in ("door", "window")]
    for e in model["elements"]:
        if e["props"].get("reference"):
            continue
        row = out.setdefault(e["category"], {"count": 0})
        row["count"] += 1
        tall = (e["z1"] - e["z0"]) / 1000
        plan = abs(g.area(e["footprint"])) / 1e6
        if e["category"] in ("wall", "column", "beam", "slab"):
            volume = plan * tall
            if e["category"] == "wall":
                volume -= sum(o["props"]["width"] * (o["z1"] - o["z0"]) * e["props"]["thickness"]
                              for o in openings if o["props"]["host"] == e["id"]) / 1e9
            row["volume_m3"] = row.get("volume_m3", 0) + volume
        if e["category"] in LINEAR + ("wall",):
            row["length_m"] = row.get("length_m", 0) + math.dist(e["props"]["start"], e["props"]["end"]) / 1000
    for row in out.values():
        for key in ("volume_m3", "length_m"):
            if key in row:
                row[key] = round(row[key], 3)
    return out


def views(model: dict, level: str | None = None) -> dict:
    """Core's typed sections, projected from the one element list.

    Nothing here is stored twice: walls, openings, columns and beams are the
    elements of those categories, reshaped. With `level`, only that level.
    """
    elevations = {lv["id"]: lv["elevation"] for lv in model["levels"]}
    out = {"levels": [{"id": lv["id"], "name": lv.get("name", lv["id"]), "elevation": lv["elevation"]}
                      for lv in model["levels"] if level in (None, lv["id"])],
           "walls": [], "openings": [], "columns": [], "beams": []}
    for e in model["elements"]:
        if level not in (None, e["level"]):
            continue
        p = e["props"]
        if e["category"] == "wall":
            out["walls"].append({"id": e["id"], "level": e["level"], "start": p["start"], "end": p["end"],
                                 "thickness": p["thickness"], "height": e["z1"] - e["z0"], "source": e["source"]})
        elif e["category"] in ("door", "window") and p.get("host"):
            out["openings"].append({"id": e["id"], "kind": e["category"], "host": p["host"],
                                    "offset": p["offset"], "width": p["width"], "height": e["z1"] - e["z0"],
                                    "sill": e["z0"] - elevations[e["level"]], "source": e["source"]})
        elif e["category"] == "column" and not p.get("reference"):
            x0, y0, x1, y1 = g.bbox(e["footprint"])
            out["columns"].append({"id": e["id"], "level": e["level"],
                                   "center": [round((x0 + x1) / 2, 1), round((y0 + y1) / 2, 1)],
                                   "width": round(x1 - x0, 1), "depth": round(y1 - y0, 1),
                                   "height": e["z1"] - e["z0"], "source": e["source"]})
        elif e["category"] == "beam":
            out["beams"].append({"id": e["id"], "level": e["level"], "start": p["start"], "end": p["end"],
                                 "width": p["width"], "depth": round(e["z1"] - e["z0"], 1),
                                 "top_offset": round(e["z1"] - elevations[e["level"]], 1), "source": e["source"]})
    return out


def to_canonical_bim1(model: dict, level: str | None = None) -> dict:
    """Core's shape on its own, for a caller that wants only that."""
    return {"schema": "canonical-bim/1", "units": "mm", **views(model, level)}


def project_model(model: dict, generated_at: str = "") -> dict:
    """The one model file: what the project is, what it was built from, and every element.

    It stands on its own years later: the schema version is inside it, every source
    drawing is named by its sha256, the units are stated, the rules the checks ran
    with are carried, and every element says which of its facts were inferred rather
    than read. Nothing else is needed to re-export IFC, BCF, OBJ, the viewer or the
    report from it - `export_from_model_file` does exactly that.
    """
    out = {"schema": SCHEMA, "schema_version": SCHEMA_VERSION, "generator": GENERATOR,
           "generated_at": generated_at, "units": model["units"], "project": model["project"],
           "rules": model.get("rules", {}), "sources": model["sources"], "grids": model["grids"],
           "elements": model["elements"], "unrecognized": model["unrecognized"], "notes": model["notes"],
           "views": {"from": "elements", "function": "unified_bim.model.views",
                     "why": "Core reads walls, openings, columns and beams at the top level. They are "
                            "written here from the same element list on every export, so the file cannot "
                            "hold two versions of one wall."}}
    out.update(views(model))
    out["levels"] = model["levels"]  # the full level record (height included), not the view's summary
    return out


def load_model(path) -> dict:
    """Read the one file back, and refuse a file this engine cannot stand behind."""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != SCHEMA:
        raise ValueError(f"{path.name}: schema is {data.get('schema')!r}, expected {SCHEMA!r}")
    for key in ("units", "levels", "elements"):
        if key not in data:
            raise ValueError(f"{path.name}: no {key!r} in the model file")
    data.setdefault("project", {"name": path.stem})
    data.setdefault("grids", [])
    data.setdefault("sources", [])
    data.setdefault("unrecognized", {})
    data.setdefault("notes", [])
    data.setdefault("rules", {})
    return data
