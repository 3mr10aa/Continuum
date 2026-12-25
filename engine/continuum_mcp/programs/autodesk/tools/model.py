"""Canonical building model (the contract between all agents/products) +
recognition from raw CAD geometry + deterministic verification + quantities.

Units: millimetres. Coordinates: 2D plan (x, y); elevations in level.elevation.
Schema:
{
  "schema": "canonical-bim/1",
  "units": "mm",
  "levels":  [{"id","name","elevation"}],
  "walls":   [{"id","level","start":[x,y],"end":[x,y],"thickness","height","source"}],
  "openings":[{"id","kind":"door|window","host","offset","width","height","sill","source"}],
  "columns": [{"id","level","center":[x,y],"width","depth","height","source"}]
}
"""
from __future__ import annotations

import math
import re

SCHEMA = "canonical-bim/1"
# The rules are not English and Arabic only: a drawing names its layers in the language of
# whoever drew it. A Spanish museum plan - Paredes, PUERTAS, VENTANARIOS, ejes - came back as
# fifty-two thousand unknown elements and not one wall, which reads as "this file is broken"
# when the file is fine and the dictionary was short.
WALL_LAYER = re.compile(r"wall|جدار|حائط|حوائط|A-WALL|مباني|pared|muro|mur\b|wand|trennwand|duvar|duvara", re.I)
COL_LAYER = re.compile(r"col|عمود|أعمدة|اعمدة|S-COLS|pilar|st[üu]tze|s[äa]ule|kolon", re.I)
DOOR_BLK = re.compile(r"door|باب|\bDR\b|puerta|t[üu]r\b|porte|kapi|kap[ıi]", re.I)
WIN_BLK = re.compile(r"win|شباك|نافذة|WD|ventana|glaz|glass|fenster|pencere", re.I)
#: The longest side a stair own box can have. A flight that needs more than eight
#: metres of run is a section line crossing the drawing, not a stair.
MAX_FLIGHT = 8000.0
STAIR_LAYER = re.compile(r"stair|سلم|سلالم|درج|escalera|treppe|escada|merdiven", re.I)


# ------------------------------------------------------------- geometry utils
def _sub(a, b): return (a[0] - b[0], a[1] - b[1])
def _dot(a, b): return a[0] * b[0] + a[1] * b[1]
def _len(v): return math.hypot(v[0], v[1])


def _segments(entities, layer_re, use_all=None):
    """The linework a wall can be made of, each segment carrying the layer it came from.

    The layer travels with the segment because the drawing's own layer names are the only
    evidence of where a wall came from: when nothing on the file matches WALL_LAYER this
    function uses every layer, so a wall traced out of a centre line would otherwise look
    exactly like one traced out of layer 1.
    """
    segs = []
    if use_all is None:
        use_all = not any(layer_re.search(e.get("layer", "")) for e in entities)
    for e in entities:
        if e["type"] not in ("LINE", "LWPOLYLINE", "POLYLINE"):
            continue
        layer = str(e.get("layer") or "")
        if not use_all and not layer_re.search(layer):
            continue
        # One field name on the whole surface: `dwg.inspect` answers with `points`, and a
        # builder that only knew `pts` meant every caller had to rename it by hand.
        pts = e.get("points") or e.get("pts") or []
        pairs = list(zip(pts, pts[1:]))
        if e.get("closed") and len(pts) > 2:
            pairs.append((pts[-1], pts[0]))
        segs += [(tuple(a), tuple(b), layer) for a, b in pairs if _len(_sub(b, a)) > 1]
    return segs


def model_from_path(path, height=3000.0) -> dict:
    """A drawing file -> the model, read by the same reader the Core page reads it with.

    There is one reader. A tool that built its own model from the same file would report a
    different wall count for the same drawing - two answers to one question - and the person
    looking at the page and the person calling the tool would each be sure the other was
    wrong. The Autodesk tools take the reader's answer here, not a second opinion.

    A raw entity list with no file behind it (a live AutoCAD session, a value handed in by
    hand) has no path to read, and only that case still goes through `recognize`.
    """
    from ....core_geometry import read_drawing

    model = read_drawing(str(path), wall_height=height)["model"]
    # The reader calls an opening's station `station_mm`; this module's schema calls it `offset`,
    # and every consumer in this file and in dxf.py reads `offset`. The translation happens once,
    # here, at the boundary - three consumers reading two names each was three chances to read
    # the wrong one, and `write_dxf` raised KeyError 'offset' on every drawing the reader read.
    for opening in model.get("openings") or []:
        if opening.get("offset") is None and opening.get("station_mm") is not None:
            opening["offset"] = opening["station_mm"]
    return model


