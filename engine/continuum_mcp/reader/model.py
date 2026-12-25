# SPDX-License-Identifier: GPL-3.0-or-later
"""One drawing in, one model out: the numbers, the ledger, and the drawing of what was read.

This is the single entry point the Core page and the MCP tools both call, so a drawing has
one reading and one set of numbers. `build_model` returns a dict with the canonical model
(`canonical-bim/1`), what the drawing was classified as and why, the counts printed on the
page, the coverage ledger, and the SVG of the plan the reader understood.
"""
from __future__ import annotations

import math
import statistics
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
            # Every height on a drawing is written in metres - "±0.00", "+16.43", "7 m" - and
            # this field is named value_mm, so every one of them is converted here. A level was
            # the exception, and that is how the model came to hold -0.2 and 16.4 under a name
            # that promises millimetres: the shell received 0.2-7.7 where it expected 200-7660,
            # a thousand times too small, and nothing in the field said so.
            value *= 1000.0
            found.append({"kind": kind, "value_mm": round(value, 1), "text": body,
                          "layer": text.get("layer") or "",
                          "at": [round(v, 1) for v in
                                 (text.get("pts") or [text.get("at") or [0.0, 0.0]])[0][:2]]})
            break
    return found



def _elevations(heights):
    """Every elevation the drawing states, grouped by value, with the marks that said it."""
    grouped = {}
    for item in heights or ():
        if item.get("kind") != "level":
            continue
        key = round(float(item.get("value_mm") or 0.0), 2)
        entry = grouped.setdefault(key, {"value_mm": key, "marks": 0, "texts": [], "layers": []})
        entry["marks"] += 1
        if item.get("text") not in entry["texts"]:
            entry["texts"].append(item.get("text"))
        if item.get("layer") and item["layer"] not in entry["layers"]:
            entry["layers"].append(item["layer"])
    return sorted(grouped.values(), key=lambda row: row["value_mm"])


_FLOOR_LEVEL_LAYER = re.compile(r"bodenspiegel|floor.?level|niveau|ffb|fok", re.I)


# The engineering ranges a type has to sit inside to be that type. A value outside the range is
# not a smaller or a larger version of the type: it is another type, or a measurement that is
# measuring something else. 2,250 mm is not a door - it is the distance between two walls - and a
# table that writes "door, 2,250 mm" states a fact that is not true. The numbers are the ordinary
# ranges a structural engineer reads with, and each one is written with the type it belongs to.
RANGES_MM = {
    "door": {"width": (700.0, 1200.0), "height": (2000.0, 2400.0)},
    "window": {"width": (600.0, 2400.0), "sill": (700.0, 1200.0)},
    "wall": {"thickness": (100.0, 400.0)},
    "column": {"width": (200.0, 1200.0)},
    "beam": {"depth": (300.0, 1200.0)},
    "storey": {"height": (2800.0, 4500.0)},
}


def _range_check(openings, walls, columns, beams) -> dict:
    """Every element against the range its own type has to sit inside, counted and named.

    An element outside its range is kept, marked, and given the type it looks like instead of
    being written as the type it was called: a body 600 mm thick is a shear wall or a shaft, not
    a partition, and a "door" 2,250 mm wide is the gap between two walls.
    """
    out: dict = {}

    def run(kind, items, fields, suggest):
        rows = []
        inside = 0
        for item in items:
            bad = []
            for field, (lo, hi) in fields.items():
                value = item.get(field)
                if isinstance(value, (int, float)) and value > 0:
                    if value < lo or value > hi:
                        bad.append({"field": field, "value": round(float(value), 1),
                                    "range": [lo, hi]})
            if bad:
                rows.append({"id": item.get("id"), "outside_range": bad,
                             "suggested_type": suggest(item, bad)})
            else:
                inside += 1
        out[kind] = {"count": len(items), "in_range": inside,
                     "out_of_range": len(rows), "rows": rows[:80]}

    run("door", [o for o in openings if str(o.get("kind")) == "door"],
        RANGES_MM["door"], lambda item, bad: "opening_between_walls")
    run("window", [o for o in openings if str(o.get("kind")) == "window"],
        RANGES_MM["window"], lambda item, bad: "opening_or_panel")
    run("wall", walls, RANGES_MM["wall"],
        lambda item, bad: "shear_wall_or_shaft" if any(b["field"] == "thickness" for b in bad)
        else "wall")
    run("column", columns, RANGES_MM["column"], lambda item, bad: "column_or_pier")
    run("beam", beams, RANGES_MM["beam"], lambda item, bad: "beam_or_band")
    return out


def _distributions(walls, columns, openings) -> dict:
    """What a count cannot say: the spread inside the type.

    "99 columns inside their range" is not a fact about the building. Which sections, how many
    square and how many rectangular, how many walls stand at each thickness - and every number
    here is counted from the elements the reader wrote, never from a range or a default.
    """
    out: dict = {}
    thick: dict = {}
    for w in walls:
        t = w.get("thickness")
        if isinstance(t, (int, float)) and t > 0:
            k = str(int(round(float(t))))
            thick[k] = thick.get(k, 0) + 1
    if thick:
        out["wall_thickness_mm"] = dict(sorted(thick.items(),
                                               key=lambda kv: (-kv[1], -float(kv[0]))))
    sections = []
    square = rectangular = 0
    for c in columns:
        w, d = c.get("width"), c.get("depth")
        if isinstance(w, (int, float)) and isinstance(d, (int, float)) and w > 0 and d > 0:
            sections.append((float(w), float(d)))
            if abs(float(w) - float(d)) <= 1.0:
                square += 1
            else:
                rectangular += 1
    if sections:
        by_area = sorted(sections, key=lambda sec: sec[0] * sec[1])
        out["column_section_mm"] = {
            "count": len(sections), "square": square, "rectangular": rectangular,
            "distinct": len({(round(a, 1), round(b, 1)) for a, b in sections}),
            "min": [round(by_area[0][0], 1), round(by_area[0][1], 1)],
            "max": [round(by_area[-1][0], 1), round(by_area[-1][1], 1)],
        }
    for kind in ("door", "window"):
        widths: dict = {}
        for o in openings:
            if str(o.get("kind")) != kind:
                continue
            wv = o.get("width")
            if isinstance(wv, (int, float)) and wv > 0:
                k = str(int(round(float(wv))))
                widths[k] = widths.get(k, 0) + 1
        if widths:
            out[f"{kind}_width_mm"] = dict(sorted(widths.items(),
                                                  key=lambda kv: (-kv[1], -float(kv[0]))))
    return out


def _drawing_kind(drawing, plan, walls, openings, plates, slabs, foundations):
    """What kind of drawing this is, and the evidence for it - never a default.

    A raft and a floor plan are both plans, and taking one for the other asks for a storey
    height the drawing never had: on 26-3 the app asked 227 bodies for their height while the
    file draws partitions, door symbols and windows. The kind is decided from what the file
    carries, and a drawing whose evidence points two ways is `unknown` with both sides named -
    because a wrong kind is worse than no kind: it decides what every element is called.
    """
    names = [str(n) for n in (drawing.layers or {})]
    low = [n.lower() for n in names]

    def carrying(*needles):
        return sorted({n for n, l in zip(names, low) if any(k in l for k in needles)})

    doors = sum(1 for o in openings if str(o.get("kind")) == "door")
    windows = sum(1 for o in openings if str(o.get("kind")) == "window")
    partitions = carrying("drywall", "masonry", "trennwand", "trockenbau")
    structural = carrying("concrete", "beton", "stahl", "steel")
    details = carrying("detail-")
    storey_levels = len(((plan.get("floor_levels") or {}).get("levels")) or [])
    evidence = {
        "walls": len(walls), "doors": doors, "windows": windows,
        "plates": len(plates), "slab_fills": len(slabs), "foundations": len(foundations),
        "plan_storey_levels": storey_levels,
        "partition_layers": partitions[:4], "structural_layers": structural[:4],
        "detail_layers": details[:4],
    }

    if foundations or (slabs and not doors and not windows):
        kind = "slab_and_foundations"
        reason = (f"{len(foundations)} foundations and {len(slabs)} slab fills, and no door or "
                  f"window symbol in the drawing: nothing here is a storey")
    elif (doors or windows) and partitions:
        kind = "floor_plan"
        reason = (f"{doors} door symbols and {windows} window symbols, with partitions on "
                  f"{', '.join(partitions[:3])}: this is a plan of a storey, not a raft")
        if not storey_levels:
            reason += (f"; and it states no storey level of its own - every elevation mark sits "
                       f"on a detail layer - so a wall's height is not in this drawing")
    elif details and not walls:
        kind = "detail"
        reason = f"{len(details)} detail layers and no wall body: this is a detail sheet"
    else:
        kind = "unknown"
        reason = (f"no rule fits: {len(walls)} wall bodies, {doors} doors, {windows} windows, "
                  f"{len(plates)} plates, {len(slabs)} slab fills, {storey_levels} storey levels")
    return {"kind": kind, "reason": reason, "evidence": evidence}


def _floor_levels(heights):
    """The floor levels, taken only from a layer that names itself for floors.

    An elevation mark on a detail layer states a height; it does not declare a storey. The two
    are counted apart, and a file with no floor-level layer says so instead of presenting its
    elevation marks as floors - or one hard-coded level.
    """
    marks = [item for item in (heights or ()) if item.get("kind") == "level"]
    on_floor_layers = [item for item in marks if _FLOOR_LEVEL_LAYER.search(item.get("layer") or "")]
    if not on_floor_layers:
        return {"levels": [], "reason": (
            f"no layer in the file is named for floor levels: {len(marks)} elevation marks "
            f"over {len({round(float(i.get('value_mm') or 0.0), 2) for i in marks})} values, all "
            f"on detail layers")}
    values = sorted({round(float(item.get("value_mm") or 0.0), 2) for item in on_floor_layers})
    return {"levels": [{"elevation": value, "marks": sum(1 for item in on_floor_layers
                                                         if round(float(item.get('value_mm') or 0.0), 2) == value)}
                       for value in values],
            "reason": "read from the layers named for floor levels"}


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