def recognize(entities: list[dict], height=3000.0, t_min=50.0, t_max=600.0,
              level_name="Level 1", blocks: dict | None = None) -> dict:
    """Raw CAD entities -> canonical model. Walls from parallel line pairs."""
    lvl = {"id": "L1", "name": level_name, "elevation": 0.0}
    named_for_walls = any(WALL_LAYER.search(str(e.get("layer") or "")) for e in entities)
    # Two passes, in order: the layers named for walls, then every layer. A drawing can name one
    # layer "WALL" and put five text records on it while 38,148 lines sit on layers 1, 2 and 3 -
    # which is how two of Amr's own plans read as zero walls. The first pass is the one that
    # keeps a wall off a dimension line; the second is only asked when the first paired nothing,
    # so a drawing that already answers is read exactly as it was before.
    # One pass, over the layers named for walls when the file names any. A second pass over
    # every layer was built and measured on 24 December: it turned two of Amr's plans from 0
    # walls into 413 and 439 - with a median thickness of 53 and 55 mm, sitting on the 50 mm
    # floor, and 17 and 23 of them read off the BORDER layer of the sheet. A rule that pairs any
    # two parallel lines 50-600 mm apart cannot tell a wall from a table edge, so the second
    # pass produced pairs, not walls. It was reverted rather than shipped as a fix, and the two
    # drawings keep their zero with its reason.
    use_all = not named_for_walls
    segs = _segments(entities, WALL_LAYER, use_all=use_all)
    walls = _paired_walls(segs, height=height, t_min=t_min, t_max=t_max)
    # Which layers the walls actually came from. Not a decision - the fallback to every layer
    # stays - but without it a wall traced from a centre line is indistinguishable from one
    # traced from the wall layer, and the drawing cannot be judged.
    wall_layers = {}
    for w in walls:
        wall_layers[w["layer"]] = wall_layers.get(w["layer"], 0) + 1
    model = {"schema": SCHEMA, "units": "mm", "levels": [lvl], "walls": walls,
             "openings": [], "columns": [], "stairs": [], "wall_layers": wall_layers,
             # How much linework this reader was given, and whether it looked at every layer or
             # only the ones named for walls. A zero with no number beside it cannot say whether
             # the drawing has no wall in it or this reader was never shown one.
             "segments_read": len(segs),
             "layers_searched": ("every layer" if use_all else
                                 "the layers named for walls only")}
    _recognize_openings(entities, model)
    _recognize_stairs(entities, model)
    _recognize_columns(entities, model, height, blocks)
    return model