def _reader_commit(folder) -> str | None:
    """The commit that last changed the reader's own files.

    `git rev-parse HEAD` is the tree's commit, not the reader's: it moves when anything in the
    repository changes, and it says nothing about the code that read the file. On 25 December the
    shell reported the shell's own commit under the name `reader_commit`, and two runs of two
    different readers could not be told apart on the same file with the same bytes. The reader's
    last commit is asked for by path, so it changes when the reader changes and stays when
    something else does.
    """
    import subprocess

    try:
        answer = subprocess.run(["git", "log", "-1", "--format=%h", "--", "."],
                                cwd=str(folder), capture_output=True, text=True, timeout=2)
    except Exception:  # noqa: BLE001 - a missing git is not a reading failure
        return None
    return answer.stdout.strip() or None


def _reader_fingerprint(folder=None) -> str | None:
    """A hash of the reader's own source: the files, not the commit.

    A commit id is a fact about a repository's history, not about the code: a merge in someone
    else's tree names the merge, a rebase renames the same reader, and two identical readers in two
    trees have two commits. On 25 December the shell's tree reported its merge commit as the
    reader's. The content is what read the file, so the content is the identity: the same files in
    another repository hash the same, a different commit hashes the same, and one changed line
    hashes differently.
    """
    import hashlib
    from pathlib import Path

    folder = Path(folder) if folder else Path(__file__).resolve().parent
    files = sorted(folder.glob("*.py"))
    if not files:
        return None
    digest = hashlib.sha256()
    for file in files:
        try:
            digest.update(file.name.encode("utf-8"))
            digest.update(file.read_bytes())
        except OSError:
            continue
    return digest.hexdigest()


def _reader_identity() -> dict:
    """Which reader produced this model: the fingerprint of its files, then the commit.

    A number without the code that made it is not comparable with another number. The fingerprint
    is the primary identity - it is the same in every tree that holds the same files - and the
    commit is the secondary one, for a person who wants to find the history behind it.
    """
    import os
    from pathlib import Path

    version = "1.0"
    folder = Path(__file__).resolve().parent
    commit = os.environ.get("CONTINUUM_READER_COMMIT")
    source = "the CONTINUUM_READER_COMMIT environment" if commit else None
    if not commit:
        commit = _reader_commit(folder)
        source = "the last commit that changed the reader's own files" if commit else None
    return {"reader_version": version,
            "reader_stamp": _reader_fingerprint(folder),
            "reader_stamp_source": "sha256 of the reader's own .py files, by name and content",
            "reader_commit": commit, "reader_commit_source": source}


#: The layer roles whose primitives are supposed to end up on a body. Everything else is the
#: drawing's ink - dimensions, text, hatch and fill, the sheet's frame and its references - and ink
#: that is on no body has not failed to be a body. On 26-3 that is 19,900 of 20,669 primitives, and
#: reading that number as a failure verdict was reading a civil drawing as a broken one.
_GEOMETRY_ROLES = frozenset({"wall", "steel", "door", "glass", "aluminium", "facing", "stone",
                             "insulation", "stair", "window"})


def _coverage_verdict(drawing, walls, openings, columns, stairs, rooms, slabs) -> dict:
    """How much of the geometry reached a body, and how much of the file is ink.

    Two questions, two answers, and neither is the other's reason: `geometry_coverage` is about the
    primitives on layers that should become a body, and `annotation_share` is about the rest, named
    by role. A drawing whose plan is fully read and whose dimensions are not walls is a drawing,
    not a failure.
    """
    carried = set()
    for collection in (walls, openings, columns, stairs, rooms, slabs):
        for item in collection or ():
            carried.update(item.get("prims") or [])
            # A door's drawing is its symbol: the leaves are primitives the file carries, and a
            # body that names them owns them.
            carried.update(item.get("symbol") or [])
            carried.update(item.get("leaves") or [])
    # The sheet is not the building, and the two counts must not be read as one: paper-space
    # primitives are the sheet's own linework, they are named here, and they are not part of the
    # model-space total the ledger divides. On 26-3 that was 22,910 against 20,549 - the same file
    # counted twice under one name.
    paper = [prim for prim in drawing.prims if prim.get("space") == "paper"]
    model_space = [prim for prim in drawing.prims if prim.get("space") != "paper"]
    missing = [prim for prim in model_space if prim.get("id") not in carried]
    by_layer = defaultdict(lambda: defaultdict(int))
    for prim in missing:
        by_layer[prim.get("layer") or ""][prim.get("type") or "unknown"] += 1
    layers = [{"layer": name, "primitives": sum(kinds.values()),
               "types": dict(sorted(kinds.items(), key=lambda kv: -kv[1]))}
              for name, kinds in by_layer.items()]
    layers.sort(key=lambda row: -row["primitives"])
    total = len(model_space)
    roles = {name: (state or {}).get("role") for name, state in (drawing.layers or {}).items()}
    geometry = [prim for prim in model_space if roles.get(prim.get("layer")) in _GEOMETRY_ROLES]
    ink = [prim for prim in model_space if roles.get(prim.get("layer")) not in _GEOMETRY_ROLES]
    geometry_missing = [prim for prim in geometry if prim.get("id") not in carried]
    geometry_by_layer = defaultdict(lambda: defaultdict(int))
    for prim in geometry_missing:
        geometry_by_layer[prim.get("layer") or ""][prim.get("type") or "unknown"] += 1
    geometry_layers = [{"layer": name, "primitives": sum(kinds.values()),
                        "types": dict(sorted(kinds.items(), key=lambda kv: -kv[1]))}
                       for name, kinds in geometry_by_layer.items()]
    geometry_layers.sort(key=lambda row: -row["primitives"])
    ink_by_role = defaultdict(int)
    for prim in ink:
        ink_by_role[roles.get(prim.get("layer")) or "no role"] += 1
    return {"primitives": total, "scope": "model space", "paper_space_primitives": len(paper),
            # The geometry: the primitives on a layer that is supposed to become a body. This is
            # the number that says whether the plan was read.
            "geometry_coverage": {
                "primitives": len(geometry),
                "in_a_body": len(geometry) - len(geometry_missing),
                "not_in_a_body": len(geometry_missing),
                "complete": not geometry_missing,
                "roles": sorted(_GEOMETRY_ROLES & set(roles.values())),
                "reason": None if not geometry_missing else
                          (f"{len(geometry_missing)} of {len(geometry)} primitives on a layer that "
                           f"should become a body are on no body; they are counted by layer and "
                           f"type in `not_in_a_body_by_layer`"),
                "not_in_a_body_by_layer": geometry_layers},
            # The ink: everything else, by role, named. Dimensions, text, hatch and fill, the
            # sheet's frame and its references are the drawing's annotation, and counting them as
            # geometry that failed is the mistake this field exists to stop.
            "annotation_share": {
                "primitives": len(ink),
                "of": total,
                "share": (round(len(ink) / total, 3) if total else None),
                "by_role": dict(sorted(ink_by_role.items(), key=lambda kv: -kv[1])),
                "note": ("the drawing's ink - dimensions, text, hatch and fill, the sheet's frame "
                         "and its references - and not geometry that failed to become a body")}}


def _unclassified(drawing) -> list:
    """Layers no rule named, with how much of the drawing sits on them.

    "other" is a role like any other and a reader that stops there is hiding its own blind
    spot: a drawing in a language the rules do not know reads as zero walls with no reason.
    """
    counts = defaultdict(int)
    kinds = defaultdict(lambda: defaultdict(int))
    for prim in drawing.prims:
        counts[prim["layer"]] += 1
        kinds[prim["layer"]][prim.get("type") or "unknown"] += 1
    rows = []
    for name, state in drawing.layers.items():
        if (state or {}).get("role") not in (None, "other"):
            continue
        # What is on the layer, not only how much: "35 primitives" says nothing a person can
        # check, "35 primitives: 29 line, 6 poly" says whether the layer holds furniture, a fill
        # pattern, or a wall drawn in a way no rule knows.
        rows.append({"layer": name, "primitives": counts.get(name, 0),
                     "types": dict(sorted(kinds.get(name, {}).items(), key=lambda kv: -kv[1]))})
    rows.sort(key=lambda row: -row["primitives"])
    return rows


def _contract_elements(model: dict, unit: str = "mm") -> list:
    """The same elements in the shape the platform's contract asks for.

    One vocabulary for what a thing is (category), the polygon a wall occupies (footprint,
    built from the two faces the reader already paired - never from the axis plus a thickness
    it did not measure), and the numbers under the names the contract uses. Nothing here is
    recomputed: every value is the one the reading produced, renamed and shaped.

    `unit` is the unit those numbers are in. A file that declares no unit and whose own size does
    not decide one keeps its numbers - a reading that produced 0.2 produced 0.2 - and each element
    says `unit: unit_unknown` beside them. The number is not nulled: null reads as "there is no
    thickness", which is a different and false claim, and a blank in a table reads as zero.
    """
    def point(value):
        if not value or len(value) < 2:
            return None
        return [round(float(value[0]), 1), round(float(value[1]), 1)]

    elements = []
    for wall in model.get("walls") or ():
        left, right = wall.get("face_left"), wall.get("face_right")
        footprint = None
        reason = wall.get("thickness_reason") or "no_faces"
        if left and right and len(left) >= 2 and len(right) >= 2:
            ring = [point(left[0]), point(left[-1]), point(right[-1]), point(right[0])]
            if all(ring) and len({tuple(p) for p in ring}) >= 3:
                footprint = ring
                reason = None
        elements.append({
            "id": wall.get("id"), "category": "wall",
            "properties": {"thickness": wall.get("thickness"),
                           "start": point(wall.get("start")), "end": point(wall.get("end")),
                           "length": wall.get("length"), "height": wall.get("height"),
                           "layer": wall.get("layer"), "form": wall.get("form")},
            "footprint": footprint,
            "footprint_reason": reason,
            "geometry": {"axis": wall.get("axis"), "face_left": left, "face_right": right},
            "source": wall.get("source"), "certainty": wall.get("certainty"),
            "unit": unit,
        })
    # A pier left the wall count because it is not a wall. It is still a body the drawing carries,
    # and a body the table counts while the page does not draw it is a screen that disagrees with
    # the numbers - the failure the gate exists to catch. It is drawn here under its own name and
    # not folded back into the walls it left, so the sum of the categories is the element count.
    for pier in model.get("piers") or ():
        left, right = pier.get("face_left"), pier.get("face_right")
        footprint = None
        reason = pier.get("thickness_reason") or "no_faces"
        if left and right and len(left) >= 2 and len(right) >= 2:
            ring = [point(left[0]), point(left[-1]), point(right[-1]), point(right[0])]
            if all(ring) and len({tuple(p) for p in ring}) >= 3:
                footprint = ring
                reason = None
        elements.append({
            "id": pier.get("id"), "category": "pier",
            "properties": {"thickness": pier.get("thickness"),
                           "start": point(pier.get("start")), "end": point(pier.get("end")),
                           "length": pier.get("length"), "height": pier.get("height"),
                           "layer": pier.get("layer"), "form": pier.get("form"),
                           "taken_out_of": "walls: shorter than twice its own thickness"},
            "footprint": footprint,
            "footprint_reason": reason,
            "geometry": {"axis": pier.get("axis"), "face_left": left, "face_right": right},
            "source": pier.get("source"), "certainty": pier.get("certainty"),
            "unit": unit,
        })
    for opening in model.get("openings") or ():
        elements.append({
            "id": opening.get("id"),
            "category": "door" if opening.get("kind") == "door" else "window",
            "properties": {"thickness": None, "width": opening.get("width"),
                           "clear_width": opening.get("clear_width_mm"),
                           "start": point(opening.get("center")), "end": None,
                           "host": opening.get("host"), "host_type": opening.get("host_type"),
                           "inside_wall": opening.get("inside_wall")},
            "footprint": None,
            "footprint_reason": "an opening is a hole in a wall, not a solid of its own",
            "geometry": {"center": point(opening.get("center")), "axis": opening.get("axis")},
            "source": opening.get("source"), "certainty": opening.get("certainty"),
            "unit": unit,
        })
    for column in model.get("columns") or ():
        elements.append({
            "id": column.get("id"), "category": "column",
            "properties": {"thickness": column.get("width"),
                           "start": point(column.get("center")), "end": None},
            "footprint": column.get("outline") or None,
            "footprint_reason": None if column.get("outline") else "no_outline_read",
            "source": column.get("source"), "certainty": column.get("certainty"),
            "unit": unit,
        })
    for stair in model.get("stairs") or ():
        elements.append({
            "id": stair.get("id"), "category": "stair",
            "properties": {"thickness": None, "start": point(stair.get("start")),
                           "end": point(stair.get("end"))},
            "footprint": stair.get("outline") or None,
            "footprint_reason": None if stair.get("outline") else "no_outline_read",
            "source": stair.get("source"), "certainty": stair.get("certainty"),
            "unit": unit,
        })
    for room in model.get("rooms") or ():
        boundary = room.get("boundary") or []
        elements.append({
            "id": room.get("id"), "category": "space",
            "properties": {"thickness": None, "area": room.get("area"),
                           "start": None, "end": None, "walls": room.get("walls")},
            "footprint": [point(p) for p in boundary] if len(boundary) >= 3 else None,
            "footprint_reason": None if len(boundary) >= 3 else "no_closed_boundary",
            "source": "derived", "certainty": room.get("certainty"),
            "unit": unit,
        })
    for slab in model.get("hatch_areas") or ():
        elements.append({
            "id": slab.get("id"), "category": "slab",
            "properties": {"thickness": slab.get("thickness"), "start": None, "end": None},
            "footprint": [point(p) for p in (slab.get("pts") or [])] or None,
            "footprint_reason": None, "source": slab.get("source"),
            "certainty": slab.get("certainty"),
            "unit": unit,
        })
    return elements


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


def _distance_to_walls(point, walls):
    """How far a point stands from the nearest wall body's surface, in mm."""
    best = None
    for wall in walls:
        ax, ay = wall["start"]; bx, by = wall["end"]
        dx, dy = bx - ax, by - ay
        length = dx * dx + dy * dy
        t = 0.0 if length <= 1e-12 else max(0.0, min(1.0, ((point[0] - ax) * dx + (point[1] - ay) * dy) / length))
        gap = math.hypot(point[0] - (ax + t * dx), point[1] - (ay + t * dy)) - (wall.get("thickness") or 0.0) / 2.0
        if best is None or gap < best:
            best = gap
    return best


def _layer_wall_shapes(plan) -> list:
    """Every wall layer with how many distinct (length, thickness) pairs its walls use.

    A layer whose every wall is the same length and the same thickness is one symbol drawn
    again - a table, a case, a block - and not a run of walls. The reader cannot know that
    from a single wall, and a count on its own never shows it: 12 walls reads as 12 walls
    whether they are a building or a drawing of a table. So the count and the number of
    distinct sizes are printed side by side, and the flag is the arithmetic of those two
    numbers and nothing else. It is a described fact, not a verdict.
    """
    by_layer = {}
    for wall in plan.get("walls") or []:
        layer = str(wall.get("layer") or "")
        entry = by_layer.setdefault(layer, {"walls": 0, "sizes": set()})
        entry["walls"] += 1
        entry["sizes"].add((round(float(wall.get("thickness") or 0.0), 3),
                            round(float(wall.get("length") or 0.0), 3)))
    out = []
    for layer in sorted(by_layer):
        entry = by_layer[layer]
        distinct = len(entry["sizes"])
        out.append({
            "layer": layer,
            "walls": entry["walls"],
            "distinct": distinct,
            "layer_symbol_like": bool(entry["walls"] >= 3 and distinct == 1),
        })
    return out


def _zero_notes(drawing, plan, counts, heights=()):
    """Every count that came out zero, with what was seen and counted in its place.

    A zero printed alone reads as "the file has none of these". When the file carries the
    thing in a form the rule did not accept, the reader has to say what it looked at: how
    many primitives, on which layer, and how far they stood from what would have made them
    count. Otherwise a rule change reads as a loss, and nobody can tell which it was.
    """
    notes = []
    roles = {name: (value or {}).get("role") for name, value in (drawing.layers or {}).items()}
    walls = plan.get("walls") or []
    leaves = plan.get("opening_leaves") or []

    def prims_with_role(role):
        return [p for p in drawing.prims if roles.get(p.get("layer")) == role]

    if not counts.get("walls"):
        layers = sorted({p.get("layer") or "(no layer)" for p in drawing.prims})
        notes.append({
            "count": "walls", "value": 0, "seen": len(drawing.prims),
            "line": (f"0 walls · form {plan.get('wall_form')} ({plan.get('wall_form_reason') or 'no reason recorded'})"
                     f" · {len(layers)} layers read, none carrying a face pair"),
        })
    if not counts.get("openings"):
        # No wall to be cut: the symbols are on the page, the wall they belong to is not.
        symbols = [l for l in leaves if (l.get("kind") or "").lower() in ("door", "window")]
        by_layer = {}
        for leaf in symbols:
            by_layer[leaf.get("layer") or "(no layer)"] = by_layer.get(leaf.get("layer") or "(no layer)", 0) + 1
        named = ", ".join(f"{count} on {layer}" for layer, count in
                          sorted(by_layer.items(), key=lambda kv: -kv[1])[:4])
        notes.append({
            "count": "openings", "value": 0, "seen": len(symbols),
            "line": (f"0 openings · {counts.get('walls', 0)} wall bodies and "
                     f"{counts.get('walls_axis_only', 0)} wall axes in the file · "
                     + (f"{len(symbols)} door/window symbols left as leaves ({named})"
                        if symbols else "no door or window symbol on the page")),
        })
    if not counts.get("windows"):
        win = prims_with_role("window")
        if not win:
            # No window layer at all is a fact too: it is not the same as a window layer the
            # rule could not accept, and a bare 0 does not say which one this is.
            window_layers = sorted({p.get("layer") or "(no layer)" for p in drawing.prims
                                    if roles.get(p.get("layer")) == "window"})
            notes.append({
                "count": "windows", "value": 0, "seen": 0, "layers": window_layers,
                "line": (f"0 windows · no window layer in the file: {len(drawing.layers)} layers read, "
                         f"{len(window_layers)} of them named for windows"),
            })
        else:
            arcs = sum(1 for p in win if p.get("r"))
            layers = sorted({p.get("layer") for p in win})
            paired = [l for l in leaves if (l.get("kind") or "").lower() == "window"]
            gaps = [d for d in (_distance_to_walls(l.get("center") or (0.0, 0.0), walls) for l in paired)
                    if d is not None]
            nearest = f"{min(gaps):.0f} mm" if gaps else "no wall to measure to"
            median = f"{statistics.median(gaps):.0f} mm" if gaps else "no wall to measure to"
            inside = sum(1 for d in gaps if d <= 300.0)
            notes.append({
                "count": "windows", "value": 0, "seen": len(win),
                "arcs": arcs, "pieces": len(win) - arcs, "symbols": len(paired),
                "layers": layers, "inside_wall": inside,
                "nearest_wall_mm": round(min(gaps), 1) if gaps else None,
                "median_wall_mm": round(statistics.median(gaps), 1) if gaps else None,
                "line": (f"0 windows in a wall · {', '.join(layers)} carries {len(win)} primitives "
                         f"= {max(arcs, len(win) - arcs)} window symbols ({arcs} arcs + {len(win) - arcs} pieces), "
                         f"paired into {len(paired)} by the tick rule, {inside} inside a wall body, "
                         f"nearest {nearest}, median {median}"),
            })
    if not counts.get("doors"):
        door = prims_with_role("door")
        layers = sorted({p.get("layer") for p in door})
        door_leaves = sum(1 for l in leaves if (l.get("kind") or "").lower() == "door")
        # A door symbol that fills an opening is that opening's leaf, so the note names the
        # opening it went into: "0 doors" alone reads as "the door is missing".
        held = sorted({f"L{l.get('opening_index')}" for l in leaves if l.get("opening_index")})
        in_openings = counts.get("leaves_in_openings", 0)
        notes.append({
            "count": "doors", "value": 0, "seen": len(door), "layers": layers,
            "line": (f"0 doors in a gap · {len(door)} door-layer primitives on "
                     f"{', '.join(layers) or 'no door layer'} = {door_leaves} door symbols, "
                     f"{in_openings} leaves inside {counts.get('openings_with_leaves', 0)} "
                     f"opening{'' if counts.get('openings_with_leaves', 0) == 1 else 's'} "
                     f"({counts.get('leaves_unattached', 0)} unattached)"),
        })
    if not counts.get("columns"):
        notes.append({"count": "columns", "value": 0, "seen": 0,
                      "line": "0 columns · no column block or column outline on any column layer"})
    if not counts.get("stairs"):
        notes.append({"count": "stairs", "value": 0, "seen": 0,
                      "line": "0 stairs · no stair run or stair block on any stair layer"})
    if not counts.get("rooms"):
        derived = counts.get("rooms_derived", 0)
        notes.append({
            "count": "rooms", "value": 0, "seen": derived,
            "line": (f"0 rooms measured · {derived} spaces derived from walls closing on each other, "
                     f"0 closed floor outlines to measure"),
        })
    floors = _floor_levels(heights)
    marks = _elevations(heights)
    if not floors.get("levels") and marks:
        notes.append({
            "count": "levels", "value": 0, "seen": sum(row["marks"] for row in marks),
            "line": ("0 floor levels · " + str(sum(row["marks"] for row in marks))
                     + " elevation marks over " + str(len(marks)) + " values ("
                     + ", ".join("%+.2f" % row["value_mm"] for row in marks[:4])
                     + (" ..." if len(marks) > 4 else "")
                     + ") · " + str(floors.get("reason"))),
        })
    if not counts.get("plates"):
        notes.append({"count": "plates", "value": 0, "seen": 0,
                      "line": "0 plates · no wall body closed at both ends by its own caps"})
    return notes