def _pair_candidates(segs, t_max, t_min=50.0):
    """For each segment, the segments that could possibly pair with it - and nothing else.

    A wall's two faces lie on the same line: parallel, and one thickness apart. So the search is
    grouped by direction first. Every segment is given the angle of its own line, the segments are
    sorted by that angle, and a segment only looks at the ones whose angle is within the tolerance
    the pair test itself allows (|cos| within 1e-3 of 1, which is 2.56 degrees).

    Within that window the filter is the distance between the two bounding boxes: a partner one
    thickness away cannot have a box farther than one thickness away, so the test is exact, and
    the exact predicates still run on every candidate afterwards. An earlier version also bucketed
    by the line's offset from the origin; that was wrong for a drawing whose lines sit far from
    the origin - two lines 2.5 degrees apart and 40 m out differ by 1.7 m in that measure - and it
    silently dropped 18 of 379 walls on 26-3. Measured, not guessed.

    The candidate list comes back in ascending index order, which is the order the original loop
    visited them in, so the same partner wins a tie.
    """
    import bisect

    n = len(segs)
    angles = [0.0] * n
    boxes = [None] * n
    for i, (a, b, _layer) in enumerate(segs):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        angles[i] = math.atan2(dy, dx) % math.pi
        boxes[i] = (min(a[0], b[0]) - t_max, min(a[1], b[1]) - t_max,
                    max(a[0], b[0]) + t_max, max(a[1], b[1]) + t_max)
    order = sorted(range(n), key=angles.__getitem__)
    # A line's angle is taken modulo pi, so two parallel lines can sit at either end of the range
    # (0.001 and 3.1406 rad are 0.002 rad apart and 180 degrees apart on the circle). The list is
    # therefore doubled, shifted by pi, and both windows are searched - otherwise a wall lying
    # almost along the x axis loses its partner to the wrap, which cost 18 of 26-3's 379 walls.
    sorted_angles = [angles[i] for i in order]
    ext_angles = sorted_angles + [value + math.pi for value in sorted_angles]
    ext_order = order + order
    # 0.045 rad is 2.56 degrees: the widest angle the pair test still calls parallel.
    tol = 0.045
    for i in range(n):
        angle = angles[i]
        spans = []
        for base in (angle, angle + math.pi):
            spans.append((bisect.bisect_left(ext_angles, base - tol),
                          bisect.bisect_right(ext_angles, base + tol)))
        candidates = set()
        for lo, hi in spans:
            candidates.update(ext_order[lo:hi])
        bx0, by0, bx1, by1 = boxes[i]
        found = []
        for j in sorted(candidates):
            if j == i:
                continue
            x0, y0, x1, y1 = boxes[j]
            # boxes already carry the t_max margin, so touching means within one thickness
            if x1 < bx0 - t_max or x0 > bx1 + t_max or y1 < by0 - t_max or y0 > by1 + t_max:
                continue
            found.append(j)
        found.sort()
        yield i, found


def _paired_walls(segs, height=3000.0, t_min=50.0, t_max=600.0):
    """The walls the parallel-pair rule finds in `segs` - one segment paired with its nearest
    parallel partner that overlaps it. Split out so the two passes over the layers share it.

    The rule is unchanged; which pairs are tested is now chosen by a grid instead of by trying
    every pair. 15-1 of Amr's drawings has 15,126 segments, and every pair is 228,795,876 tests
    in Python: the file never came back. The grid gives the same answer, pair for pair.
    """
    used, walls = set(), []
    # The candidate lists are produced one segment at a time: holding every segment's list at
    # once is what turned 15-1 into an out-of-memory kill instead of a slow answer.
    for i, candidate_ids in _pair_candidates(segs, t_max, t_min):
        a1, b1, layer1 = segs[i]
        if i in used:
            continue
        d1 = _sub(b1, a1); L1 = _len(d1); u = (d1[0] / L1, d1[1] / L1)
        n = (-u[1], u[0])
        best = None
        for j in candidate_ids:
            if j <= i or j in used:
                continue
            a2, b2, _layer2 = segs[j]
            d2 = _sub(b2, a2)
            if abs(abs(_dot(u, d2) / _len(d2)) - 1) > 1e-3:
                continue
            dist = abs(_dot(_sub(a2, a1), n))
            if not (t_min <= dist <= t_max):
                continue
            s = sorted([_dot(_sub(a2, a1), u), _dot(_sub(b2, a1), u)])
            lo, hi = max(0.0, s[0]), min(L1, s[1])
            if hi - lo < 0.5 * min(L1, s[1] - s[0]):
                continue
            if best is None or dist < best[1]:
                best = (j, dist, lo, hi, _dot(_sub(a2, a1), n))
        if best:
            j, t, lo, hi, side = best
            used |= {i, j}
            off = side / 2
            p = lambda s: [round(a1[0] + u[0] * s + n[0] * off, 3), round(a1[1] + u[1] * s + n[1] * off, 3)]
            walls.append({"id": f"W{len(walls)+1}", "level": "L1", "start": p(lo), "end": p(hi),
                          "thickness": round(t, 3), "height": height,
                          "layer": layer1, "source": {"segments": [i, j]}})
    return walls


LINEWORK = ("LINE", "LWPOLYLINE", "POLYLINE", "line", "poly")


def _longest_edge(pts):
    """The longest straight edge of a piece of linework: a door's leaf, a window's pane."""
    best, longest = None, 0.0
    ring = list(pts) + [pts[0]]
    for a, b in zip(ring, ring[1:]):
        d = _len(_sub(b, a))
        if d > longest:
            best, longest = (a, b), d
    return best, longest


def _recognize_openings(entities, model):
    # A drawing that carries door blocks is read from its blocks; the linework on the same
    # layer is the block's own geometry exploded, and reading both would cut the same door
    # twice. The linework is the fallback for drawings whose families were exploded.
    _has_insert = set()
    for e in entities:
        if e["type"] != "INSERT":
            continue
        n = e.get("name", "")
        if DOOR_BLK.search(n):
            _has_insert.add("door")
        elif WIN_BLK.search(n):
            _has_insert.add("window")
    for e in entities:
        # A door is a hole in a wall whether it arrived as a block or as the linework the
        # block explodes into. Requiring INSERT meant a drawing whose doors are drawn (81
        # door polylines in one of Amr's, 64 windows) came back with no openings at all, so
        # no wall was ever cut and the model said the building had no doors.
        name = e.get("name", "")
        layer = str(e.get("layer") or "")
        if e["type"] == "INSERT":
            kind = "door" if DOOR_BLK.search(name) else "window" if WIN_BLK.search(name) else None
        elif e["type"] in LINEWORK:
            kind = "door" if DOOR_BLK.search(layer) else "window" if WIN_BLK.search(layer) else None
            if kind in _has_insert:
                continue
        else:
            continue
        if not kind:
            continue
        _p = e.get("points") or e.get("pts") or []
        if not _p:
            continue
        if e["type"] in LINEWORK:
            edge, width = _longest_edge(_p)
            if edge is None or width <= 0:
                continue
            xs = [p[0] for p in _p]
            ys = [p[1] for p in _p]
            pt = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
            e = dict(e)
            e["width"] = width
            name = f"{layer} linework"
            # One door is drawn as several pieces: the leaf, its swing arc, the frame. They
            # sit on top of each other, so pieces within a door's width of one another are
            # one opening - the widest of them is the leaf, and that is the width that counts.
            _seen = model.setdefault("_open_linework", [])
            _dup = None
            for _k, _c in _seen:
                if _k == kind and _len(_sub(_c, pt)) <= max(300.0, width):
                    _dup = (_k, _c)
                    break
            if _dup is not None:
                continue
            _seen.append((kind, pt))
        else:
            pt = _p[0]
        host, off, dmin = None, 0.0, float("inf")
        for w in model["walls"]:
            d = _sub(w["end"], w["start"]); L = _len(d); u = (d[0] / L, d[1] / L)
            s = _dot(_sub(pt, w["start"]), u)
            perp = abs(_dot(_sub(pt, w["start"]), (-u[1], u[0])))
            if -1 <= s <= L + 1 and perp <= w["thickness"] and perp < dmin:
                host, off, dmin = w["id"], s, perp
        if e.get("width"):
            width = float(e["width"])
        elif name.upper() in ("DOOR", "WINDOW") and e.get("scale"):  # blocks written by dxf.write_dxf
            width = round(900.0 * float(e["scale"]), 3)
        else:
            width = 900.0 if kind == "door" else 1200.0
        # The opening carries the layer it came from. Without it every opening arrived with an
        # empty layer - all 292 of 26-3 did - so nothing on the page could say what a hole in a
        # wall was drawn on: a glass panel, a window family and a door family were one anonymous
        # list, and no rule about a layer could ever name them.
        model["openings"].append({"id": f"O{len(model['openings'])+1}", "kind": kind, "layer": layer,
                                  "host": host,
                                  "offset": round(off, 3), "width": width,
                                  "height": 2100.0 if kind == "door" else 1200.0,
                                  "sill": 0.0 if kind == "door" else 900.0,
                                  "source": {"block": name, "insert": pt}})