def _walls_are_structure(walls, min_walls: int = 1) -> tuple[bool, str]:
    """Whether another recogniser's walls are a building or an accident.

    The second recogniser in this tree pairs each line with its nearest parallel partner and
    accepts the pair with no further test. On the ASCII museum sheet that is five walls at
    112.3, 111.5, 149.2, 151.2 and 340.0 mm, on a drawing whose own reader found no wall form
    at all and whose subject is 36 door symbols. A building agrees on its thicknesses and its
    walls meet each other; five pairs that share neither are lines that happen to run side by
    side, and adopting them puts walls on a page that has none.

    The test is the one the primary reader applies to a named wall layer: enough walls to be
    structure, most of them at one thickness, and most of them joined to another wall.
    """
    if len(walls) < min_walls:
        return False, f"{len(walls)} walls is fewer than {min_walls}: not a building"
    # A drawing can hold one wall - a wall drawn around its own centre line is one wall - and one
    # wall cannot disagree with itself. The thickness and joining tests need neighbours to mean
    # anything, so they are asked only where there are neighbours to ask about.
    ts = sorted(float(w["thickness"]) for w in walls)
    median = ts[len(ts) // 2]
    agree = sum(1 for t in ts if abs(t - median) <= 0.2 * max(median, 1.0))
    if len(ts) >= 3 and agree < 0.7 * len(ts):
        return False, (f"{agree} of {len(ts)} walls agree on a thickness (median {median:.1f} mm); "
                       f"thicknesses {', '.join(f'{t:.1f}' for t in ts)}")
    joined = 0
    for i, a in enumerate(walls):
        for j, b in enumerate(walls):
            if i == j:
                continue
            if (abs(a["start"][0] - b["start"][0]) <= 50.0 and abs(a["start"][1] - b["start"][1]) <= 50.0) \
                    or (abs(a["start"][0] - b["end"][0]) <= 50.0 and abs(a["start"][1] - b["end"][1]) <= 50.0) \
                    or (abs(a["end"][0] - b["start"][0]) <= 50.0 and abs(a["end"][1] - b["start"][1]) <= 50.0) \
                    or (abs(a["end"][0] - b["end"][0]) <= 50.0 and abs(a["end"][1] - b["end"][1]) <= 50.0):
                joined += 1
                break
    if len(walls) >= 3 and joined < 0.4 * len(walls):
        return False, f"{joined} of {len(walls)} walls meet another wall: they stand alone"
    return True, f"{len(walls)} walls, {agree} at one thickness, {joined} joined"


def _curved_walls_with_length(curved_walls):
    """A curved wall carries the length of its arc, and the angle it was measured over.

    A schedule of quantities stops at a curved wall that has two radii and a thickness and no
    length: r and theta are both in the file, and the length is r x theta. The sweep is stated
    with where it came from - a ring that closes on itself sweeps 360 degrees, and that is a
    reading of the drawing (it is closed), not an assumption about it.
    """
    out = []
    for wall in curved_walls or []:
        item = dict(wall)
        sweep = item.get("sweep_deg")
        source = item.get("sweep_source")
        if sweep is None:
            if item.get("closed") or item.get("closed_ring"):
                sweep, source = 360.0, "closed_ring"
            elif (item.get("arcs") or 0) >= 3 and (item.get("faces") or 0) == 2:
                # Two faces, each drawn as three arcs or more, with no angle stated anywhere: a
                # ring that closes on itself. Four arcs make the full circle on 26-3's WC01.
                sweep, source = 360.0, "closed_ring_of_arcs"
            elif item.get("start_deg") is not None and item.get("end_deg") is not None:
                sweep, source = (float(item["end_deg"]) - float(item["start_deg"])) % 360.0, "stated_angles"
            else:
                sweep, source = None, "not_stated"
        item["sweep_deg"] = sweep
        item["sweep_source"] = source
        r_inner, r_outer = item.get("r_inner"), item.get("r_outer")
        if sweep is not None and r_inner is not None and r_outer is not None:
            radius = (float(r_inner) + float(r_outer)) / 2.0
            item["radius_mm"] = round(radius, 1)
            item["arc_length_mm"] = round(radius * math.radians(float(sweep)), 1)
        else:
            item["arc_length_mm"] = None
        out.append(item)
    return out


def face_span_of(wall, prims_by_id):
    """The span of the faces a wall was read from, and how many hatch lines were left out.

    A hatch line is fill the reader generated from a HATCH, not a face of the wall. One of them
    runs past the wall's own line - on the merged tree W020 carries a hatch line from 18,440 to
    19,022.9 on a_bu_concrete_xxx-u1, which made face_span_mm 6,722.9 instead of 6,140 - so the
    face span is measured from the faces only, and every one left out is counted. A filter that
    says nothing is how that number reached a test with nothing in the output naming its cause.
    """
    (x1, y1), (x2, y2) = wall["start"], wall["end"]
    dx, dy = x2 - x1, y2 - y1
    axis_length = math.hypot(dx, dy) or 1.0
    ux, uy = dx / axis_length, dy / axis_length
    reach = []
    ignored = 0
    for prim_id in wall.get("prims") or ():
        prim = prims_by_id.get(prim_id) or {}
        if prim.get("type") == "hatch_line":
            ignored += 1
            continue
        for q in prim.get("pts") or ():
            reach.append((q[0] - x1) * ux + (q[1] - y1) * uy)
    span = round(max(reach) - min(reach), 1) if reach else round(wall.get("length") or 0.0, 1)
    return span, ignored


def _band_evidence(drawing) -> dict:
    """How many bands a drawing offers: parallel pairs, and how many are closed at both ends.

    A wall is a pair of parallel faces closed at both ends by a cap that crosses both of them.
    Counting only the pairs is not enough - 12-.dwg offers 95,148 of them - and counting only a
    perpendicular line somewhere inside the overlap is worse, because any line in the drawing
    sits inside any span. The cap has to span the two faces itself.
    """
    from . import plan as _plan

    segs = _plan._segments(drawing, {prim.get("layer") for prim in drawing.prims
                                     if prim.get("layer")})
    by_orientation = {}
    for seg in segs:
        by_orientation.setdefault(seg["o"], []).append(seg)
    pairs = capped = 0
    for orientation, group in by_orientation.items():
        group.sort(key=lambda seg: seg["off"])
        others = by_orientation.get("V" if orientation == "H" else "H", ())
        for index, first in enumerate(group):
            for second in group[index + 1:]:
                gap = second["off"] - first["off"]
                if gap < 50:
                    continue
                if gap > 600:
                    break
                lo, hi = max(first["a"], second["a"]), min(first["b"], second["b"])
                if hi - lo < 0.5 * min(first["b"] - first["a"], second["b"] - second["a"]):
                    continue
                pairs += 1
                ends = sum(1 for cap in others
                           if lo - 1 <= cap["off"] <= hi + 1
                           and cap["a"] <= first["off"] + 1 and cap["b"] >= second["off"] - 1)
                if ends >= 2:
                    capped += 1
    return {"segments": len(segs), "pairs_50_600_mm": pairs, "closed_at_both_ends": capped}


def _storey_codes(prims) -> dict:
    """The storeys the sheets themselves name, from the sheet names.

    A sheet is called A4A-F04-A01_100: the F-number is the storey the drawing belongs to.
    The plan's geometry sits in model space and carries no sheet of its own, so the sheet a
    storey is named after is the strongest evidence the file gives - stronger than a layer
    name, which carries material, and than a level mark, which belongs to the detail sheet
    that draws the section rather than to the plan it is stacked over.
    """
    import re as _re
    codes: dict[str, list] = {}
    for prim in prims:
        layout = str(prim.get("layout") or "")
        if not layout:
            continue
        found = _re.search(r"F(\d{1,3})", layout, _re.IGNORECASE)
        if not found:
            continue
        codes.setdefault("F" + found.group(1), []).append(layout)
    return codes


def _levels_from_the_drawing(prims, declared_storeys) -> tuple[list, dict]:
    """The levels the drawing actually holds, and where each level's authority comes from.

    The single level this replaced was written by hand - one level, elevation 0 - so every
    element in every file lived on L1 and a plate for L2 was asked for over a level that had
    no walls, and refused. The storeys the file DECLARES (the level marks on a section sheet)
    are kept apart from the storeys it DRAWS: 6 declared and 1 drawn is a fact about the
    drawing, not six levels to invent plates for.
    """
    sheets = _storey_codes(prims)
    report = {"sheets": {code: sorted(set(names)) for code, names in sheets.items()},
              "storeys_declared": len(declared_storeys or []),
              "storeys_drawn": len(sheets)}
    if not sheets:
        return ([{"id": "L1", "name": "Level 1", "elevation": 0.0, "source": "none",
                  "why": "no sheet names a storey, so the drawing is one level"}], report)
    levels = []
    for index, code in enumerate(sorted(sheets)):
        levels.append({"id": code, "name": f"Storey {code}", "elevation": 0.0,
                       "source": "sheet", "sheets": sorted(set(sheets[code])),
                       "index": index})
    report["storeys_drawn"] = len(levels)
    return levels, report


def _element_handles(drawing, *groups):
    """The file's own handles for each element's primitives, and on the element itself.

    `prims` is the reader's name for a primitive ("P04838"): stable across reads, and not the
    drawing's. The DXF handle (group code 5, "C0394") is what a person can search for in AutoCAD
    and what a schedule can be audited against, so every element carries the handles of its own
    primitives under `handles`, and the map of all of them is returned for a caller that wants
    one lookup instead of a walk.
    """
    by_id = {p.get("id"): p.get("handle") for p in getattr(drawing, "prims", ()) or ()}
    out = {}
    for group in groups:
        for element in group or ():
            ids = list(element.get("prims") or ())
            handles = [by_id[i] for i in ids if by_id.get(i)]
            element["handles"] = handles
            out[element.get("id")] = handles
    return out


def _wall_lengths(walls, openings, facades=None):
    """The wall length, in the two senses that are both true, and the facade in four parts.

    `solid` is ink: the wall run less the openings hosted in it. `through_openings` is the run
    itself, the length a person means by "the wall". A facade is measured on the envelope: the
    extent of its line, the solid between the panels, the glazing in the openings, and the corner
    zone where nothing is drawn - named, because a corner is not a window and not a wall.
    """
    hosted = {}
    for opening in openings or ():
        host = opening.get("host")
        if not host:
            continue
        hosted.setdefault(host, []).append(opening)
    short_of_measure = []
    def sums(group):
        run = sum((w.get("length") or 0.0) for w in group)
        glass = 0.0
        solid = 0.0
        count = 0
        unmeasured = 0
        for w in group:
            inside = hosted.get(w.get("id"), [])
            # An opening whose width is not measured is not a zero-width opening: nothing is
            # subtracted for it, and the wall that carries it is named as short of measure. A
            # `None` summed as 0.0 is a value in the place of an absence, the same defect as a
            # wall extruded to 3,000 mm nobody read.
            measured = [o for o in inside if o.get("width") is not None]
            missing = [o for o in inside if o.get("width") is None]
            if missing:
                short_of_measure.append(w.get("id"))
            unmeasured += len(missing)
            cut = sum((o.get("width") or 0.0) for o in measured)
            glass += cut
            solid += (w.get("length") or 0.0) - cut
            count += len(inside)
        return {"walls": len(group), "solid": round(solid, 1), "through_openings": round(run, 1),
                "openings": count, "opening_length": round(glass, 1),
                "openings_unmeasured": unmeasured}
    interior = [w for w in (walls or ()) if w.get("form") != "facade"]
    facade = [w for w in (walls or ()) if w.get("form") == "facade"]
    curved = list(facades or ())
    out = {"interior": sums(interior), "facade": sums(facade),
           "curved": {"walls": len(curved),
                      "through_openings": round(sum((c.get("length") or 0.0) for c in curved), 1)}}
    # The envelope, per line: its extent is from the first panel to the last, and the corner zone
    # is what is left when the panels and the glazing are taken out of it.
    lines = {}
    for w in facade:
        (x1, y1), (x2, y2) = w.get("start") or (0, 0), w.get("end") or (0, 0)
        if abs(x1 - x2) < 1.0:
            key = ("x", round(x1))
            lo, hi = sorted((y1, y2))
        else:
            key = ("y", round(y1))
            lo, hi = sorted((x1, x2))
        a, b = lines.get(key, (lo, hi))
        lines[key] = (min(a, lo), max(b, hi))
    extent = sum(hi - lo for (lo, hi) in lines.values())
    f = out["facade"]
    # The corner zone: what is left of the envelope line when the panels and their glazing are
    # taken out. On 26-3 it is 4 x 6,940 mm, and the band either side of the line holds glazing,
    # aluminium and steel (measured: a_bu_glass_s, A_BU_ALU_S, a_bu_steel_s, a_bu_steel_e,
    # a_bu_floorcover_e_U1, __insert_block), so it is a bay of the facade and not a hole. It is
    # named with its own state until the band rule is written into the reader and tested.
    corner_zone = round(extent - f["solid"] - f["opening_length"], 1)
    out["facade"].update({
        "extent": round(extent, 1),
        "solid_ratio": round(f["solid"] / extent, 3) if extent else None,
        "corner_zone": corner_zone,
        "corner_zone_state": "glazed_measured_not_yet_summed",
        "lines": {f"{axis}{value}": {"extent": round(hi - lo, 1)}
                  for (axis, value), (lo, hi) in sorted(lines.items())},
    })
    # The totals are added here, by the code that owns the rows, and not by whoever is reading
    # them: on 25 December two people added the same column in their heads in the same hour and
    # both got it wrong. A total that is typed is a defect waiting to happen; this one is summed.
    out["openings_are"] = "inside_the_wall"
    out["totals"] = {
        "solid": round(out["interior"]["solid"] + out["facade"]["solid"]
                       + out["curved"]["through_openings"], 1),
        "through_openings": round(out["interior"]["through_openings"] + out["facade"]["through_openings"]
                                  + out["curved"]["through_openings"], 1),
        "note": ("curved has no separate solid length: its arc is one run, so it is counted once "
                 "in both columns"),
    }
    out["walls_short_of_measure"] = {
        "count": len(short_of_measure),
        "walls": sorted(set(short_of_measure)),
        "why": ("the wall carries an opening whose width is not measured: its solid length is "
                "not claimed, because nothing is subtracted for an unmeasured opening"),
    }
    out["unhosted_openings"] = {
        "count": sum(1 for o in openings or () if not o.get("host")),
        "length": round(sum((o.get("width") or 0.0) for o in openings or () if not o.get("host")), 1),
        "named": [{"id": o.get("id"), "width": o.get("width"), "handles": o.get("handles")}
                  for o in openings or () if not o.get("host")],
    }
    return out


def build_model(path, wall_height: float | None = None, svg_path: str | None = None,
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

        fallback = {}
        try:
            # The two readers name the same shapes differently - one says "line", the other
            # "LINE" - and a recogniser fed the wrong names finds nothing and blames the file.
            names = {"line": "LINE", "poly": "LWPOLYLINE", "circle": "CIRCLE", "text": "TEXT",
                     "insert": "INSERT", "point": "POINT", "solid": "SOLID"}
            other = autodesk_model.recognize(
                [{**dict(prim), "type": names.get(str(prim.get("type")).lower(), str(prim.get("type")).upper())}
                 for prim in model_only.prims])
        except Exception as exc:  # a reader that fails is a fact, not a silence
            other = {}
            fallback = {"failed": f"{type(exc).__name__}: {exc}"}
        if other:
            fallback.update({"segments_read": other.get("segments_read"),
                             "layers_searched": other.get("layers_searched"),
                             "walls_read": len(other.get("walls") or ())})
        if other.get("walls"):
            # The file-level test first: a drawing with hundreds of walls and no dimension
            # primitive anywhere is a lattice, not a building. example_r13 (a table of slats)
            # read 603 walls this way; 26-3 carries 5,316 dimension primitives. The wall-level
            # structural test below is the second net, and the model-level refusal the third.
            _dims = sum(1 for prim in drawing.prims
                        if (drawing.layers.get(prim.get("layer")) or {}).get("role") == "dimension")
            if len(other["walls"]) > 50 and _dims == 0:
                plan["recogniser_rejected"] = {
                    "recogniser": "programs/autodesk/tools/model.py",
                    "source": "fallback",
                    "walls": len(other["walls"]),
                    "reason": "walls_without_a_dimension_anywhere",
                    "detail": (f"{len(other['walls'])} walls from a file with no dimension "
                               f"primitive: a lattice, a grid or a hatch, not a building")}
                drawing.notes.append(
                    f"{len(other['walls'])} walls were read by the fallback and refused: the "
                    f"file carries no dimension primitive")
                other = {}
        if other.get("walls"):
            _ok, _why = _walls_are_structure(other["walls"])
            if not _ok:
                # The fallback exists so a page never says "nothing to build" over a plan
                # full of walls. It must not say "five walls" over a plan full of door
                # symbols: a fallback with no structural test trades one wrong answer for
                # a worse one, because a wrong zero is visible and a wrong wall is not.
                plan["recogniser_rejected"] = {
                    "recogniser": "programs/autodesk/tools/model.py",
                    "walls": len(other["walls"]), "reason": _why}
                drawing.notes.append(
                    f"programs/autodesk/tools/model.py read {len(other['walls'])} walls in "
                    f"this file and they were not adopted: {_why}")
                other = {}
            if _ok:
                # The form says which reader drew these walls. Left as "none" it would tell
                # the page there are no walls while the model carries them.
                plan["wall_form"] = "fallback_two_faces"
                plan["wall_form_reason"] = (
                    f"{len(other['walls'])} walls read by programs/autodesk/tools/model.py: "
                    f"{_why}")
                plan["walls"] = [
                    {"id": w["id"], "start": tuple(w["start"]), "end": tuple(w["end"]),
                     "thickness": w["thickness"], "height": wall_height,
                     "height_source": "declared" if wall_height else "none", "layer": w["layer"],
                     "form": "straight", "path": [tuple(w["start"]), tuple(w["end"])],
                     "length": math.hypot(w["end"][0] - w["start"][0], w["end"][1] - w["start"][1]),
                     "source": {"layer": w["layer"], "form": "straight"}}
                    for w in other["walls"]]
                plan["openings"] = [
                    {"id": o["id"], "kind": o["kind"], "host": o.get("host"), "axis_coordinate_mm": o.get("axis_coordinate_mm"),
                     "width": o["width"],
                     # The fallback reader states no height and no sill either: they are carried
                     # as absent, and the shell says `unstated` instead of taking 2,100 mm.
                     "height": o.get("height"), "height_source": "unstated",
                     "sill": o.get("sill"), "sill_source": "unstated",
                     "layer": o.get("layer", ""),
                     # The page marks an opening at the point it was drawn at; an opening read
                     # without one is placed at the middle of the wall it sits in.
                     "center": o.get("center") or ((o.get("host_wall") or {}).get("center") if isinstance(o.get("host_wall"), dict) else None)
                               or (0.0, 0.0),
                     "symbol": o.get("symbol")}
                    for o in (other.get("openings") or [])]
                plan["recogniser"] = "programs/autodesk/tools/model.py"
                drawing.notes.append(
                    f"{len(plan['walls'])} walls and {len(plan['openings'])} openings were read by "
                    f"programs/autodesk/tools/model.py: the page's own recogniser found none in this file")
    verdict = classify(drawing, plan)

    walls = [{"id": w["id"], "start": w["start"], "end": w["end"],
              "axis": w.get("axis"), "face_left": w.get("face_left"),
              "face_right": w.get("face_right"),
              "thickness": w["thickness"], "height": wall_height,
              "height_source": "declared" if wall_height else "none", "layer": w["layer"],
              "form": w["form"], "path": w.get("path") or [w["start"], w["end"]],
              "length": w.get("length") or math.hypot(w["end"][0] - w["start"][0],
                                                      w["end"][1] - w["start"][1]),
              "prims": w.get("prims") or [],
              # The fill primitives this wall is measured against, and whether it has any: a
              # wall you cannot tell a hatched one from is a wall whose material is unknown.
              # They are in `prims` too - this is the same fact under its own name, so a page
              # can say "hatched" without knowing how a wall's primitives are numbered.
              "hatch_prims": w.get("hatch_prims") or [],
              "hatched": bool(w.get("hatch_prims")), "certainty": "observed",
              "source": {"layer": w["layer"], "form": w["form"]}}
             for w in plan["walls"]]
    # The bodies taken out of the walls as piers, in the same shape as a wall: the page draws them
    # under their own category, so the screen and the table carry one number between them.
    piers = [{"id": w["id"], "start": w["start"], "end": w["end"],
              "axis": w.get("axis"), "face_left": w.get("face_left"),
              "face_right": w.get("face_right"),
              "thickness": w["thickness"], "height": wall_height,
              "height_source": "declared" if wall_height else "none", "layer": w["layer"],
              "form": w.get("form"), "path": w.get("path") or [w["start"], w["end"]],
              "length": w.get("length") or math.hypot(w["end"][0] - w["start"][0],
                                                      w["end"][1] - w["start"][1]),
              "prims": w.get("prims") or [], "certainty": "observed",
              "source": {"layer": w["layer"], "form": w.get("form")}}
             for w in (plan.get("piers") or [])]
    # A record's span and the span of the lines it was read from are two numbers, and on 26-3
    # the record is shorter than its own line on 101 of 185 walls: the body takes one face's
    # extent - the shorter of the two - while the other face of the same wall runs past it
    # (W180: faces 3,525 and 7,200, body 3,525). Neither number is dropped - `span_mm` is the
    # body, `face_span_mm` is the longest line it was read from.
    # A wall outside the drawing's own stated extent is named, not dropped from a coverage figure
    # that quietly measures the header instead of the drawing. The header extent is in the file's
    # declared units and the walls are in millimetres, so the extent is scaled to match them.
    _hdr_min, _hdr_max = drawing.meta.get("extmin"), drawing.meta.get("extmax")
    _unit_scale = drawing.meta.get("scale_mm") or 1.0
    if _hdr_min and _hdr_max and None not in list(_hdr_min) + list(_hdr_max):
        _x0, _y0 = _hdr_min[0] * _unit_scale, _hdr_min[1] * _unit_scale
        _x1, _y1 = _hdr_max[0] * _unit_scale, _hdr_max[1] * _unit_scale
        _outside = []
        for wall in walls:
            points = [wall.get("start"), wall.get("end")] + list(wall.get("path") or ())
            points = [point for point in points if point]
            if points and not any(_x0 - 1 <= point[0] <= _x1 + 1 and _y0 - 1 <= point[1] <= _y1 + 1
                                  for point in points):
                _outside.append({"id": wall["id"], "layer": wall.get("layer")})
        plan["walls_outside_header_extent"] = {"count": len(_outside),
                                              "named": _outside[:20],
                                              "extent_mm": [round(_x1 - _x0, 1), round(_y1 - _y0, 1)]}
    else:
        plan["walls_outside_header_extent"] = {"count": None,
                                              "reason": "the file states no extent in its header"}
    _prims_by_id = {prim.get("id"): prim for prim in drawing.prims if prim.get("id")}
    _ignored_hatch_lines = 0
    for wall in walls:
        wall["span_mm"] = round(wall.get("length") or 0.0, 1)
        wall["face_span_mm"], ignored = face_span_of(wall, _prims_by_id)
        wall["face_span_ignored_hatch_lines"] = ignored
        _ignored_hatch_lines += ignored
    # One builder made each opening in `plan.py`, and this list is that record with its id
    # added: every field the record was created with travels, none is re-picked from a list. The
    # record used to be built a second time here, field by field, and the fields this list did
    # not know about were dropped while a height it did not read was written in their place
    # (2,100 mm for a door, 1,200 for a window, sill 0 and 900) - a door 2,100 mm tall on a
    # drawing that states no door height at all. A field a reader has not measured is `None` and
    # says so by name in its `_source`; nothing is filled in here.
    openings = []
    for index, o in enumerate(plan["openings"], start=1):
        record = dict(o)
        record["id"] = f"{'D' if o['kind'] == 'door' else 'O'}{index:03d}"
        # The leaves that fill this opening, by the same index the leaves carry: a leaf is
        # counted inside its opening, not as a symbol loose on the page. The opening's own
        # leaves came with the record; these are the loose ones attached to it by index.
        record["leaves"] = list(o.get("leaves") or []) + [
            f"L{position:03d}" for position, leaf in
            enumerate(plan.get("opening_leaves") or [], start=1)
            if leaf.get("opening_index") == index]
        openings.append(record)
    columns = [{"id": f"C{index:03d}", "center": c["center"],
                "hatch_prims": c.get("hatch_prims") or [],
                "width": c["width"], "depth": c["depth"], "height": wall_height,
                "height_source": "declared" if wall_height else "none",
                "block": c["block"], "layer": c["layer"], "prims": c.get("prims") or [],
               "certainty": "observed"}
               for index, c in enumerate(plan["columns"], start=1)]
    stairs = [{"id": f"S{index:03d}", "prims": s.get("prims") or [], "certainty": "observed",
               "bbox": s["bbox"], "width": s["width"],
               "length": s["length"], "treads": s["treads"]}
              for index, s in enumerate(plan["stairs"], start=1)]

    plates = [{"id": p["id"], "kind": p.get("kind", "slab_edge"), "prims": p.get("prims") or [],
               "hatch_prims": p.get("hatch_prims") or [],
               "certainty": "observed",
               "start": p["start"],
               "end": p["end"], "thickness": p["thickness"], "length": p["length"],
               "layer": p["layer"]} for p in plan.get("plates") or []]
    facades = [{"id": f["id"], "start": f["start"], "end": f["end"],
                "thickness": f["thickness"], "height": wall_height,
                "length": f.get("length"), "layer": f["layer"], "form": f.get("form"),
                "layers": f.get("layers") or [], "prims": f.get("prims") or [],
                "certainty": "observed",
                "source": {"layer": f["layer"], "form": f.get("form")}}
               for f in plan.get("facades") or []]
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
                          "height_mm": prim.get("height"), "rotation_deg": prim.get("rotation"),
                          "layer": prim["layer"], "role": role,
                          # Which space the word belongs to, and which sheet: the page draws a
                          # sheet, and a word with no space on it is a word the page can only
                          # place by guessing from its coordinates. The title of this drawing
                          # is a text on Detail-Frame in paper space, and it reached the page
                          # with nothing saying so.
                          "space": prim.get("space") or "model",
                          "layout": prim.get("layout") or ""})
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
                      "space": prim.get("space") or "model",
                      "layout": prim.get("layout") or "",
                      "pts": [[round(x, 1), round(y, 1)] for x, y in pts],
                      "r": prim.get("r"), "name": prim.get("name"),
                      "closed": bool(prim.get("closed"))})
    counts = dict(plan["counts"])
    # One writer for the wall and opening counts: the records that are actually returned, once,
    # after every path has finished. They used to be written in three places - recognise, the
    # fallback above, and here - and they drifted apart: the same object said "no walls" in its
    # form and shipped five in its count. A number on a page that disagrees with the model under
    # it is worse than no number.
    counts["walls"] = len(walls)
    # A curved wall is a wall: 26-3 has 185 straight walls and one curved one, and a reader that
    # prints `walls: 185` alone says a wall is missing. Both numbers are on the page, named.
    counts["walls_including_curved"] = len(walls) + len(plan.get("curved_walls") or [])
    # An opening is inside the wall it is hosted on, or it is not - and both numbers are on the
    # page. A page that draws a wall solid through its own door says nothing about why.
    _wall_span = {wall["id"]: (wall.get("length") or 0.0) for wall in walls}
    _inside, _outside = [], []
    for opening in openings:
        host = opening.get("host")
        if host not in _wall_span or opening.get("station_mm") is None:
            continue
        station = opening["station_mm"]
        (_inside if -0.5 <= station <= _wall_span[host] + 0.5 else _outside).append(opening["id"])
    # Five places an opening can be, and their sum is every opening: inside the body of the wall
    # it is hosted on, beyond that body, on a facade (a curtain wall is not a wall body - no
    # thickness, no axis), on an id no wall carries, or on nothing at all. Each is named so the
    # page can say why 109 openings do not all draw as 109 holes.
    _facade = [opening["id"] for opening in openings
               if opening.get("host") in ("curtain_wall", "facade")
               or opening.get("host_type") in ("facade", "curtain_wall")]
    _facade_set = set(_facade)
    counts["openings_inside_wall_body"] = len([i for i in _inside if i not in _facade_set])
    counts["openings_station_beyond_body"] = len([i for i in _outside if i not in _facade_set])
    counts["openings_station_beyond_body_ids"] = [i for i in _outside if i not in _facade_set]
    counts["openings_hosted_on_facade"] = len(_facade)
    counts["openings_host_missing"] = len([opening["id"] for opening in openings
                                           if opening.get("host") and opening["id"] not in _facade_set
                                           and opening.get("host") not in _wall_span
                                           and opening.get("station_mm") is None])
    counts["openings_with_no_host"] = len([opening["id"] for opening in openings
                                           if not opening.get("host")])
    counts["openings"] = len(openings)
    counts["doors"] = sum(1 for o in openings if o["kind"] == "door")
    counts["windows"] = sum(1 for o in openings if o["kind"] == "window")
    counts["plates"] = len(plates)
    counts["facades"] = sum(1 for f in facades if f.get("form") == "curtain_wall")
    counts["facade_details"] = sum(1 for f in facades if f.get("form") == "facade_detail")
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
    # (The count of openings with no host at all is `openings_with_no_host`, set with the other
    # four places an opening can be. This one was a second name for the same number.)

    counts["walls_refused_from_the_fallback_band"] = 0
    # A model with hundreds of walls and not one opening, room or dimension is not a building:
    # it is a table, a grid, or a hatch turned into lines. R13 (a LibreDWG sample) read 603 walls
    # from 1,547 primitives and nothing else - the thickness band found a real range in the
    # table's evenly spaced slats and paired every two of them. A wrong wall is invisible; a
    # refused drawing is not.
    # Only a model that came from the second recogniser is refused on this rule: a drawing whose
    # walls the reader's own face pairs found may be a structural plan with no openings at all,
    # and refusing it would throw away a correct reading. The source is on the record.
    if ((counts.get("walls") or 0) > 50 and not counts.get("openings")
            and not counts.get("rooms_total")
            and plan.get("wall_form") == "fallback_two_faces"):
        counts["walls_before_refusal"] = counts["walls"]
        counts["walls"] = 0
        plan["recogniser_rejected"] = {
            "recogniser": "reader/plan.py",
            "source": "fallback",
            "walls": counts["walls_before_refusal"],
            "reason": "walls_without_a_single_opening",
            "detail": (f"{counts['walls_before_refusal']} walls, 0 openings and 0 rooms from "
                       f"{counts.get('prims_total')} primitives: a drawing of a building has "
                       f"openings or rooms; a table, a grid or a hatch has neither")}
        # The walls the fallback guessed at, kept as a number so the refusal says what it
        # refused rather than leaving a silent zero.
        _band_layers_refused = set((plan.get("counts") or {}).get("thickness_bands") or {})
        counts["walls_refused_from_the_fallback_band"] = sum(
            1 for wall in walls if wall.get("layer") not in _band_layers_refused)
        walls = []
        plates = []
        drawing.notes.append(
            f"{counts['walls_before_refusal']} walls were read and refused: no opening, room or "
            f"dimension anywhere in the file")

    # Where the walls came from, named: a layer that derived a thickness from its own faces, or
    # the conservative fixed band the reader falls back to. On 26-3, 16 walls come from the one
    # layer that derives a band and 171 from two that do not - so the fallback is load-bearing
    # for a real drawing, and a rule that refused it outright would leave 16 walls of 187.
    _band_layers = set((plan.get("counts") or {}).get("thickness_bands") or {})
    counts["walls_from_a_derived_band"] = sum(1 for wall in walls
                                              if wall.get("layer") in _band_layers)
    counts["walls_from_the_fallback_band"] = sum(1 for wall in walls
                                                 if wall.get("layer") not in _band_layers)
    counts["face_span_ignored_hatch_lines"] = _ignored_hatch_lines
    if not plan.get("walls") and not plan.get("recogniser_rejected"):
        # A zero is not an answer. "Nothing to build" over a drawing full of lines is the one
        # thing the reader is not allowed to say, and saying it with no reason beside it is how
        # three of Amr's own files came back clean and empty. The cause is named from what was
        # read: no linework at all, linework only on layers named for walls that pair into no
        # face, or every layer searched and no two faces found.
        _linework = sum(1 for prim in drawing.prims if prim.get("type") in ("line", "poly"))
        _segments = fallback.get("segments_read")
        _searched = fallback.get("layers_searched") or "not read"
        if not _linework:
            _code = "no_linework_in_the_file"
            _detail = (f"the file carries {len(drawing.prims)} primitives and not one line or "
                       f"polyline: there is nothing here to be a wall")
        elif _segments == 0:
            _code = "no_linework_on_a_wall_layer"
            _detail = (f"the file carries {_linework} lines and polylines and the fallback "
                       f"recogniser was given none of them: it searched {_searched}")
        else:
            _code = "no_two_faces_pair_into_a_wall"
            _detail = (f"the fallback recogniser was given {_segments} segments from {_searched} "
                       f"and paired none of them into a wall; {_linework} lines and polylines are "
                       f"in the file, so this is a drawing it could not pair, not an empty one")
        # A drawing that offers no band at all is a different fact from a drawing the recogniser
        # could not pair, and the two are told apart by measuring the bands rather than by
        # describing the attempt. On 12-.dwg: 2,275 axis-aligned segments over twenty layers give
        # 95,148 pairs 50 to 600 mm apart, and 22 of those are closed at both ends by a line that
        # crosses both faces. Ninety-five thousand candidates with twenty-two survivors is not a
        # rule - any rule that picked walls out of them would be inventing them - so the drawing
        # is refused by name, with the numbers that say why.
        if _segments:
            try:
                _bands = _band_evidence(drawing)
            except Exception as exc:  # noqa: BLE001 - a measurement that fails must not hide the zero
                _bands = {"error": f"{type(exc).__name__}: {exc}"}
            if (_bands.get("pairs_50_600_mm") is not None
                    and _bands.get("closed_at_both_ends") is not None
                    and _bands["closed_at_both_ends"] <= max(50, 0.01 * _bands["pairs_50_600_mm"])):
                _code = "walls_not_drawn_as_bands"
                _detail = (
                    f"the drawing does not draw walls as a band between two faces: "
                    f"{_bands['segments']} axis-aligned segments over every layer give "
                    f"{_bands['pairs_50_600_mm']} pairs 50 to 600 mm apart, and only "
                    f"{_bands['closed_at_both_ends']} of them are closed at both ends by a line "
                    f"crossing both faces. A rule that chose walls out of that many candidates "
                    f"would be inventing them")
                # The sheet's own words, when it has them: "vertical section" is the reason there
                # are no plan walls, and it is the file's statement rather than the reader's.
                _identity = (drawing.meta or {}).get("identity") or {}
                if _identity.get("shows"):
                    _title = _identity.get("sheet_title") or _identity.get("project") or ""
                    _detail += (f". The sheet's own title block says it is "
                                f"{', '.join(_identity['shows'])}"
                                + (f" ({_title})" if _title else "")
                                + ", so there are no plan walls in it to find")
            plan.setdefault("band_evidence", _bands)
        plan["walls_zero_reason"] = {"reason": _code, "detail": _detail,
                                     "recogniser": "programs/autodesk/tools/model.py",
                                     "segments_read": _segments, "layers_searched": _searched,
                                     **({"fallback_failed": fallback["failed"]}
                                        if fallback.get("failed") else {})}
        drawing.notes.append(f"0 walls: {_detail}")
    counts["walls_zero_reason"] = (plan.get("walls_zero_reason") or {}).get("reason")
    counts["layers_seen"] = sorted({prim.get("layer") for prim in drawing.prims
                                    if prim.get("layer")})


    heights = _heights(texts)
    _level_list, _level_report = _levels_from_the_drawing(drawing.prims, plan.get("storeys") or [])
    _level = _level_list[0] if _level_list else {"id": "L1", "source": "none"}
    _levels = {"list": _level_list, "report": _level_report, "id": _level["id"],
               "source": _level.get("source") or "none"}
    model = {
        "schema": SCHEMA,
        "units": "mm",
        "name": drawing.name,
        "path": str(drawing.path),
        "kind": verdict["kind"],
        "confidence": verdict["confidence"],
        "evidence": verdict["evidence"],
        "levels": _levels["list"],
        # The elevations the drawing itself states, and the storeys they add up to. The single
        # hard-coded level above is what a page can switch to; these are what the file says.
        "level_annotations": plan.get("level_annotations") or [],
        "storeys": plan.get("storeys") or [],
        "storeys_on_paper": plan.get("storeys_on_paper") or [],
        "walls": walls,
        # A body shorter than twice its own thickness is a pier, not a wall, and it leaves the
        # wall count. Leaving is not disappearing: the walls taken out are carried here by id and
        # geometry, because a body removed from a count without a name is the same defect as a
        # primitive that passes unread. The form's own sentence points at this field.
        "piers": piers,
        "plates": plates,
        # The envelope. A curtain wall is not a wall body: it is a stack of parallel lines -
        # glazing, mullion, steel, insulation, facing - and the reader pairs it into one surface
        # per stack. Kept apart from `walls` because it is not a wall, and carried with the
        # primitives it was measured from so the count can be checked against the file.
        "facades": facades,
        # Walls read as one line each, with no thickness in the drawing, and the form this
        # drawing's walls take: two faces, one axis, or none at all.
        "axis_walls": plan.get("axis_walls") or [],
        "wall_form": plan.get("wall_form"),
        "walls_zero_reason": plan.get("walls_zero_reason"),
        "wall_form_reason": plan.get("wall_form_reason"),
        "plot_scale": plan.get("plot_scale") or {"factor": 1.0},
        "openings": openings,
        # A door or window symbol outside any gap in a wall: a leaf, not an opening.
        "opening_leaves": [{"id": f"L{index:03d}", "kind": l.get("kind"),
                            "center": l.get("center"), "layer": l.get("layer"),
                            "width": l.get("width"), "prims": l.get("prims") or [],
                            # What the symbol stands in: a curtain wall has no body to be cut
                            # into, so a window in one is a symbol with a measured distance to
                            # the nearest facade line, not a window that vanished.
                            "host": l.get("host"), "host_distance_mm": l.get("host_distance_mm"),
                            "opening_index": l.get("opening_index"),
                            # The opening this leaf fills, by the id the opening carries.
                            "opening": (f"{'D' if plan['openings'][l['opening_index'] - 1]['kind'] == 'door' else 'O'}"
                                        f"{l['opening_index']:03d}" if l.get("opening_index") else None),
                            "host_layer": l.get("host_layer"),
                            "certainty": "observed"}
                           for index, l in enumerate(plan.get("opening_leaves") or [], start=1)],
        "legend_items": legend_items,
        "lines": lines,
        "texts": texts,
        "columns": columns,
        "stairs": stairs,
        "suspects": plan.get("suspects") or [],
        # Hatch fills are areas of concrete, not slabs: a slab is a body with a thickness, and
        # none of these states one. The name is what a reader trusts, so the record says what it
        # is and the thickness it has not got.
        "hatch_areas": [
            {**slab, "thickness_state": ("stated" if slab.get("thickness") else "thickness_unmeasured")}
            for slab in (plan.get("slabs") or [])
        ],
        # Every fill attached to the element it fills, and every fill that could not be, with
        # the sentence that says what each number counted.
        "hatch_fills": plan.get("hatch_fills") or {},
        "hatch_fills_note": plan.get("hatch_fills_note") or "",
        "curved_walls": _curved_walls_with_length(plan["curved_walls"]),
        # A room is not drawn as a room: it is closed out of the walls around it, so it is
        # derived, not observed, and it carries that word wherever it is used.
        # Heights written on the drawing: a level marker ("+18.00"), a clear height ("7 m clear"),
        # a stage ("stage 1.0 m high"). They are read as text, so they are reported as text with
        # the number taken out of them, and the number keeps the words it came from. A height
        # nobody wrote is not guessed: the model carries what the drawing says and nothing else.
        "heights": heights,
        # A level marker and a floor level are both called a level and they are not the same
        # number: 26-3 states 80 elevation marks over 7 values and declares one floor. The
        # marks are reported as they were read, the floor levels only from a layer that names
        # itself for floors, and the difference says which is which instead of printing 1.
        "elevations": _elevations(heights),
        "floor_levels": _floor_levels(heights),
        "origin_suspects": _origin_suspects(drawing.prims),
        "rooms": [dict(room, id=room.get("id") or f"R{index:03d}", certainty=room.get("certainty") or "derived")
                  for index, room in enumerate(plan["rooms"], start=1)],
        # One number for rooms and another for how each was arrived at: a shell reading `rooms`
        # alone saw 0 on a drawing with three spaces and asked where they went.
        "rooms_total": len(plan["rooms"]),
        "rooms_by_certainty": {
            "measured": sum(1 for room in plan["rooms"] if room.get("certainty") == "measured"),
            "derived": sum(1 for room in plan["rooms"] if room.get("certainty") != "measured")},
        "grid": plan["grid"],
        # A dimension states a number the drawing already carries; a chain is the line of them.
        "dimensions": plan.get("dimensions") or [],
        "dimension_chains": plan.get("dimension_chains") or [],
        # A grid with no names is a grid nobody can read: each bubble is tied to its line.
        "axis_labels": plan.get("axis_labels") or [],
        # The same elements in the platform's contract shape: one category from its list, the
        # wall's own footprint from its two faces, and the numbers under its names.
        "elements": _contract_elements({
            "walls": walls, "piers": piers, "openings": openings, "columns": columns,
            "stairs": stairs,
            "rooms": [dict(room, id=room.get("id") or f"R{index:03d}")
                      for index, room in enumerate(plan["rooms"], start=1)],
            "slabs": plan.get("slabs") or []},
            unit=("unit_unknown" if (drawing.meta.get("units_detail") or {}).get("unit_unknown") else "mm")),
        "units_detail": {"length": "mm",
                         # A source this map does not name is NOT a declaration. The default
                         # was "declared", so `unit_unknown` and `geometry_extents` both reached
                         # the page as "the file declared its unit" - the one reading a size on
                         # the screen must never get. Unnamed sources are unknown until named.
                         "source": {"file_header": "declared", "geometry": "derived",
                                    "geometry_extents": "derived",
                                    "inferred_from_the_file": "derived",
                                    "conflict": "unresolved", "geometry_vs_header": "conflict",
                                    "ambiguous": "unknown", "ambiguous_units": "unknown",
                                    "unit_unknown": "unknown"}.get(
                                        (plan.get("plot_scale") or {}).get("units_source"),
                                        "unknown"),
                         "basis": (plan.get("plot_scale") or {}).get("units_basis"),
                         "confidence": (plan.get("plot_scale") or {}).get("units_confidence"),
                         # A unit read off the walls is an inference from the walls, not a
                         # measurement of the drawing: every length here leans on it, and the
                         # frame says so rather than presenting the numbers as measured.
                         "derived_from_walls": bool((plan.get("plot_scale") or {}).get(
                             "units_derived_from_walls")),
                         "unresolved": bool((plan.get("plot_scale") or {}).get("units_unresolved")),
                         "declared_mm": (plan.get("plot_scale") or {}).get("units_declared_mm"),
                         "applied_mm": (plan.get("plot_scale") or {}).get("units_applied_mm"),
                         "evidence": (drawing.meta.get("units_detail") or {}).get("evidence"),
                         # A count is a count in any unit; a length is not. When the unit is
                         # unknown the numbers a person reads must not carry a unit nobody
                         # chose - 12-.dwg read at 1 mm per unit is 0.19 m across and 193 m
                         # across, and only one of those can be written down, so neither is.
                         "unit_unknown": bool((drawing.meta.get("units_detail") or {}).get("unit_unknown")),
                         "geometry_candidates": (drawing.meta.get("units_detail") or {}).get("geometry_candidates"),
                         "choice_reason": (drawing.meta.get("units_detail") or {}).get("choice_reason")},
        # The file's own names for the primitives of every element, so a wall in the model can be
        # pointed at the line in the drawing: the DXF handle (group code 5), not the reader's own
        # `prims` sequence. A quantity schedule is only auditable when a number can be traced back
        # to a line, and `prims` ("P04838") is the reader's name for a primitive, not the file's.
        "handles": _element_handles(drawing, walls, openings, columns, plates,
                                    plan.get("beams") or [], plan.get("curved_walls") or [], stairs),
        "counts": counts,
        # Wall length, said twice, because the two numbers answer different questions and one
        # name for both is how 256,720 and 344,400 came to look like a disagreement: the solid
        # length is what is drawn, and the length through openings is the wall the openings sit
        # in. The facade is not a wall: its own four keys, with the corner zone named, because
        # 27,760 mm of envelope with nothing drawn on it is not facade length.
        "wall_lengths": _wall_lengths(walls, openings, plan.get("curved_walls") or []),
        "ledger": plan["ledger"],
        "layers": {name: {"role": state.get("role"), "off": state.get("off", False),
                          "frozen": state.get("frozen", False)}
                   for name, state in drawing.layers.items()},
        "notes": list(drawing.notes),
        "meta": _meta_with_wall_form(drawing.meta, plan),
        # What kind of drawing this is, decided from the file and said with its evidence. A raft
        # read as a storey plan asks every body for a height the drawing never carried.
        # Every element against the range its type has to sit inside. A number outside the range
        # is marked where it is written, not quietly printed as the type it was called.
        "ranges": _range_check(openings, walls, columns, (plan.get("beams") or [])),
        "drawing_kind": _drawing_kind(drawing, plan, walls, openings, plates,
                                       (plan.get("hatch_fills") or {}),
                                       (plan.get("foundations") or [])),
        # The spread inside each type, because a range check says whether a number is possible,
        # not what the building is: 99 columns inside their range says nothing about their
        # sections, and a wall thickness histogram is the first thing an engineer reads.
        "distributions": _distributions(walls, columns, openings),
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
        # Whether the bodies the page draws are the whole drawing or a part of it. A plan whose
        # walls are read and whose furniture, casework, floor and fill are not is not a complete
        # reading, and it says so by name instead of presenting eleven bodies as the building.
        "coverage_verdict": _coverage_verdict(drawing, walls, openings, columns, stairs,
                                              plan["rooms"], plan.get("slabs") or []),
        "reader": _reader_identity(),
        # Which layers the walls were read from, and whether the names or the geometry found
        # them: a layer named for walls that carries none is a fact the sheet has to show.
        "walls_by_geometry": plan.get("walls_by_geometry") or {},
        # Which rule found each of those layers: a capped face pair, or faces that run together
        # without caps. A layer read by the second rule is a weaker reading and says so.
        "walls_by_geometry_rule": plan.get("walls_by_geometry_rule") or {},
        # An empty rule map here was read as "the geometry found no wall". It is not that: the
        # rule only looks at layers the names did not claim, so a drawing whose walls sit on a
        # layer called A-WALL reads its walls by face pairing and leaves this map empty. The scope
        # travels with the field, because the number was read as evidence it is not.
        "walls_by_geometry_scope": (
            "layers the names did not claim: a layer named for walls is read by the face-pair "
            "rule, so an empty map here means no unnamed layer carried walls, not that no wall "
            "was found"),
        "wall_layer_warnings": plan.get("wall_layer_warnings") or [],
        # Every wall layer with its wall count and the number of distinct (length, thickness)
        # pairs in it, and whether that layer is one symbol drawn again. Described, not judged:
        # a layer with n >= 3 walls all of one size is flagged, and the two numbers that make
        # the flag are printed next to it so a reader can check the flag instead of trusting it.
        "layer_wall_shapes": _layer_wall_shapes(plan),
        # The wall layers the plan left out on purpose, with how many walls each holds: an
        # exclusion that is not counted is a disappearance, and 168 walls went that way on 26-3.
        "excluded_wall_layers": plan.get("excluded_wall_layers") or [],
        # A fallback that was refused is a fact about the read, not an internal detail: the
        # page said "no walls" over a file another recogniser called five walls, and the
        # reason belongs where a person can read it.
        "recogniser_rejected": plan.get("recogniser_rejected"),
        # A wall outside the drawing's own stated extent, counted and named, or null with the
        # reason when the file states no extent. Carried into the model here because the model is
        # assembled from named keys, not from the plan dict: written into the plan alone it was
        # never in the answer at all.
        "walls_outside_header_extent": plan.get("walls_outside_header_extent"),
        # What the bands measured, when there were no walls to show: the numbers behind the
        # refusal, so a reader can check the count instead of trusting the sentence.
        "band_evidence": plan.get("band_evidence"),
        "layers_used": plan.get("layers_used") or {},
        # A zero is not an answer. Each one carries the line that says what was looked at.
        "zero_notes": _zero_notes(drawing, plan, counts, heights),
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
    # ---- the level of every element, from the drawing and not from a constant -----------
    # The six places that wrote "level": "L1" by hand are gone: an element's level is set
    # here, once, from the storeys the drawing names, and the source travels with it so a
    # level that came from nothing can be seen rather than trusted.
    _by_level: dict[str, int] = {}
    _unknown = 0
    for _group in ("walls", "openings", "piers", "columns", "facades", "plates", "stairs"):
        for _element in model.get(_group) or []:
            if not isinstance(_element, dict):
                continue
            _element["level"] = _levels["id"]
            _element["level_source"] = _levels["source"]
            _by_level[_levels["id"]] = _by_level.get(_levels["id"], 0) + 1
    if _levels["source"] == "none":
        _unknown = sum(len(model.get(g) or []) for g in ("walls", "openings", "piers", "columns"))
    counts["walls_by_level"] = {w.get("level"): 0 for w in (model.get("walls") or [])}
    for _wall in model.get("walls") or []:
        counts["walls_by_level"][_wall.get("level")] = counts["walls_by_level"].get(_wall.get("level"), 0) + 1
    counts["level_unknown"] = _unknown
    counts["level_sources"] = _levels["report"]
    # The plan handed back beside the model carries the same numbers as the model. It used to
    # keep the ones recognise wrote before the fallback ran - a zero beside a model holding six
    # walls - and anyone who checked the object instead of the page would read the zero.
    plan["counts"] = counts
    # `keep` hands back the drawing and the recognition that produced the numbers, so a caller
    # that also wants the plan does not read and recognise the file a second time.
    return (model, drawing, plan) if keep else model