def _recognize_stairs(entities, model):
    """A stair is a flight drawn as treads: a run of parallel lines inside one box.

    There was no stair category at all, so a drawing's stairs went to `unrecognized` and the
    page said the building had none. The box is the flight's own extent; the treads are the
    lines in it, which is the number of steps it was drawn with.
    """
    boxes = []
    for e in entities:
        layer = str(e.get("layer") or "")
        if not STAIR_LAYER.search(layer):
            continue
        pts = e.get("points") or e.get("pts") or []
        if not pts:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        boxes.append([min(xs), min(ys), max(xs), max(ys), layer])
    # Two treads of one flight overlap; two flights do not. The first rule let a box join a
    # cluster when it was within 300 mm of it, and a tolerance chains: on 26-3's four stair
    # cores it walked from one core to the next through the long section lines that cross the
    # whole building, and the page said the drawing had five stairs, one of them 23.5 m wide.
    # A flight is a box its treads share, so a box joins a cluster only when it overlaps it.
    clusters = []
    for b in boxes:
        for c in clusters:
            if not (b[2] < c[0] or b[0] > c[2] or b[3] < c[1] or b[1] > c[3]):
                c[0] = min(c[0], b[0]); c[1] = min(c[1], b[1])
                c[2] = max(c[2], b[2]); c[3] = max(c[3], b[3])
                c[4].append(b[4]); c[5] += 1
                break
        else:
            clusters.append([b[0], b[1], b[2], b[3], [b[4]], 1])
    for c in clusters:
        w = c[2] - c[0]
        h = c[3] - c[1]
        # A flight is a box with two sides, and no flight is longer than a stair well: a 25 m
        # "stair" is the section line that crosses the drawing, not a place anyone climbs.
        if w < 300 or h < 300 or w > MAX_FLIGHT or h > MAX_FLIGHT:
            continue
        # A stair is climbed: a box with two treads in it is the landing's arrow or the break
        # line, not a flight. Measured on 26-3, the four real cores hold 28 lines each (14
        # treads, 228.6 mm going, 214.3 mm riser over a 3 m storey) and the four fragments
        # inside them hold 5 (2 treads, 822 mm going, a 1.5 m riser that no one climbs).
        steps = max(2, min(c[5] // 2, 40))
        if steps < 3 or w < 900 or h < 900:
            continue
        model["stairs"].append({
            "id": f"S{len(model['stairs'])+1}", "level": "L1", "to_level": "L1",
            "boundary": [round(c[0], 3), round(c[1], 3), round(c[2], 3), round(c[3], 3)],
            "kind": "straight", "width": round(min(w, h), 3),
            "riser": round(3000.0 / steps, 1), "tread": round(max(w, h) / steps, 1),
            "steps": steps, "rise": 3000.0, "direction": "up",
            "layer": c[4][0], "source": {"elements": c[5]},
        })


def _block_size(blocks: dict | None, name: str) -> tuple[float, float] | None:
    """A block's own footprint, measured from the geometry it holds.

    The number in a block's name is a label its author wrote; the size is what the block
    draws. `pb-bt-column_hanging_25` measures 250 mm, and the reader takes the measurement,
    not the name - a block called `..._25` that draws a 300 mm column is a 300 mm column.
    """
    block = (blocks or {}).get(name)
    if not block:
        return None
    pts = [p for e in (block.get("entities") or []) for p in (e.get("pts") or [])]
    if not pts:
        return None
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
    return (max(xs) - min(xs), max(ys) - min(ys))


def _recognize_columns(entities, model, height, blocks: dict | None = None):
    for e in entities:
        # A column arrives two ways: a closed polyline on a column layer, or a block placed
        # with an INSERT whose block name says what it is. 26-3's 99 columns are all the
        # second kind - `pb-bt-column_hanging_25/29/33` on generic insert layers - and the
        # page showed them as dots while the header counted none of them.
        if e["type"] == "INSERT":
            name = str(e.get("name") or "")
            if not COL_LAYER.search(name):
                continue
            _p = e.get("pts") or []
            if not _p:
                continue
            size = _block_size(blocks, name)
            if size is None:
                continue
            w, d = size
            if not (150 <= w <= 2000 and 150 <= d <= 2000):
                continue
            cx, cy = _p[0][0], _p[0][1]
            model["columns"].append({"id": f"C{len(model['columns']) + 1}", "level": "L1",
                                     "center": [round(cx, 3), round(cy, 3)],
                                     "width": round(w, 3), "depth": round(d, 3), "height": height,
                                     "source": {"layer": e.get("layer"), "block": name}})
            continue
        if e["type"] not in ("LWPOLYLINE", "POLYLINE") or not e.get("closed"):
            continue
        if not COL_LAYER.search(e.get("layer", "")):
            continue
        _p = e.get("points") or e.get("pts") or []
        if not _p:
            continue
        xs = [p[0] for p in _p]; ys = [p[1] for p in _p]
        w, d = max(xs) - min(xs), max(ys) - min(ys)
        if 150 <= w <= 2000 and 150 <= d <= 2000:
            model["columns"].append({"id": f"C{len(model['columns'])+1}", "level": "L1",
                                     "center": [round((max(xs) + min(xs)) / 2, 3), round((max(ys) + min(ys)) / 2, 3)],
                                     "width": round(w, 3), "depth": round(d, 3), "height": height,
                                     "source": {"layer": e.get("layer")}})


# ------------------------------------------------------------- verification
DEFAULT_RULES = {"wall_min_length": 300, "wall_t_min": 75, "wall_t_max": 600,
                 "door_min_width": 700, "window_min_width": 400, "opening_edge_clearance": 50,
                 "column_min_size": 200}


def verify(model: dict, rules: dict | None = None) -> dict:
    """Deterministic checks. Returns {ok, errors, warnings, issues:[...]}. Each issue has
    a fix hint so an agent can self-correct before anything reaches the engineer.
    NOTE: geometric/code-sanity checks only — not a structural design check."""
    r = {**DEFAULT_RULES, **(rules or {})}
    issues = []

    def add(sev, code, ids, msg, fix):
        issues.append({"severity": sev, "code": code, "elements": ids, "message": msg, "fix": fix})

    if model.get("schema") != SCHEMA:
        add("error", "SCHEMA", [], f"schema must be {SCHEMA}", "regenerate with geometry_to_model")
    level_ids = {l["id"] for l in model.get("levels", [])}
    if not level_ids:
        add("error", "NO_LEVEL", [], "no levels", "add a level")
    walls = {w["id"]: w for w in model.get("walls", [])}
    ids = [x["id"] for k in ("walls", "openings", "columns") for x in model.get(k, [])]
    for d in {i for i in ids if ids.count(i) > 1}:
        add("error", "DUP_ID", [d], "duplicate id", "renumber")

    for w in walls.values():
        L = _len(_sub(w["end"], w["start"]))
        if w.get("level") not in level_ids:
            add("error", "WALL_LEVEL", [w["id"]], "wall on unknown level", "assign existing level")
        if L < r["wall_min_length"]:
            add("warning", "WALL_SHORT", [w["id"]], f"length {L:.0f} < {r['wall_min_length']}", "merge or delete")
        if not (r["wall_t_min"] <= w["thickness"] <= r["wall_t_max"]):
            add("error", "WALL_THICKNESS", [w["id"]], f"thickness {w['thickness']}", "check pairing tolerance")
        # A height nobody read is not a defect in the wall and not a number to invent: it is a
        # question for the drawing, and it is named as one so a caller can answer it.
        if w.get("height") is None:
            add("warning", "WALL_WITHOUT_A_HEIGHT", [w["id"]],
                "no height is read from the drawing", "declare a wall_height to build a body")
        elif w.get("height") <= 0:
            add("error", "WALL_HEIGHT", [w["id"]], "non-positive height", "set height")

    wl = list(walls.values())
    for i in range(len(wl)):
        for j in range(i + 1, len(wl)):
            ov = _collinear_overlap(wl[i], wl[j])
            if ov > 10:
                add("error", "WALL_OVERLAP", [wl[i]["id"], wl[j]["id"]], f"overlap {ov:.0f} mm", "merge walls")

    by_host: dict[str, list] = {}
    for o in model.get("openings", []):
        w = walls.get(o.get("host"))
        if not w:
            add("error", "OPENING_NO_HOST", [o["id"]], "opening not on any wall", "move onto wall or delete")
            continue
        L = _len(_sub(w["end"], w["start"]))
        # The station of an opening has two names on this surface: `offset` in this module's own
        # model, and `station_mm` in the reader's, and a DXF is read by the reader now. Reading
        # only `offset` raised KeyError on every opening of a drawing the reader had read, which
        # the tool reported as an exception rather than as anything about the drawing.
        station = o.get("offset", o.get("station_mm"))
        if station is None:
            add("error", "OPENING_WITHOUT_A_STATION", [o["id"]],
                "opening carries neither an offset nor a station", "place it on a wall")
            continue
        lo, hi = station - o["width"] / 2, station + o["width"] / 2
        c = r["opening_edge_clearance"]
        if lo < c or hi > L - c:
            add("error", "OPENING_OUTSIDE", [o["id"], w["id"]], "opening exceeds wall extents", "shift offset")
        if w.get("height") is not None and (o.get("sill") or 0) + (o.get("height") or 0) > w["height"]:
            add("error", "OPENING_TOO_TALL", [o["id"]], "opening top above wall", "reduce height/sill")
        mn = r["door_min_width"] if o["kind"] == "door" else r["window_min_width"]
        if o["width"] < mn:
            add("warning", "OPENING_NARROW", [o["id"]], f"width {o['width']} < {mn}", "verify against local code")
        by_host.setdefault(w["id"], []).append((lo, hi, o["id"]))
    for host, spans in by_host.items():
        spans.sort()
        for a, b in zip(spans, spans[1:]):
            if b[0] < a[1]:
                add("error", "OPENING_CLASH", [a[2], b[2]], f"openings overlap on {host}", "space them apart")

    cols = model.get("columns", [])
    for c in cols:
        if min(c["width"], c["depth"]) < r["column_min_size"]:
            add("warning", "COLUMN_SMALL", [c["id"]], "column below minimum size", "engineer to confirm")
    for i in range(len(cols)):
        for j in range(i + 1, len(cols)):
            a, b = cols[i], cols[j]
            if (abs(a["center"][0] - b["center"][0]) < (a["width"] + b["width"]) / 2 and
                    abs(a["center"][1] - b["center"][1]) < (a["depth"] + b["depth"]) / 2):
                add("error", "COLUMN_CLASH", [a["id"], b["id"]], "columns overlap", "remove duplicate")

    errs = sum(i["severity"] == "error" for i in issues)
    return {"ok": errs == 0, "errors": errs, "warnings": len(issues) - errs, "issues": issues,
            "disclaimer": "Draft geometry checks only. Structural adequacy and code compliance "
                          "require review and approval by the licensed engineer."}


def _collinear_overlap(w1, w2) -> float:
    d = _sub(w1["end"], w1["start"]); L = _len(d)
    if L == 0:
        return 0
    u = (d[0] / L, d[1] / L); n = (-u[1], u[0])
    for p in (w2["start"], w2["end"]):
        if abs(_dot(_sub(p, w1["start"]), n)) > (w1["thickness"] + w2["thickness"]) / 2:
            return 0
    s = sorted([_dot(_sub(w2["start"], w1["start"]), u), _dot(_sub(w2["end"], w1["start"]), u)])
    return max(0.0, min(L, s[1]) - max(0.0, s[0]))


def quantities(model: dict) -> dict:
    walls = model.get("walls", [])
    ops = model.get("openings", [])
    length = sum(_len(_sub(w["end"], w["start"])) for w in walls)
    gross = sum(_len(_sub(w["end"], w["start"])) * w["height"] for w in walls)
    op_area = sum(o["width"] * o["height"] for o in ops)
    vol = sum(_len(_sub(w["end"], w["start"])) * w["height"] * w["thickness"] for w in walls)
    op_vol = sum(o["width"] * o["height"] * next((w["thickness"] for w in walls if w["id"] == o.get("host")), 0)
                 for o in ops)
    cols = model.get("columns", [])
    return {"walls": {"count": len(walls), "length_m": round(length / 1e3, 3),
                      "net_area_m2": round((gross - op_area) / 1e6, 3),
                      "net_volume_m3": round((vol - op_vol) / 1e9, 3)},
            "doors": sum(o["kind"] == "door" for o in ops),
            "windows": sum(o["kind"] == "window" for o in ops),
            "columns": {"count": len(cols),
                        "concrete_m3": round(sum(c["width"] * c["depth"] * c["height"] for c in cols) / 1e9, 3)}}


def compare(expected: dict, actual: dict, tol=5.0) -> dict:
    """Round-trip check: model we sent vs what was read back from the product."""
    diffs = []
    for kind in ("walls", "openings", "columns"):
        e, a = len(expected.get(kind, [])), len(actual.get(kind, []))
        if e != a:
            diffs.append(f"{kind}: expected {e}, got {a}")
    qe, qa = quantities(expected), quantities(actual)
    if abs(qe["walls"]["length_m"] - qa["walls"]["length_m"]) * 1000 > tol * max(1, len(expected.get("walls", []))):
        diffs.append(f"wall length {qe['walls']['length_m']} vs {qa['walls']['length_m']} m")
    return {"match": not diffs, "differences": diffs}
