# SPDX-License-Identifier: GPL-3.0-or-later
"""A plan read into what is actually drawn on it: walls, openings, columns, stairs.

The rules, and why each one is a rule rather than a guess:

* **A wall is the space between two faces.** Two parallel segments on a wall layer, 80 mm
  to 610 mm apart and overlapping by at least 300 mm, bound one wall body. The thickness is
  the measured distance, never a default.
* **A face can serve several bodies along its length.** A long face drawn unbroken past a
  junction, against a face that is broken there, is two walls, not one: the body is the
  overlap of the two faces.
* **Collinear bodies that touch are one wall.** A drafter draws one wall in pieces; the
  reader joins them back.
* **A wall is at least 450 mm long.** Anything shorter is a jamb, a reveal or a tick.
* **Two bodies never occupy the same space.** Where three parallel lines exist, the pair
  that encloses the others is the wall and the inner pair is not a second wall.
* **A door is drawn as a leaf, a window as two jambs.** The door layer's leaves and arcs
  are doors; the window layer's paired jamb ticks are windows. A curtain wall's mullions
  and glass are not windows: they are not an opening in a wall, and counting them is how a
  facade of 265 units becomes 144 windows that do not exist.
* **A body closed at both ends by its own caps is reported as an outline**, not silently
  counted as a wall: at the edge of a void that shape is a slab edge or a beam, and the
  person reading the numbers should see which is which.

Every primitive on a wall layer is either part of a body or counted in the ledger as not
read, with its layer and type. Nothing is dropped in silence.
"""
from __future__ import annotations

import bisect

import math
import re
from collections import Counter, defaultdict

TOL = 1.0            # mm: two coordinates closer than this are the same line
# A plan is turned against the world more often than it is drawn square: a survey, a rotated
# site, a sheet laid out at an angle. Below this the tilt cannot move a face out of TOL.
NOISE_DEG = 0.05     # degrees

# A body shorter than this many times its own thickness is a pier, not a wall. A column and a
# shear wall are told apart by proportion, not by an absolute size, and design practice puts the
# line between 2 and 3; 2 catches the near-square element without taking a short shear wall.
WALL_ASPECT = 2.0
T_MIN = 80.0         # mm: the thinnest partition the reader will call a wall
T_MAX = 610.0        # mm: the thickest
# The pair above is the fallback, not the rule. A fixed 80-610 mm is a guess about a drawing this
# reader has not seen: a 60 mm partition, a 700 mm shear wall, and a drawing whose every second
# line is a face all sit outside it, and the first two lose walls that are there while the third
# gains walls that are not. The band is measured from the layer's own faces instead
# (`_thickness_band`), and this pair is used only where a layer offers no repeated gap at all -
# there, accepting every pair would invent walls, and refusing is the honest answer.
BAND_FLOOR = 20.0        # mm: nothing thinner than this is a wall body
BAND_CEILING = 3000.0    # mm: nothing thicker than this is a wall body
BAND_TOL = 0.06          # a thickness repeats within 6% of itself
BAND_SUPPORT = 0.02      # a gap is a thickness the drawing uses at 2% of the layer's gaps
# A wall's thickness is a set of values the layer repeats, not a range: a layer with a 200 mm
# partition and a 600 mm wall has two thicknesses, and a range spanning them also spans the 400 mm
# nothing sits at. The values are guarded one by one instead - a partition thinner than 50 mm is a
# drafting artefact, and a wall thicker than a metre is a distance between two walls.
WALL_THICKNESS_MIN = 50.0
WALL_THICKNESS_MAX = 1000.0
MIN_OVERLAP = 300.0  # mm: how much of the two faces must run together
# mm2: a fill that closes a region at least this big and sits in no element is a plate.
FILL_SLAB_AREA = 1.0e6
# How far a wall line can be from an unhosted opening and still be the reason it is unhosted:
# 26-3's eight unhosted doors are 602-3,896 mm from the nearest wall, and the four furthest have
# no wall line at all within 2,500 mm. The number is the reach of a room, not of a door.
UNHOSTED_LINEWORK_MM = 2500.0
# A judgement, not a measurement: twice the thickest value a layer repeats is the last span a
# thickness can be read as a misread thickness. Past it the two faces are two parallel lines with
# a room between them, and nobody is asked anything. If it is ever changed, it changes here.
THICKNESS_DECISION_RATIO = 2.0
MIN_WALL = 450.0     # mm: shortest wall body
STRUCTURE_SPAN = 2500.0  # mm: a wall network reaches at least this far each way;
                         # a bed drawn with a double border reaches 2,000 x 1,600
MERGE_GAP = 20.0     # mm: collinear bodies this close are one wall

# A curtain wall is drawn as a stack, not as two faces: glazing, mullion, steel, insulation and
# facing run parallel a few tens of millimetres apart. These are the bands that turn a stack into
# one surface. Pairing the lines the way a masonry wall is paired gives ten panes per stack, and a
# building wearing ten overlapping skins is not a reading of the drawing.
FACADE_ROLES = ("steel", "glass", "aluminium", "curtain")
FACADE_STACK = 1500.0    # mm: parallel lines within this of each other are one assembly
FACADE_MIN_DEPTH = 40.0  # mm: a single line is not an assembly
FACADE_MIN_RUN = 1000.0  # mm: shortest facade surface
CLUSTER = 120.0      # mm: primitives closer than this belong to one symbol
#: Primitives on a window layer whose extents are within this of each other are one
#: symbol: a sash is drawn as its frame and its arc, and they touch.
WINDOW_TOUCH = 50.0
#: Two rings of one centre whose radii differ by no more than this are the two faces of one
#: circular wall. 600 mm is the thickest wall the straight-wall rule accepts.
CURVED_MAX_THICKNESS = 600.0
#: How far apart two sashes of one window may stand, as a multiple of the sash's own size.
#: The two sashes of one window stand inside one opening and meet at its middle, so their
#: centres are at most two sash-widths apart; the extra tenth is drawing slop. At 10 this
#: paired two windows six metres apart into one 7,350 mm window, because a reach measured in
#: the sash's own size with no ceiling reaches across a whole room. On 26-3 the paired sashes
#: stand 1,400 mm apart against a 700 mm sash - exactly two sash-widths, and inside this bound.
WINDOW_PAIR_REACH = 2.2

_COLUMN_BLOCK = re.compile(r"col|st[üu]tze|عمود|pillar", re.I)


SNAP_DEG = 1.0   # a face within this of an axis is that axis, and says it was snapped


def _segments(drawing, layers, report=None):
    """Axis-aligned segments of the primitives on these layers, in mm.

    A face within SNAP_DEG of an axis is snapped to it rather than thrown away: one degree of
    tilt over five metres is 87 mm of displacement, which is 87 times the tolerance the pairing
    grants, so "not horizontal" was not a precision test - it was blindness. Every face that is
    still dropped is counted by reason in `report`, because 213 primitives on a wall layer came
    out of here as 54 segments with nothing saying where the other 200 went.
    """
    segs = []
    if report is not None:
        report.update({"edges": 0, "segments": 0, "dropped_not_a_line": 0, "dropped_fill": 0,
                       "dropped_zero_length": 0, "dropped_off_axis": 0,
                       "snapped_within_1_deg": 0, "snapped_max_deg": 0.0,
                       "off_axis_deg": {}})
    for prim in drawing.prims:
        if prim["layer"] not in layers:
            continue
        if report is not None and (prim["type"] not in ("line", "poly")):
            report["dropped_not_a_line"] += 1
        if report is not None and (prim.get("fill") or prim.get("pattern") is not None):
            report["dropped_fill"] += 1
        # A hatch line is a fill, not an edge: on a wall layer (A-DUVAR-TARAMA is a hatch on a
        # wall) its thousands of 45-degree lines paired into walls that are not there. Its
        # boundary polygon is the fill too, and a fill is not a wall.
        if prim["type"] not in ("line", "poly") or prim.get("fill") or prim.get("pattern") is not None:
            continue
        pts = prim.get("pts") or []
        closed = prim.get("closed") and len(pts) > 2
        pairs = list(zip(pts, pts[1:])) + ([(pts[-1], pts[0])] if closed else [])
        for (x1, y1), (x2, y2) in pairs:
            dx, dy = abs(x2 - x1), abs(y2 - y1)
            # A face the drafter drew square arrives a few thousandths of a degree off its axis
            # once the drawing has been turned back into its own frame - the angle is measured
            # from a histogram, and the drawing's own faces carry a little noise. Over a
            # forty-metre wall that residual is four millimetres, so the fixed 1 mm test threw
            # the wall away and a turned plan came back with 198 walls against 200 square. The
            # tolerance grows with the face's own length, and never past 0.006 degrees of tilt.
            tol = max(TOL, (dx + dy) * 1e-4)
            if report is not None:
                report["edges"] += 1
            if abs(y1 - y2) <= tol and dx > tol:
                segs.append({"o": "H", "off": y1, "a": min(x1, x2), "b": max(x1, x2),
                             "layer": prim["layer"], "prim": prim})
            elif abs(x1 - x2) <= tol and dy > tol:
                segs.append({"o": "V", "off": x1, "a": min(y1, y2), "b": max(y1, y2),
                             "layer": prim["layer"], "prim": prim})
            elif dx <= tol and dy <= tol:
                if report is not None:
                    report["dropped_zero_length"] += 1
            else:
                import math as _math
                _deg = _math.degrees(_math.atan2(dy, dx)) % 90.0
                _off = min(_deg, 90.0 - _deg)
                if _off <= SNAP_DEG and max(dx, dy) > tol:
                    if report is not None:
                        report["snapped_within_1_deg"] += 1
                        report["snapped_max_deg"] = round(max(report["snapped_max_deg"], _off), 3)
                    if dy <= dx:
                        _y = (y1 + y2) / 2.0
                        segs.append({"o": "H", "off": _y, "a": min(x1, x2), "b": max(x1, x2),
                                     "layer": prim["layer"], "prim": prim,
                                     "snapped_to_axis": True, "angle_deg": round(_off, 3)})
                    else:
                        _x = (x1 + x2) / 2.0
                        segs.append({"o": "V", "off": _x, "a": min(y1, y2), "b": max(y1, y2),
                                     "layer": prim["layer"], "prim": prim,
                                     "snapped_to_axis": True, "angle_deg": round(_off, 3)})
                else:
                    if report is not None:
                        report["dropped_off_axis"] += 1
                        _bucket = ("0-2" if _off <= 2 else "2-5" if _off <= 5 else
                                   "5-15" if _off <= 15 else "15-45")
                        report["off_axis_deg"][_bucket] = report["off_axis_deg"].get(_bucket, 0) + 1
    if report is not None:
        report["segments"] = len(segs)
    return segs


def _thickness_band(segs):
    """The thicknesses this layer's own faces repeat, or None when they repeat none.

    A wall body is the gap between two parallel faces, and which gaps are walls is the question
    the fixed band answers with a guess. Here the layer answers it: every gap between two faces
    of the same layer and the same direction is collected, a gap that repeats at least
    `BAND_SUPPORT` of the layer's gaps (and at least three times) is a thickness the drawing
    uses, and the band is the range those repeated thicknesses span.

    None is a real answer and it is the guard: a layer whose gaps are all different has no
    thickness, and a band invented for it would call every pair of parallel lines a wall. The
    caller keeps the conservative fixed band there, which refuses.

    The unit and the sheet's scale are already applied before this runs - the reader converts
    the file to millimetres and the plot scale to real size - so the band is in real
    millimetres and a drawing in metres and the same drawing in millimetres agree.
    """
    offsets = defaultdict(list)
    for seg in segs:
        offsets[seg["o"]].append(seg)
    gaps = []
    for values in offsets.values():
        values.sort(key=lambda seg: seg["off"])
        for index, first in enumerate(values):
            # A face's partner is the nearest parallel face it runs alongside. Every pair in the
            # layer is not a candidate: in a building, the distance from one wall to the next is
            # 2.5 m and there are hundreds of them, and a band built from those would swallow
            # every parallel line on the floor. The nearest overlapping neighbour is the only
            # gap that can be a body, so it is the only one the band is measured from.
            for second in values[index + 1:]:
                gap = second["off"] - first["off"]
                if gap > BAND_CEILING:
                    break
                if gap < BAND_FLOOR:
                    continue
                if min(first["b"], second["b"]) - max(first["a"], second["a"]) < MIN_OVERLAP:
                    continue
                gaps.append(gap)
                break
    if len(gaps) < 3:
        return None
    gaps.sort()
    clusters = []
    for gap in gaps:
        # Compared with the cluster's first gap, never with its last: a chain that grows 6% at a
        # time would swallow a 100 mm partition and a 2 m distance into one "thickness".
        if clusters and gap <= clusters[-1][0] * (1.0 + BAND_TOL):
            clusters[-1].append(gap)
        else:
            clusters.append([gap])
    need = max(3, int(round(len(gaps) * BAND_SUPPORT)))
    supported = [cluster for cluster in clusters if len(cluster) >= need]
    if not supported:
        return None
    # The thicknesses the layer uses, each guarded on its own. A range from the thinnest to the
    # thickest was rejected whole whenever a drafting artefact (a double line 35 mm apart) or a
    # distance between two walls (2,260 mm) passed the support test - and on 26-3 that threw away
    # the 600 mm and the 150 mm the layer repeats most often.
    values = []
    dropped = []
    for cluster in supported:
        value = round(cluster[0], 1)
        if not (WALL_THICKNESS_MIN <= value <= WALL_THICKNESS_MAX):
            # A thickness the layer repeats but that is outside what a wall can be. It is not a
            # thickness this reader will use, and it is not dropped in silence either: the value,
            # how many gaps closed on it, and the bounds it missed are kept with the band.
            dropped.append({"thickness_mm": value, "gaps": len(cluster),
                            "bounds_mm": [WALL_THICKNESS_MIN, WALL_THICKNESS_MAX]})
            continue
        if any(abs(value - seen) <= seen * BAND_TOL for seen in values):
            continue
        values.append(value)
    if not values:
        return None
    values.sort()
    return {"values": values, "thicknesses": len(values),
            "dropped_outside_the_wall_bounds": dropped,
            "supported": sum(len(cluster) for cluster in supported), "gaps": len(gaps),
            "source": "measured from this layer's own face pairs"}


# The constants the legacy band was read with, kept with it and used by nothing else: they are the
# numbers that produced 187 walls on 26-3, and they belong to the subtraction that names the walls
# the layer's own thicknesses took away.
BAND_FLOOR = 20.0        # mm: nothing thinner than this is a wall body
BAND_CEILING = 3000.0    # mm: nothing thicker than this is a wall body
BAND_SUPPORT = 0.02      # a gap is a thickness the drawing uses at 2% of the layer's gaps
BAND_MAX_RATIO = 8.0     # a band wider than this says the layer has no thickness at all


def _thickness_band_as_a_range(segs):
    """The band as the reader read it before `ed79538`: a range, kept to subtract with.

    This is the function that produced 187 walls on 26-3, kept verbatim so the walls a layer's own
    thicknesses took away can be named from one reading instead of by diffing two commits. It is
    not the rule any more - `_thickness_band` is - and nothing but the subtraction calls it.

    The thicknesses this layer's own faces repeat, or None when they repeat none.

    A wall body is the gap between two parallel faces, and which gaps are walls is the question
    the fixed band answers with a guess. Here the layer answers it: every gap between two faces
    of the same layer and the same direction is collected, a gap that repeats at least
    `BAND_SUPPORT` of the layer's gaps (and at least three times) is a thickness the drawing
    uses, and the band is the range those repeated thicknesses span.

    None is a real answer and it is the guard: a layer whose gaps are all different has no
    thickness, and a band invented for it would call every pair of parallel lines a wall. The
    caller keeps the conservative fixed band there, which refuses.

    The unit and the sheet's scale are already applied before this runs - the reader converts
    the file to millimetres and the plot scale to real size - so the band is in real
    millimetres and a drawing in metres and the same drawing in millimetres agree.
    """
    offsets = defaultdict(list)
    for seg in segs:
        offsets[seg["o"]].append(seg)
    gaps = []
    for values in offsets.values():
        values.sort(key=lambda seg: seg["off"])
        for index, first in enumerate(values):
            # A face's partner is the nearest parallel face it runs alongside. Every pair in the
            # layer is not a candidate: in a building, the distance from one wall to the next is
            # 2.5 m and there are hundreds of them, and a band built from those would swallow
            # every parallel line on the floor. The nearest overlapping neighbour is the only
            # gap that can be a body, so it is the only one the band is measured from.
            for second in values[index + 1:]:
                gap = second["off"] - first["off"]
                if gap > BAND_CEILING:
                    break
                if gap < BAND_FLOOR:
                    continue
                if min(first["b"], second["b"]) - max(first["a"], second["a"]) < MIN_OVERLAP:
                    continue
                gaps.append(gap)
                break
    if len(gaps) < 3:
        return None
    gaps.sort()
    clusters = []
    for gap in gaps:
        # Compared with the cluster's first gap, never with its last: a chain that grows 6% at a
        # time would swallow a 100 mm partition and a 2 m distance into one "thickness".
        if clusters and gap <= clusters[-1][0] * (1.0 + BAND_TOL):
            clusters[-1].append(gap)
        else:
            clusters.append([gap])
    need = max(3, int(round(len(gaps) * BAND_SUPPORT)))
    supported = [cluster for cluster in clusters if len(cluster) >= need]
    if not supported:
        return None
    lo = min(cluster[0] for cluster in supported) * (1.0 - BAND_TOL)
    hi = max(cluster[-1] for cluster in supported) * (1.0 + BAND_TOL)
    if lo <= 0 or hi / lo > BAND_MAX_RATIO:
        return None
    return {"lo": round(lo, 1), "hi": round(hi, 1), "thicknesses": len(supported),
            "supported": sum(len(cluster) for cluster in supported), "gaps": len(gaps),
            "source": "measured from this layer's own face pairs"}


# A thickness the layer closes on with a cap: a short line whose two ends land on two faces of
# the same layer is a wall's end, and the distance between those faces is the wall's thickness.
# The face pairs only measure the walls whose two faces run alongside each other; a wall that is
# short, or whose faces are broken by an opening, closes on nothing there and its thickness never
# reaches the list. The caps are the other measurement of the same thing, and the two are counted
# apart so a number can say which one gave it.
CAP_OCCURRENCES = 3      # a distance the layer closes on this many times is a thickness it uses
CAP_MIN_MM = 50.0        # mm: below this a cap closes on a shelf or a skirting, not a wall
CAP_MAX_MM = 1000.0      # mm: above this a cap closes on a room, not a wall
CAP_END_TOL = 25.0       # mm: how far a cap's end may sit from the face it lands on


def _caps_for(segs):
    """The thicknesses each layer closes on with a cap, counted, with a sample handle.

    A cap is a segment whose two ends each land on a face of the same layer running the other
    way. The distance between those two faces is the thickness it closes on. Nothing here decides
    what a wall is: it measures, counts, and keeps the handle of the first caps that closed, so
    every thickness in the list can be looked at in the drawing by name.
    """
    by_layer = defaultdict(list)
    for seg in segs:
        by_layer[seg["layer"]].append(seg)
    out = {}
    for layer, items in by_layer.items():
        faces = {"H": [], "V": []}
        for seg in items:
            faces[seg["o"]].append(seg)
        counts = {}
        for cap in items:
            length = round(cap["b"] - cap["a"], 1)
            if length <= 0:
                continue
            other = "V" if cap["o"] == "H" else "H"
            on_a_face = 0
            for end in (cap["a"], cap["b"]):
                for face in faces[other]:
                    if (abs(face["off"] - end) <= CAP_END_TOL
                            and face["a"] - CAP_END_TOL <= cap["off"] <= face["b"] + CAP_END_TOL):
                        on_a_face += 1
                        break
            if on_a_face != 2:
                continue
            # A polyline arrives as many segments, so one primitive can close on the same
            # distance a hundred times. The rule asks how many places the layer closes on a
            # distance, not how many segments a single line was cut into, so a primitive counts
            # once however many of its segments close. The handles are distinct for the same
            # reason: three copies of one handle show a person one place, not three.
            handle = str(cap["prim"].get("handle") or cap["prim"].get("id") or "?")
            seen = counts.setdefault(length, {"times": 0, "handles": [], "_prims": set()})
            if handle in seen["_prims"]:
                continue
            seen["_prims"].add(handle)
            seen["times"] += 1
            if len(seen["handles"]) < 3:
                seen["handles"].append(handle)
        out[layer] = counts
    return out


def _bands_for(segs):
    """One band per layer: the fixed list where it has one, widened by what the layer closes on.

    The fixed list is knowledge - a layer name says what is built there - and it stays as the
    prior. It is not the whole truth about one drawing, though: 26-3 closes 240 mm and 100 mm
    partitions on a layer whose list has 120, 150, 200, 330 and 400, and a wall at a thickness the
    list does not have is a wall the reader cannot see. So each layer's list is widened by the
    distances that layer closes on with a cap, under three conditions, and every widening is
    printed with its layer, its thickness, how many times it closed and a handle to look at.
    """
    bands = {}
    caps = _caps_for(segs)
    for layer in sorted({seg["layer"] for seg in segs}):
        band = _thickness_band([seg for seg in segs if seg["layer"] == layer])
        if not band:
            continue
        expanded, out_of_band = [], []
        for thickness, seen in sorted((caps.get(layer) or {}).items()):
            if seen["times"] < CAP_OCCURRENCES:
                continue
            entry = {"thickness_mm": thickness, "times_closed": seen["times"],
                     "sample_handles": list(seen["handles"]),
                     "source": "closed on by a cap in this drawing"}
            if not (CAP_MIN_MM <= thickness <= CAP_MAX_MM):
                out_of_band.append(entry)
                continue
            if any(abs(thickness - value) <= value * BAND_TOL for value in band["values"]):
                continue
            expanded.append(entry)
            band["values"] = sorted(band["values"] + [thickness])
        band["thicknesses"] = len(band["values"])
        band["expanded_from_caps"] = expanded
        band["thickness_out_of_band"] = out_of_band
        bands[layer] = band
    return bands


def _face_pair_name(first, second):
    """The two faces of a refused pair, by the drawing's own handle.

    The handle is the name two readers of the same file can compare by; the reader's own id is
    this build's name for a primitive and means nothing in the file. A file that carries no
    handles gets a synthetic one per primitive, which is still a name the payload can print.
    """
    names = []
    for seg in (first, second):
        prim = seg["prim"]
        names.append(str(prim.get("handle") or prim.get("id") or "?"))
    return tuple(sorted(names))


def _refuse(refused, first, second, group):
    """Record a refused pair once, however many times its faces meet.

    A face drawn as a polyline arrives as many segments, so two faces meet in hundreds of segment
    pairs: 26-3 compared 790 of them and the drawing holds a handful of pairs. The comparisons
    say how much work the reader did; the pairs say what the drawing has. Both are kept, under
    names that say which is which, because reporting one as the other is how 790 came to be read
    as 790 walls the drawing does not have.
    """
    refused["no_separation_comparisons"] = refused.get("no_separation_comparisons", 0) + 1
    pair = _face_pair_name(first, second)
    seen = refused.setdefault("_seen", set())
    if pair in seen:
        return
    seen.add(pair)
    refused["no_separation"] = refused.get("no_separation", 0) + 1
    refused.setdefault("pairs", []).append({
        "faces": list(pair),
        "layer": group[0],
        "axis": group[1],
        "offset": round(first["off"], 1),
    })


def _refusals(refused):
    """The refusals as the payload carries them; the dedupe set stays inside."""
    out = {key: value for key, value in refused.items() if not key.startswith("_")}
    if "pairs" in out:
        out["pairs"] = sorted(out["pairs"],
                              key=lambda p: (p["layer"], p["axis"], p["offset"], p["faces"]))
    return out



# The facade rule's own numbers, named here so no reader has to guess what a facade wall is.
FACADE_GAP_MIN_MM = 100.0       # mm: nearer than this the partner is the same face drawn twice
FACADE_GAP_MAX_MM = 800.0       # mm: further than this the partner is another element
FACADE_OVERLAP_MIN_MM = 1000.0  # mm: a partner shorter than this alongside is a mullion
FACADE_OVERLAP_SHARE = 0.9      # the partner must run alongside 90% of the shorter of the two
FACADE_ANGLE_TOL_DEG = 1.0      # a partner that is not parallel is not a face of the same wall
FACADE_EDGE_TOL_MM = 1000.0     # mm: a facade face stands on the building's outer boundary


def _facade_walls(segs, walls, roles, partner_segs):
    """Walls whose second face is on a layer that is not a wall, and the faces that found none.

    A face is a candidate when it lies on a wall layer and is not already part of a wall. Its
    partner must be parallel, on a layer whose role is not "wall", 100-800 mm away, and run
    alongside it for at least 1,000 mm. The nearest partner is the wall's other face; the rest are
    counted in `partner_alternatives_dropped`. A candidate with no partner is named in
    `face_unpaired` with its layer and its two ends - never dropped, never counted as zero.
    """
    used = set()
    for wall in walls:
        for pid in wall.get("prims") or ():
            if pid:
                used.add(pid)
    # A partner that is part of a closed loop is a column or a beam drawn as a closed outline,
    # not a face: a wall's other face runs alongside the wall and is open at both ends. The loop
    # test is the segment's own two ends - when both are shared with other segments of the same
    # layer, the segment closes something and cannot be a face.
    ends = defaultdict(int)
    for seg in partner_segs:
        if roles.get(seg["layer"]) == "wall":
            continue
        for end in (seg["a"], seg["b"]):
            ends[(seg["layer"], seg["o"], round(seg["off"], 1), round(end, 1))] += 1

    def in_a_loop(seg):
        first = ends.get((seg["layer"], seg["o"], round(seg["off"], 1), round(seg["a"], 1)), 0)
        second = ends.get((seg["layer"], seg["o"], round(seg["off"], 1), round(seg["b"], 1)), 0)
        return first > 1 and second > 1

    partners = {}
    partner_offsets = {"H": set(), "V": set()}
    for seg in partner_segs:
        if roles.get(seg["layer"]) == "wall":
            continue
        if in_a_loop(seg):
            continue
        partners.setdefault((seg["o"], round(seg["off"], 1)), []).append(seg)
        partner_offsets[seg["o"]].add(round(seg["off"], 1))
    partner_offsets = {axis: sorted(offsets) for axis, offsets in partner_offsets.items()}
    facade, unpaired = [], []
    interior_rejected = []
    mullions = []
    per_face = []
    # Every stage of the pairing publishes how many faces reached it and how many left, because
    # a rule that narrows 136 faces to 24 without saying which step took them cannot be argued
    # with - and a count that only prints its result cannot be told apart from a broken filter.
    stages = {"faces_on_wall_layers": 0, "faces_already_in_a_wall": 0, "faces_too_short": 0,
              "faces_on_the_envelope": 0, "faces_with_a_partner": 0, "faces_with_no_partner": 0,
              "partners_found": 0, "walls_made": 0, "walls_dropped_under_minimum": 0,
              "nearest_partner_under_minimum": 0}
    alternatives = 0
    # The building's own boundary, from the wall layers: the two extreme offsets of their faces.
    offsets = [seg["off"] for seg in segs]
    boundary = (min(offsets), max(offsets)) if offsets else None
    for seg in segs:
        if roles.get(seg["layer"]) != "wall":
            continue
        stages["faces_on_wall_layers"] += 1
        prim_id = (seg.get("prim") or {}).get("id")
        if prim_id in used:
            stages["faces_already_in_a_wall"] += 1
            continue
        length = seg["b"] - seg["a"]
        # A panel is short by nature: a facade panel between two mullions is 1,350 mm, and the
        # 1,000 mm minimum was written for a wall, not for a face. It used to drop 834 faces
        # here before the pairing ever ran, which is the facade deleted and the count clean.
        # The minimum now applies to the wall that comes out, and what it exempts is counted.
        if length < FACADE_OVERLAP_MIN_MM:
            stages["faces_too_short"] += 1
            # A short face on a wall layer inside a curtain wall is a mullion, not a wall: the
            # facade is one continuous wall and the panels between the mullions are not gaps in
            # it. It is recorded as evidence of the facade system, never as a wall and never as
            # a gap, because a 2,740 mm space between two mullions is not a hole in the wall.
            mullions.append({"layer": seg["layer"], "axis": seg["o"],
                             "from_mm": round(seg["a"], 1), "to_mm": round(seg["b"], 1),
                             "at_mm": round(seg["off"], 1), "length_mm": round(length, 1),
                             "handle": str((seg.get("prim") or {}).get("handle") or "")})
            continue
        # A partner is a face that runs the same way: two parallel lines, never a horizontal one
        # paired with a vertical. The first version looked in the other direction and made nine
        # walls out of a horizontal face and a vertical mullion whose offsets happened to be
        # close - the tests caught it before the number reached anyone.
        other = seg["o"]
        # A facade stands on the building's envelope. A concrete face in the middle of the plan
        # with a steel line inside it is a wall and its reinforcement, not a curtain wall - and a
        # rule that cannot tell them apart turns the reinforcement into a second wall. The
        # boundary is measured from the wall layers' own extent, so it is the drawing's, not a
        # number typed here. What it rejects is named, with its coordinates.
        if boundary and not (abs(seg["off"] - boundary[0]) <= FACADE_EDGE_TOL_MM
                             or abs(seg["off"] - boundary[1]) <= FACADE_EDGE_TOL_MM):
            stages["faces_off_the_envelope"] = stages.get("faces_off_the_envelope", 0) + 1
            interior_rejected.append({"layer": seg["layer"], "axis": seg["o"],
                                      "from_mm": round(seg["a"], 1), "to_mm": round(seg["b"], 1),
                                      "at_mm": round(seg["off"], 1),
                                      "handle": str((seg.get("prim") or {}).get("handle") or "")})
            continue
        found = []
        # Only the offsets that exist, found by bisect: the scan used to walk 1,601 integers per
        # face - 1,337 faces on 26-3 - and that walk alone took the reading past its time budget.
        offsets_here = partner_offsets.get(other) or ()
        first = bisect.bisect_left(offsets_here, seg["off"] - FACADE_GAP_MAX_MM)
        last = bisect.bisect_right(offsets_here, seg["off"] + FACADE_GAP_MAX_MM)
        for offset in offsets_here[first:last]:
            for partner in partners.get((other, offset), ()):
                gap = abs(partner["off"] - seg["off"])
                if not (FACADE_GAP_MIN_MM <= gap <= FACADE_GAP_MAX_MM):
                    continue
                overlap = min(seg["b"], partner["b"]) - max(seg["a"], partner["a"])
                shorter = min(seg["b"] - seg["a"], partner["b"] - partner["a"])
                if overlap < shorter * FACADE_OVERLAP_SHARE:
                    continue
                if shorter >= FACADE_OVERLAP_MIN_MM and overlap < FACADE_OVERLAP_MIN_MM:
                    continue
                found.append((gap, partner))
        stages["faces_on_the_envelope"] += 1
        stages["partners_found"] += len(found)
        per_face.append(len(found))
        if not found:
            stages["faces_with_no_partner"] += 1
            unpaired.append({"layer": seg["layer"], "axis": seg["o"],
                             "from_mm": round(seg["a"], 1), "to_mm": round(seg["b"], 1),
                             "at_mm": round(seg["off"], 1),
                             "handle": str((seg.get("prim") or {}).get("handle") or "")})
            continue
        found.sort(key=lambda pair: pair[0])
        # One wall per partner, and the space between two partners stays a space. A facade face
        # carries several short partners - a panel between two mullions - and one wall per face
        # merged the panels and closed the 2,740 mm the drawing leaves between them. The nearest
        # partner alone is worse: where the two faces are cut at different places its intersection
        # is a sliver, and the south side fell from 86,100 mm to 2,680. Every partner inside the
        # face is a wall; what lies between two partners is not.
        # The wall runs the primary face's whole extent. A curtain wall is one continuous wall,
        # and the space between two mullions inside it is not a gap in the wall - the drawing's
        # own 2,740 mm spacings are mullions, and only a gap the reference also has (6,940 on the
        # south) is a gap. The nearest partner gives the thickness; the rest are alternatives.
        made = 0
        for gap, partner in found[:1]:
            lo, hi = seg["a"], seg["b"]
            if hi - lo <= 0:
                continue
            if seg["o"] == "H":
                start = [round(lo, 1), round(seg["off"], 1)]
                end = [round(hi, 1), round(seg["off"], 1)]
                face_left = [[round(lo, 1), round(seg["off"], 1)], [round(hi, 1), round(seg["off"], 1)]]
                face_right = [[round(lo, 1), round(partner["off"], 1)], [round(hi, 1), round(partner["off"], 1)]]
            else:
                start = [round(seg["off"], 1), round(lo, 1)]
                end = [round(seg["off"], 1), round(hi, 1)]
                face_left = [[round(seg["off"], 1), round(lo, 1)], [round(seg["off"], 1), round(hi, 1)]]
                face_right = [[round(partner["off"], 1), round(lo, 1)], [round(partner["off"], 1), round(hi, 1)]]
            facade.append({
                "id": f"F{len(facade) + 1:03d}", "layer": seg["layer"], "form": "facade",
                "certainty": "derived", "start": start, "end": end,
                "length": round(hi - lo, 1), "thickness": round(gap, 1),
                "face_left": face_left, "face_right": face_right, "axis": [start, end],
                "partner_layer": partner["layer"],
                "partner_handle": str((partner.get("prim") or {}).get("handle") or ""),
                "prims": [p for p in (prim_id, (partner.get("prim") or {}).get("id")) if p],
                "source": "a wall-layer face paired with a face on a layer that is not a wall",
            })
            made += 1
            stages["walls_made"] += 1
            if hi - lo < FACADE_OVERLAP_MIN_MM:
                stages["walls_under_minimum_kept"] = stages.get("walls_under_minimum_kept", 0) + 1
        if made:
            stages["faces_with_a_partner"] += 1
        if not made:
            unpaired.append({"layer": seg["layer"], "axis": seg["o"],
                             "from_mm": round(seg["a"], 1), "to_mm": round(seg["b"], 1),
                             "at_mm": round(seg["off"], 1),
                             "handle": str((seg.get("prim") or {}).get("handle") or "")})
        alternatives += max(0, len(found) - 1)
    seen, merged = set(), 0
    unique = []
    for wall in facade:
        key = (tuple(wall["start"]), tuple(wall["end"]), wall["thickness"], wall["partner_layer"])
        if key in seen:
            merged += 1
            continue
        seen.add(key)
        unique.append(wall)
    for index, wall in enumerate(unique, start=1):
        wall["id"] = f"F{index:03d}"
    facade = unique
    counts = {"facade_walls_formed": len(facade),
              "duplicate_walls_merged": merged,
              "facade_pairing_stages": stages,
              "facade_partners_per_face": {
                  "faces": len(per_face),
                  "median": sorted(per_face)[len(per_face) // 2] if per_face else None,
                  "max": max(per_face) if per_face else None,
                  "min": min(per_face) if per_face else None,
                  "histogram": {str(k): per_face.count(k) for k in sorted(set(per_face))},
              },
              "facade_mullions": {"count": len(mullions), "named": mullions[:50],
                                  "named_truncated_to": 50 if len(mullions) > 50 else None,
                                  "note": ("a space between two mullions is not a gap in the wall: "
                                           "the facade is continuous and these are its system")},
              "interior_pair_rejected": {"count": len(interior_rejected),
                                         "named": interior_rejected[:50],
                                         "named_truncated_to": 50 if len(interior_rejected) > 50 else None},
              "partner_alternatives_dropped": alternatives,
              "face_unpaired": {"count": len(unpaired), "named": unpaired[:50],
                                "named_truncated_to": 50 if len(unpaired) > 50 else None}}
    return facade, counts

def _bodies(segs, bands=None, allow_fallback=True, refused=None):
    """Wall bodies from parallel faces, and the pairs that were read and refused.

    A pair whose faces sit on top of each other has no separation, so there is nothing between
    them to be a wall, and this has always dropped it. Dropping it in silence is the defect: the
    drawing carries a pair that was read and refused, and a count that does not name the refusal
    cannot be told apart from a pair the reader never saw. `refused` is a counter the caller keeps,
    because the refusal happens here and nowhere else.

    The counter records how many analyses fed it. One analysis of a file compares every pair of
    segments on a layer and an axis, and the same drawing can be analysed more than once - 26-3
    is analysed eleven times while only one of those analyses is the one that reports - so a pair
    count without the number of analyses cannot be read as a count of the drawing.
    """
    if refused is not None:
        refused["analyses"] = refused.get("analyses", 0) + 1
    groups = defaultdict(list)
    for index, seg in enumerate(segs):
        groups[(seg["layer"], seg["o"])].append(index)
    out = []
    for key, index_list in groups.items():
        band = (bands or {}).get(key[0])
        if not band:
            # A layer that derived no thickness from its own faces has no wall in it that this
            # reader can point at, and the fixed band is a guess. The guess is allowed only when
            # the file carries a building's own evidence - a dimension anywhere in it - because
            # on a drawing of a building the guess has something to be right about, and on a
            # table of slats it does not. example_r13 has 0 dimension primitives and read 603
            # walls from the guess; 26-3 has 5,316 and reads 187 walls, 171 of them from it.
            if not allow_fallback:
                continue
            band = {"lo": T_MIN, "hi": T_MAX, "values": None}
        index_list.sort(key=lambda i: segs[i]["off"])
        for pos, i in enumerate(index_list):
            first = segs[i]
            for j in index_list[pos + 1:]:
                second = segs[j]
                thickness = second["off"] - first["off"]
                if band.get("values"):
                    if thickness > max(band["values"]) * (1.0 + BAND_TOL):
                        break
                elif thickness > band["hi"]:
                    break
                if thickness <= 0.0:
                    # Two faces at the same offset are a pair with no separation between them.
                    # Named, not skipped: the drawing stated a pair and the reader refused it.
                    # Once per pair of faces, not once per meeting: see `_refuse`.
                    if refused is not None:
                        _refuse(refused, first, second, key)
                    continue
                if band.get("values"):
                    if not any(abs(thickness - value) <= value * BAND_TOL
                               for value in band["values"]):
                        continue
                elif thickness < band["lo"]:
                    continue
                a, b = max(first["a"], second["a"]), min(first["b"], second["b"])
                if b - a < MIN_OVERLAP:
                    continue
                out.append({"layer": first["layer"], "o": first["o"],
                            "off": round((first["off"] + second["off"]) / 2.0, 1),
                            "a": a, "b": b, "t": round(thickness, 1),
                            "f1": first["off"], "f2": second["off"],
                            "faces": [first["prim"], second["prim"]]})
    return out


def _end_caps_summary(caps):
    """How many wall ends are drawn, and every one named by the wall it closes."""
    return {"count": len(caps),
            "length_mm": round(sum(cap["length_mm"] for cap in caps), 1),
            "named": caps}


def _wall_end_caps(segs, walls):
    """The short line across a wall's thickness at its end, named by the wall it closes.

    A 400 mm thick wall ends with a line across its thickness, and that line is exactly 400 mm
    long: 26-3 has 48 segments of exactly 400.0 mm, and 32 of them are the end of a wall. Counted
    as ink that became no wall, they say the reader lost 32 walls; they are the walls' own ends.
    """
    caps = []
    for seg in segs:
        length = seg["b"] - seg["a"]
        if length >= MIN_WALL:
            continue
        for wall in walls:
            (x1, y1), (x2, y2) = wall["start"], wall["end"]
            t = wall.get("thickness") or 0.0
            if t <= 0.0:
                continue
            if seg["o"] == "V" and abs(y1 - y2) < 1.0:
                if abs(seg["off"] - x1) > 1.0 and abs(seg["off"] - x2) > 1.0:
                    continue
                if abs(seg["a"] - (y1 - t / 2.0)) <= 2.0 and \
                        abs(seg["b"] - (y1 + t / 2.0)) <= 2.0:
                    caps.append({"handle": (seg.get("prim") or {}).get("handle"),
                                 "prim": (seg.get("prim") or {}).get("id"),
                                 "layer": seg["layer"], "length_mm": round(length, 1),
                                 "wall": wall["id"], "thickness_mm": t,
                                 "at_mm": round(seg["off"], 1)})
                    break
            elif seg["o"] == "H" and abs(x1 - x2) < 1.0:
                if abs(seg["off"] - y1) > 1.0 and abs(seg["off"] - y2) > 1.0:
                    continue
                if abs(seg["a"] - (x1 - t / 2.0)) <= 2.0 and \
                        abs(seg["b"] - (x1 + t / 2.0)) <= 2.0:
                    caps.append({"handle": (seg.get("prim") or {}).get("handle"),
                                 "prim": (seg.get("prim") or {}).get("id"),
                                 "layer": seg["layer"], "length_mm": round(length, 1),
                                 "wall": wall["id"], "thickness_mm": t,
                                 "at_mm": round(seg["off"], 1)})
                    break
    return caps


def _unpaired_ink(segs, bodies, bands, walls=(), claimed=()):
    """The lines on a wall layer that ended in no wall, each with the reason it did not.

    A line the pairing rule leaves out used to disappear: the count of walls said nothing about it
    and nothing else named it. Every primitive is accounted for here, by the reason it is not a
    face of a wall, and the ones that are not named individually are counted by reason and layer.

    `walls` is every wall, not only the bodies: a facade wall is built from a face on a wall layer
    and a partner on another layer, so it is no body at all, and reading only the bodies counted
    each facade wall's own face as ink that became nothing - 112 segments, 260.3 m of wall on 26-3.

    A primitive is one owner. A polyline on a wall layer splits into several segments, and the
    count used to be of segments: 758 entries were 400 primitives, 358 of them counted twice or
    more, and 38 of those 400 were already the face of a wall. A primitive cannot be both in a
    wall and in the ink that became no wall, so the list is keyed by the file's own handle and a
    handle a wall holds leaves it.
    """
    used = set(claimed or ())
    for body in bodies:
        for face in body.get("faces") or ():
            used.add(face.get("id"))
    owner_of = {}
    for wall in walls or ():
        for prim_id in wall.get("prims") or ():
            used.add(prim_id)
            owner_of.setdefault(prim_id, wall.get("id"))
    by_reason = {}
    by_layer = {}
    per_prim = {}
    segments = 0
    for seg in segs:
        prim = seg.get("prim") or {}
        if prim.get("id") in used:
            continue
        segments += 1
        length = seg["b"] - seg["a"]
        partner = None
        if length < MIN_WALL:
            kind = f"shorter than the shortest wall ({MIN_WALL:g} mm)"
            reason = kind
        else:
            band = bands.get(seg["layer"]) or {}
            best = None
            for other in segs:
                if other is seg or other["o"] != seg["o"] or other["layer"] != seg["layer"]:
                    continue
                gap = abs(other["off"] - seg["off"])
                if gap <= 0.0:
                    continue
                if band.get("values"):
                    if not any(abs(gap - value) <= value * BAND_TOL
                               for value in band["values"]):
                        continue
                elif not (band.get("lo", 0.0) <= gap <= band.get("hi", 0.0)):
                    continue
                overlap = min(seg["b"], other["b"]) - max(seg["a"], other["a"])
                if overlap < MIN_OVERLAP:
                    continue
                # The line that runs alongside this one for the longest is the one that answers
                # for it. The first one found was a 400 mm fragment against a 43 m line, and the
                # reason then named a line that says nothing about why this one is not a wall.
                if best is None or overlap > best[0]:
                    best = (overlap, other)
            if best is None:
                kind = "no parallel line at this layer's thickness"
                reason = kind
            else:
                partner = best[1]
                owner = owner_of.get((partner.get("prim") or {}).get("id"))
                partner_length = partner["b"] - partner["a"]
                # Three different things were one sentence. A line at the thickness with no
                # wall on it is not "another body took it" - nothing took it - and a partner
                # shorter than the line answers a different question again. The kind is the
                # count; the sentence names the handle or the wall, so the reason can be checked.
                if owner is None:
                    kind = "a parallel line at the layer thickness is part of no wall"
                    reason = (f"a parallel line at the layer thickness exists at "
                              f"{(partner.get('prim') or {}).get('handle')}; it is not part of "
                              f"any wall body")
                elif partner_length < length - 0.5:
                    kind = "the parallel line is shorter than the segment"
                    reason = (f"the parallel line is {partner_length:g} mm, shorter than this "
                              f"{length:g} mm segment")
                else:
                    kind = "a parallel line exists but another wall took it"
                    reason = f"a parallel line exists but {owner} took it"
        handle = prim.get("handle")
        entry = per_prim.get(handle)
        if entry is None:
            entry = {"prim": prim.get("id"), "handle": handle, "layer": seg["layer"],
                     "segments": 0, "length_mm": 0.0, "reason": reason, "reason_kind": kind,
                     "longest_mm": 0.0, "reasons": []}
            per_prim[handle] = entry
        entry["segments"] += 1
        entry["length_mm"] += length
        if kind not in entry["reasons"]:
            entry["reasons"].append(kind)
        # The reason that answers for a primitive is the one on its longest segment: a 43 m
        # line with a 50 mm end cap is not a line that is too short to be a wall.
        if length > entry["longest_mm"]:
            entry["longest_mm"] = length
            entry["reason"] = reason
            entry["reason_kind"] = kind
        if partner is not None:
            entry["partner"] = (partner.get("prim") or {}).get("handle")
            entry["partner_length_mm"] = round(partner["b"] - partner["a"], 1)
    named = []
    for handle, entry in per_prim.items():
        entry["length_mm"] = round(entry["length_mm"], 1)
        entry.pop("longest_mm", None)
        by_reason[entry["reason_kind"]] = by_reason.get(entry["reason_kind"], 0) + 1
        by_layer[entry["layer"]] = by_layer.get(entry["layer"], 0) + 1
        # Named, not counted: a primitive shorter than the shortest wall is a detail and the first
        # twenty say what they look like, but a primitive with no parallel partner is a wall the
        # drawing may have and the reader did not read - every one of those is named.
        if len(named) < 20 or entry["reason_kind"] != \
                f"shorter than the shortest wall ({MIN_WALL:g} mm)":
            named.append(entry)
    # The list names every primitive with a reason that is not "too short to be a wall", and the
    # first twenty of those. What it leaves out is counted, not silent: a list that stops at
    # twenty and says nothing reads exactly like a list of twenty.
    return {"count": len(per_prim), "segments": segments, "by_reason": by_reason,
            "by_layer": by_layer, "named": named, "named_count": len(named),
            "not_named": len(per_prim) - len(named)}


def _fill_area(points):
    total = 0.0
    for index in range(len(points)):
        x1, y1 = points[index]
        x2, y2 = points[(index + 1) % len(points)]
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


def _fill_inside(point, poly):
    x, y = point
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi:
            inside = not inside
        j = i
    return inside


def _fills(drawing, walls, plates, columns, slabs):
    """Every hatch fill line given one home by where its own two ends fall.

    A fill is the pattern inside a hatch's boundary. The lines were read and then belonged to
    nothing: the element builders read lines and polys, never `hatch_line`, so a concrete fill
    could be drawn and could not be measured against the wall or the plate it fills.

    The rule is the line's own geometry, not a share and not a threshold:

    * a line whose two ends are inside one element belongs to it;
    * when more than one element holds both ends, the innermost one takes it - a plate under a
      wall must not claim the wall's concrete, because the steel in that wall is scheduled
      against the wall;
    * a line whose ends fall in two different elements belongs to neither and is counted
      `split`: a fill that crosses a boundary describes neither element, and a guessed owner
      puts a wrong number into a take-off;
    * a fill that is in no element and closes a region of at least `FILL_SLAB_AREA` is a plate,
      and becomes one - concrete that carries load has to be an element before its fill can
      belong to it;
    * anything else is `unclaimed`, counted by layer, and a line whose hatch carried no
      boundary at all is `no_region`.

    Every line is counted once, by id, so the four buckets are a partition of the drawing's own
    hatch-line count, and the two are compared rather than assumed equal.
    """
    regions = ((getattr(drawing, "meta", {}) or {}).get("hatch") or {}).get("regions") or []
    report = {"regions": len(regions), "lines": 0, "lines_in_element": 0,
              "lines_in_fill_elements": 0, "lines_in_placed_elements": 0,
              "ambiguous_regions": 0, "ambiguous_lines": 0, "slabs": 0,
              "unclaimed_regions": 0, "unclaimed_lines": 0, "lines_without_region": 0,
              "lines_repeated": 0, "lines_on_sheet": 0,
              "unclaimed_by_layer": {}, "note": ""}
    if not regions:
        return report
    factor = getattr(drawing, "factor", 1.0) or 1.0

    # The lines each hatch generated, and the two ends of each line: the one owner the file
    # states, so no line is guessed into a fill, and the geometry the rule is decided on.
    lines_by_hatch = defaultdict(list)
    ends = {}
    for prim in drawing.prims:
        if prim.get("type") != "hatch_line":
            continue
        owner = prim.get("hatch") or (prim.get("handle") or "").split("/h")[0]
        if owner:
            lines_by_hatch[owner].append(prim.get("id"))
        pts = prim.get("pts") or []
        if len(pts) >= 2 and prim.get("id"):
            ends[prim.get("id")] = ((pts[0][0], pts[0][1]), (pts[-1][0], pts[-1][1]))
    every_line = {pid for ids in lines_by_hatch.values() for pid in ids if pid}

    # Candidate footprints: a straight wall and a plate are the space between their two faces,
    # a column is its box. A curved wall's band is an annulus sector, and a box round it would
    # claim fills that are in the atrium, so it is not a candidate and what falls there is
    # counted as unclaimed rather than guessed.
    candidates = []
    for element in list(walls) + list(plates):
        if element.get("kind") == "curved":
            continue
        left, right = element.get("face_left"), element.get("face_right")
        if not left or not right:
            continue
        candidates.append((element, [tuple(left[0]), tuple(left[1]),
                                     tuple(right[1]), tuple(right[0])]))
    for column in columns:
        centre, half_w = column.get("center"), (column.get("width") or 0.0) / 2.0
        half_d = (column.get("depth") or 0.0) / 2.0
        if not centre or half_w <= 0 or half_d <= 0:
            continue
        candidates.append((column, [(centre[0] - half_w, centre[1] - half_d),
                                    (centre[0] + half_w, centre[1] - half_d),
                                    (centre[0] + half_w, centre[1] + half_d),
                                    (centre[0] - half_w, centre[1] + half_d)]))

    def box(points):
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        return min(xs), min(ys), max(xs), max(ys)

    footprints = [(element, poly, _fill_area(poly), box(poly)) for element, poly in candidates]

    def holding(points):
        """The elements whose footprint holds every one of these points, innermost first."""
        found = []
        # The two lists are the same for every footprint, so they are built once: the loop runs
        # over 38,000 (line, element) pairs on 26-3 and rebuilding them inside it was 11.5 million
        # list iterations of the read's own time.
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        for element, poly, area, bounds in footprints:
            if max(xs) < bounds[0] or min(xs) > bounds[2]:
                continue
            if max(ys) < bounds[1] or min(ys) > bounds[3]:
                continue
            if all(_fill_inside(point, poly) for point in points):
                found.append((area, element))
        found.sort(key=lambda pair: pair[0])
        return [element for _area, element in found]

    def take(element, pid):
        # A hatch line is the fill's, not the wall's. It goes to the element's `hatch_prims` and
        # never into `prims`: `prims` is the element's own geometry, and a face measured over a
        # list that carries a fill's lines is a face that runs to the edge of the hatch. On 26-3
        # that is W020, whose face read 6,722.9 mm off hatch line P00284 (x 18,440 -> 19,022.9)
        # instead of 6,140 mm off the line the wall is drawn with. The fill still names the
        # element it fills; the element no longer carries the fill's lines.
        hatched = element.setdefault("hatch_prims", [])
        if pid not in hatched:
            hatched.append(pid)
        element["hatched"] = True

    # id -> one home. A line met twice keeps the first home and is counted as repeated, so a
    # line cannot be added to two elements' `prims` and counted twice.
    home = {}
    free_by_region = {}
    unclaimed_layers = defaultdict(int)
    for region in regions:
        loops = [[(p[0] * factor, p[1] * factor) for p in loop] for loop in (region.get("loops") or [])]
        loops = [loop for loop in loops if len(loop) >= 3]
        if not loops:
            continue
        ids = [pid for pid in lines_by_hatch.get(region.get("handle"), []) if pid]
        free = []
        for pid in ids:
            if pid in home:
                report["lines_repeated"] += 1
                continue
            segment = ends.get(pid)
            if segment is None:
                home[pid] = "unclaimed"
                continue
            both = holding(segment)
            if both:
                home[pid] = "placed:" + str(both[0].get("id"))
                take(both[0], pid)
                continue
            first, second = holding([segment[0]]), holding([segment[1]])
            if first and second and first[0].get("id") != second[0].get("id"):
                # The two ends are in two different elements: the line crosses a boundary and
                # describes neither of them. It is counted and given to nobody.
                home[pid] = "split"
                continue
            home[pid] = "free"
            free.append(pid)
        # The region's loops are in the file's own units; every other length in this plan is in
        # millimetres. A hatch region on 26-3 measured 70 for a plate 70 square metres wide,
        # because the scale was never applied here and 70 mm2 is below any plate.
        scale = drawing.meta.get("scale_mm") or 1.0
        scaled = [[[x * scale, y * scale] for x, y in loop] for loop in loops]
        boundary = max(scaled, key=_fill_area)
        area = _fill_area(boundary)
        if free and area >= FILL_SLAB_AREA:
            if "slab_area_from_loops_in_file_units" not in report:
                # The first plate that becomes a slab, measured both ways, so the factor is in the
                # log: nobody should have to trust a number that came out of a conversion they
                # cannot see. 0.5 in the file's units and 529,346 in mm is the same plate.
                report["slab_area_from_loops_in_file_units"] = round(
                    _fill_area(max(loops, key=_fill_area)), 1)
                report["slab_area_from_loops_in_mm"] = round(area, 1)
                report["unit_scale_applied"] = scale
            # A closed filled region whose lines are in no element: the plate itself, and its
            # fill is its own.
            # A slab is not a stair, and its id may not be one: the two counters both start
            # at 1, so one prefix for both drew two bodies under S001 on 26-3 - the stair
            # and the floor plate - and an id that names two things is a page and a table
            # that disagree. The stair keeps S; the slab is SL.
            slab = {"id": f"SL{len(slabs) + 1:03d}", "level": "L1", "kind": "slab",
                    "form": "hatch_fill", "layer": region.get("layer") or "",
                    "area": round(area, 1), "loops": loops,
                    "bbox": [round(v, 1) for v in box(boundary)],
                    "prims": [], "hatch_prims": [], "hatched": False,
                    "thickness": None, "certainty": "derived"}
            for pid in free:
                home[pid] = "fill:" + slab["id"]
                slab["prims"].append(pid)
                slab["hatch_prims"].append(pid)
            slab["hatched"] = bool(slab["hatch_prims"])
            slabs.append(slab)
            report["slabs"] += 1
        elif free:
            report["unclaimed_regions"] += 1
            unclaimed_layers[region.get("layer") or "(no layer)"] += 1
            for pid in free:
                home[pid] = "unclaimed"

    # Counted from the map, so the four numbers are a partition of the drawing's own count and
    # not four sums that can drift from it.
    for pid in every_line:
        if pid not in home:
            home[pid] = "no_region"
    report["lines"] = len(every_line)
    report["lines_in_element"] = sum(1 for w in home.values()
                                     if w.startswith("placed:") or w.startswith("fill:"))
    report["lines_in_placed_elements"] = sum(1 for w in home.values() if w.startswith("placed:"))
    report["lines_in_fill_elements"] = sum(1 for w in home.values() if w.startswith("fill:"))
    report["ambiguous_lines"] = sum(1 for w in home.values() if w == "split")
    report["unclaimed_lines"] = sum(1 for w in home.values() if w == "unclaimed")
    report["lines_without_region"] = sum(1 for w in home.values() if w == "no_region")
    report["ambiguous_regions"] = len({w for w in home.values() if w == "split"}) and \
        sum(1 for region in regions
            if any(home.get(pid) == "split" for pid in lines_by_hatch.get(region.get("handle"), [])))
    # The sheet's own fills. They are on the printed page, not in the building, and they are
    # counted so the file's total reconciles: 13,022 in the model + 56 on the sheet = 13,078.
    report["lines_on_sheet"] = ((getattr(drawing, "meta", {}) or {}).get("hatch") or {}).get(
        "lines_on_sheet") or 0
    report["unclaimed_by_layer"] = dict(sorted(unclaimed_layers.items(), key=lambda kv: -kv[1]))
    report["note"] = _fills_note(report)
    return report


def _fills_note(report):
    """The sentence the frame prints beside the fill count, written once, in Arabic.

    Three numbers, three meanings, and each says what it counted: a fill inside an element, a
    fill split between elements, and a fill that is not in an element at all. A single number
    would have to be wrong about two of them.
    """
    if not report.get("lines"):
        return ""
    return (f"{report['lines']:,} خط تظليل في المبنى (+{report['lines_on_sheet']:,} على الشيت): "
            f"{report['lines_in_element']:,} جوه عنصر "
            f"({report['lines_in_placed_elements']:,} في حيوط وأعمدة وبلاطات مرسومة + "
            f"{report['lines_in_fill_elements']:,} في {report['slabs']} بلاطة من التظليل نفسه)، "
            f"{report['ambiguous_lines']:,} في {report['ambiguous_regions']} منطقة مقسومة بين "
            f"عنصرين — مش منسوبة، و{report['unclaimed_lines']:,} في "
            f"{report['unclaimed_regions']} منطقة صغيرة مش عنصر")


def _merge(bodies, stats=None):
    """Collinear pieces that meet are one wall, whatever order the drawing lists them in.

    A wall drawn in three pieces with a junction in the middle arrives as three bodies whose
    ends touch; joining only neighbours in sorted order leaves the middle piece stranded and
    reports two walls where the drawing has one. So the merge is repeated against every body
    already kept, until nothing changes.
    """
    bodies = [dict(b) for b in bodies if b["b"] - b["a"] >= 1.0]
    changed = True
    while changed:
        changed = False
        kept = []
        for body in sorted(bodies, key=lambda b: (b["layer"], b["o"], b["off"], b["a"])):
            target = None
            for other in kept:
                if other["layer"] != body["layer"] or other["o"] != body["o"]:
                    continue
                if abs(other["off"] - body["off"]) > 15.0 or abs(other["t"] - body["t"]) > 15.0:
                    continue
                if (abs(other["b"] - body["a"]) <= 25.0) or (abs(other["a"] - body["b"]) <= 25.0):
                    target = other
                    break
            if target is None:
                kept.append(body)
                continue
            target["a"] = min(target["a"], body["a"])
            target["b"] = max(target["b"], body["b"])
            target["off"] = (target["off"] + body["off"]) / 2.0
            # The absorbed body's faces are this wall's faces now. Leaving them behind made a
            # merged wall's face span shorter than the wall itself (W026: 13,300 long, 8,400 of
            # faces) and left the primitives it was read from counted on no body at all.
            _span_before = target["b"] - target["a"]
            _body_length = body["b"] - body["a"]
            _a_before, _b_before = target["a"], target["b"]
            carried = list(body.get("faces") or ())
            target["faces"] = list(target.get("faces") or ()) + carried
            # What the merge took, counted as it takes it. A merge that reports only its result
            # cannot be told apart from one that dropped the piece it absorbed, and 408 faces
            # reach a wall here - the number has to be stated where it happens.
            if stats is not None:
                stats["pieces_absorbed"] = stats.get("pieces_absorbed", 0) + 1
                stats["faces_absorbed"] = stats.get("faces_absorbed", 0) + len(carried)
                # What the absorption cost in length, per piece. A merge that takes the span
                # between the two ends loses whatever the piece covered beyond that span, and
                # nothing on the page said so.
                _span_after = target["b"] - target["a"]
                stats.setdefault("absorbed", []).append({
                    "layer": body.get("layer"), "orientation": body.get("o"),
                    "offset": round(body.get("off", 0.0), 1),
                    "target_before_mm": [round(_a_before, 1), round(_b_before, 1)],
                    "target_after_mm": [round(target["a"], 1), round(target["b"], 1)],
                    "piece_mm": [round(body["a"], 1), round(body["b"], 1)],
                    "piece_length_mm": round(_body_length, 1),
                    "span_added_mm": round(_span_after - _span_before, 1),
                    "length_lost_mm": round(_body_length - (_span_after - _span_before), 1),
                    "prims": [(f.get("id"), f.get("handle")) for f in carried],
                })
                stats["length_lost_by_merge_mm"] = round(
                    stats.get("length_lost_by_merge_mm", 0.0)
                    + (_body_length - (_span_after - _span_before)), 1)
            changed = True
        bodies = kept
    # A body shorter than MIN_WALL stops being a wall here, and a filter that says nothing is
    # how seven short walls leave a drawing without anyone able to name them. Each one is kept
    # with the line it was drawn on and its length.
    _short = [b for b in bodies if b["b"] - b["a"] < MIN_WALL]
    if stats is not None and _short:
        stats["bodies_below_the_minimum"] = [
            {"layer": b.get("layer"), "orientation": b.get("o"), "offset": round(b.get("off", 0.0), 1),
             "from_mm": round(b["a"], 1), "to_mm": round(b["b"], 1),
             "length_mm": round(b["b"] - b["a"], 1),
             "prims": list(b.get("faces") or ())} for b in _short]
        stats["bodies_below_the_minimum_count"] = len(_short)
        stats["bodies_below_the_minimum_length_mm"] = round(sum(b["b"] - b["a"] for b in _short), 1)
        stats["min_wall_mm"] = MIN_WALL
    bodies = [b for b in bodies if b["b"] - b["a"] >= MIN_WALL]
    unique = []
    for body in bodies:
        twin = None
        for kept in unique:
            if kept["layer"] != body["layer"] or kept["o"] != body["o"]:
                continue
            if abs(kept["off"] - body["off"]) > 5.0 or abs(kept["t"] - body["t"]) > 5.0:
                continue
            overlap = min(kept["b"], body["b"]) - max(kept["a"], body["a"])
            if overlap > 0.9 * min(kept["b"] - kept["a"], body["b"] - body["a"]):
                twin = kept
                break
        if twin is None:
            unique.append(body)
        elif body["b"] - body["a"] > twin["b"] - twin["a"]:
            unique[unique.index(twin)] = body
            body.setdefault("twins", []).extend(twin.get("twins") or ())
            body.setdefault("twins", []).append(twin)
        else:
            twin.setdefault("twins", []).append(body)
        if stats is not None:
            # A twin is kept on the wall it repeats, not deleted: the faces it was read from are
            # still on it, and a reader that drops them silently cannot be told from one that
            # never saw them.
            stats["twins_marked"] = stats.get("twins_marked", 0) + 1
            stats["faces_on_twins"] = stats.get("faces_on_twins", 0) + len(body.get("faces") or ())
    return unique


def _drop_double_counted(bodies):
    """Two bodies in the same space are one wall read twice; the enclosing pair wins."""
    bodies.sort(key=lambda w: (-w["t"], -(w["b"] - w["a"])))
    kept = []
    for body in bodies:
        clash = False
        for other in kept:
            if other["layer"] != body["layer"] or other["o"] != body["o"]:
                continue
            lo1, hi1 = sorted((body["f1"], body["f2"]))
            lo2, hi2 = sorted((other["f1"], other["f2"]))
            overlap = min(hi1, hi2) - max(lo1, lo2)
            if overlap < 0.30 * min(hi1 - lo1, hi2 - lo2):
                continue
            span = min(body["b"], other["b"]) - max(body["a"], other["a"])
            if span > 0.5 * min(body["b"] - body["a"], other["b"] - other["a"]):
                clash = True
                break
        if not clash:
            kept.append(body)
    return kept


def _cap_length(segs, body, end):
    """Length of the segment that closes this body's end, or None when nothing closes it."""
    perpendicular = "V" if body["o"] == "H" else "H"
    lo, hi = sorted((body["f1"], body["f2"]))
    for seg in segs:
        if seg["o"] != perpendicular:
            continue
        if abs(seg["off"] - end) > 50.0:
            continue
        if seg["a"] <= lo + 50.0 and seg["b"] >= hi - 50.0:
            return seg["b"] - seg["a"]
    return None


def _cap_of(segs, body, end):
    """The segment that closes this body's end, or None when nothing closes it."""
    perpendicular = "V" if body["o"] == "H" else "H"
    lo, hi = sorted((body["f1"], body["f2"]))
    for seg in segs:
        if seg["o"] != perpendicular:
            continue
        if abs(seg["off"] - end) > 50.0:
            continue
        if seg["a"] <= lo + 50.0 and seg["b"] >= hi - 50.0:
            return seg
    return None


def _belongs_to_a_body(seg, bodies):
    """Is this cap the face of another body (a wall the body runs into)?"""
    for other in bodies:
        if other["o"] != seg["o"]:
            continue
        if abs(other["f1"] - seg["off"]) < 10.0 or abs(other["f2"] - seg["off"]) < 10.0:
            if other["a"] - 10.0 <= seg["b"] and seg["a"] <= other["b"] + 10.0:
                return True
    return False


def _collinear_neighbour(bodies, body, tol=60.0):
    for other in bodies:
        if other is body or other["o"] != body["o"] or other["layer"] != body["layer"]:
            continue
        if abs(other["off"] - body["off"]) < 10.0:
            if abs(other["a"] - body["b"]) < tol or abs(other["b"] - body["a"]) < tol:
                return True
    return False


def _crossed(segs, body, tol=60.0):
    perpendicular = "V" if body["o"] == "H" else "H"
    lo, hi = sorted((body["f1"], body["f2"]))
    for seg in segs:
        if seg["o"] != perpendicular:
            continue
        if not (body["a"] + tol < seg["off"] < body["b"] - tol):
            continue
        if seg["a"] - 20.0 <= lo and seg["b"] + 20.0 >= hi:
            return True
    return False


def _is_slab_edge(bodies, segs, body):
    """A floating pair on a concrete layer is a slab edge or a beam, not a wall.

    Three things have to be true together, and each one rules out a different false positive:
    nothing closes either end (so it is not a capped wall), no other body runs on from either
    end (so it is not a piece of a wall chain), and no perpendicular wall crosses it (so it is
    not a wall that other walls meet). What is left, at 400 mm or thinner, is the edge of a
    slab or a beam - Amr's rule: the raft and the footing are drawn as a plate, not a wall.
    """
    if "concrete" not in (body["layer"] or "").lower():
        return False
    if body["t"] > 400.0:
        return False
    # Either nothing closes the ends, or the ends are closed by the body's own short caps
    # (a step in a slab edge). A cap that is another body's face means a wall runs into it.
    for end in (body["a"], body["b"]):
        cap = _cap_of(segs, body, end)
        if cap is None:
            continue
        if (cap["b"] - cap["a"]) > max(1.2 * body["t"], 500.0):
            return False
        if _belongs_to_a_body(cap, bodies):
            return False
    if _collinear_neighbour(bodies, body) or _crossed(segs, body):
        return False
    return True


def _has_a_buildings_evidence(drawing) -> bool:
    """Whether the file itself says it is a building: twenty dimension primitives or more.

    The fixed thickness band is a guess, and a guess is only allowed where the drawing gives it
    something to be right about. example_r13 - a table drawn as slats - carries 9 dimension
    primitives and read 603 walls from the guess; 26-3 carries 5,316 and reads 187, 171 of them
    from the guess. Twenty separates the two measured cases.
    """
    return sum(1 for prim in drawing.prims
               if (drawing.layers.get(prim.get("layer")) or {}).get("role") == "dimension") >= 20


def _walls(segs, bands=None, allow_fallback=True, refused=None, duplicates=None, merge=None):
    if bands is None:
        bands = _bands_for(segs)
    bodies = _merge(_bodies(segs, bands, allow_fallback=allow_fallback, refused=refused),
                    stats=merge)
    walls, plates = [], []
    for body in bodies:
        if body["o"] == "H":
            start, end = (body["a"], body["off"]), (body["b"], body["off"])
        else:
            start, end = (body["off"], body["a"]), (body["off"], body["b"])
        # The axis and the two faces, named: a wall is a centreline with a thickness, and every
        # number that depends on it - where an opening sits, which room a face bounds - is
        # measured on one of the three. Leaving them to be derived is how a face gets used as an
        # axis and every opening ends up a metre off.
        if body["o"] == "H":
            axis = [[round(body["a"], 1), round(body["off"], 1)],
                    [round(body["b"], 1), round(body["off"], 1)]]
            face_left = [[round(body["a"], 1), round(body["f1"], 1)],
                         [round(body["b"], 1), round(body["f1"], 1)]]
            face_right = [[round(body["a"], 1), round(body["f2"], 1)],
                          [round(body["b"], 1), round(body["f2"], 1)]]
        else:
            axis = [[round(body["off"], 1), round(body["a"], 1)],
                    [round(body["off"], 1), round(body["b"], 1)]]
            face_left = [[round(body["f1"], 1), round(body["a"], 1)],
                         [round(body["f1"], 1), round(body["b"], 1)]]
            face_right = [[round(body["f2"], 1), round(body["a"], 1)],
                          [round(body["f2"], 1), round(body["b"], 1)]]
        entry = {
            "start": [round(start[0], 1), round(start[1], 1)],
            "end": [round(end[0], 1), round(end[1], 1)],
            "axis": axis,
            "face_left": face_left,
            "face_right": face_right,
            "thickness": body["t"],
            "length": round(body["b"] - body["a"], 1),
            "layer": body["layer"],
            # The primitives this wall was measured from, by id: a wall you cannot trace back
            # to the lines it came from is a number without a source. One primitive once: a
            # closed polyline supplies both faces of a wall, and listing its id twice made 20
            # walls of 26-3 claim two primitives where they had one.
            "prims": list(dict.fromkeys(face.get("id") for face in body.get("faces") or []
                                        if face.get("id"))),
            # The file's own handles for the two faces, as written in the DXF. A wall numbered
            # W001 by this reader is this reader's name for it; the handle is the drawing's, and
            # it is the only thing two readers of the same file can compare by name.
            "handles": [face.get("handle") for face in body.get("faces") or [] if face.get("handle")],
        }
        if _is_slab_edge(bodies, segs, body):
            entry["kind"] = "slab_edge"
            entry["id"] = f"P{len(plates) + 1:03d}"
            plates.append(entry)
        else:
            entry["form"] = "wall"
            entry["id"] = f"W{len(walls) + 1:03d}"
            walls.append(entry)
        if duplicates is not None and body.get("twins"):
            # The same wall read twice is one wall, and the second reading is a fact about the
            # file, not noise to be deleted: 26-3 draws each wall twice, and dropping the second
            # copy in silence made the drawing look as if it had been drawn once. It is named
            # here, pointing at the wall it repeats, and it is not counted in `walls`.
            for twin in body["twins"]:
                duplicates.append({
                    "duplicate_of": entry["id"],
                    "layer": twin["layer"],
                    "axis": twin["o"],
                    "offset": round(twin["off"], 1),
                    "start": round(twin["a"], 1),
                    "end": round(twin["b"], 1),
                    "thickness": round(twin["t"], 1),
                    "length": round(twin["b"] - twin["a"], 1),
                    "handles": [face.get("handle") for face in twin.get("faces") or []
                                if face.get("handle")],
                })
    return walls, plates, bodies


# ------------------------------------------------------------------ openings
def _cluster(prims, tol=CLUSTER):
    """Primitives grouped by proximity of their bounding boxes."""
    boxes = []
    for prim in prims:
        pts = prim.get("pts") or []
        centre = prim.get("center")
        if pts:
            xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
            boxes.append((prim, (min(xs), min(ys), max(xs), max(ys))))
        elif centre:
            r = prim.get("r") or 0.0
            boxes.append((prim, (centre[0] - r, centre[1] - r, centre[0] + r, centre[1] + r)))
    parent = list(range(len(boxes)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for i in range(len(boxes)):
        bi = boxes[i][1]
        for j in range(i + 1, len(boxes)):
            bj = boxes[j][1]
            if not (bi[2] < bj[0] - tol or bj[2] < bi[0] - tol
                    or bi[3] < bj[1] - tol or bj[3] < bi[1] - tol):
                union(i, j)
    groups = defaultdict(list)
    for i, (prim, box) in enumerate(boxes):
        groups[find(i)].append((prim, box))
    out = []
    for items in groups.values():
        xs = [b[0] for _, b in items] + [b[2] for _, b in items]
        ys = [b[1] for _, b in items] + [b[3] for _, b in items]
        out.append({"prims": [p for p, _ in items],
                    "bbox": (min(xs), min(ys), max(xs), max(ys))})
    return out


def _doors(drawing, door_layers):
    """A door is a leaf (a polyline of its own) or a leaf with its swing arc."""
    doors = []
    for prim in drawing.prims:
        if prim["layer"] not in door_layers:
            continue
        kind = prim["type"]
        if kind == "poly" and len(prim.get("pts") or []) >= 2:
            doors.append(prim)
        elif kind == "arc":
            doors.append(prim)
        elif kind == "insert":
            doors.append(prim)
    out = []
    for prim in doors:
        pts = prim.get("pts") or []
        if prim["type"] == "arc":
            centre = prim.get("center") or (0.0, 0.0)
            width = 2 * (prim.get("r") or 0.0)
            position = centre
        elif prim["type"] == "insert":
            position = pts[0] if pts else (0.0, 0.0)
            width = prim.get("width") or 0.0
        else:
            xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
            position = ((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0)
            width = max(max(xs) - min(xs), max(ys) - min(ys))
        out.append({"kind": "door", "id": prim.get("id"),
                    "center": [round(position[0], 1), round(position[1], 1)],
                    "width": round(width, 1), "layer": prim["layer"],
                    "symbol": prim["type"], "prims": [prim.get("id")],
                    "pts": [(round(x, 1), round(y, 1)) for x, y in pts] or [position]})
    return out



# ------------------------------------------------- openings drawn as arcs
#: A door leaf, in mm. Anything inside this band that is drawn as an arc of that radius is
#: a door swing whatever the layer is called: the layer vocabulary is a drawing office's
#: habit, and a plan in a language the table has not met yet carries the same swing arc.
_DOOR_RADIUS = (600.0, 1300.0)


def _circumcentre(a, b, c):
    ax, ay = a; bx, by = b; cx, cy = c
    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-9:
        return None
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay)
          + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx)
          + (cx * cx + cy * cy) * (bx - ax)) / d
    return (ux, uy)



def _point_to_segment(point, start, end):
    """How far a point is from a wall face: the distance to the segment, not to its centre."""
    px, py = point
    ax, ay = start
    bx, by = end
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    if length <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))

def _curtain_segments(drawing):
    """The lines of a facade assembly: steel, glass, aluminium, or a curtain-wall layer.

    A curtain wall is not a wall body. It is drawn as mullions, glazing and frame lines, and
    the reader's wall layers do not include them - so a window standing in a curtain wall has
    no body to be cut into, and a gap rule that only looks at masonry bodies counts it zero.
    """
    segs = []
    for prim in drawing.prims:
        role = (drawing.layers.get(prim.get("layer")) or {}).get("role")
        if role not in ("steel", "glass", "aluminium", "curtain"):
            continue
        pts = prim.get("pts") or []
        if len(pts) < 2:
            continue
        closed = prim.get("closed") and len(pts) > 2
        pairs = list(zip(pts, pts[1:])) + ([(pts[-1], pts[0])] if closed else [])
        for a, b in pairs:
            segs.append((tuple(a), tuple(b), prim.get("layer")))
    return segs


def _nearest_segment(point, segs):
    """The distance to the closest of these segments, and which layer carried it."""
    best, layer = None, None
    for a, b, name in segs:
        d = _point_to_segment(point, a, b)
        if best is None or d < best:
            best, layer = d, name
    return best, layer


def _doors_from_arcs(drawing, skip_layers, walls=()):
    """A door read from its swing arc: the hinge is the arc's centre, the leaf is its radius.

    A plan that draws its doors as lines and arcs - no door block anywhere - read as zero
    openings, zero rooms and a floor that was never closed, while the arcs that describe
    every one of those doors sat in the file unread. The opening is the radius the drafter
    swung the leaf through, and the arc's own two ends are the jambs it was hung between.

    Primitives on a layer the role table already calls a door or a window are left alone:
    they are read by name, and an arc read twice is one door counted as two.
    """
    out = []
    for prim in drawing.prims:
        if prim["layer"] in skip_layers:
            continue
        radius = prim.get("r") or 0.0
        if not (_DOOR_RADIUS[0] <= radius <= _DOOR_RADIUS[1]):
            continue
        pts = prim.get("pts") or []
        if prim["type"] not in ("arc", "poly") or len(pts) < 3:
            continue
        # A full circle is a column, a table or a tree, not a swing: its ends meet.
        span = math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1])
        if span < radius * 0.35:
            continue
        hinge = _circumcentre(pts[0], pts[len(pts) // 2], pts[-1]) or prim.get("center")
        if not hinge:
            continue
        # A swing hangs between two wall faces. Without that, a 900 mm arc is a tree, a
        # manhole cover, a table or a fan symbol - a city map carries thousands of them, and
        # read as doors they made 10,042 openings in a drawing with no walls at all.
        spans = [(tuple(w["start"]), tuple(w["end"])) for w in walls
                 if w.get("start") and w.get("end")]
        if not spans:
            continue
        if any(min(_point_to_segment(end, a, b) for a, b in spans) > 400.0
               for end in (tuple(pts[0]), tuple(pts[-1]))):
            continue
        out.append({"kind": "door", "id": prim.get("id"),
                    "center": [round(hinge[0], 1), round(hinge[1], 1)],
                    "width": round(radius, 1), "layer": prim["layer"],
                    "symbol": "door swing arc", "prims": [prim.get("id")], "pts": [tuple(pts[0]), tuple(pts[-1])],
                    "_prim": prim})
    return out



def _legend_items(openings, tol=25.0):
    """The schedule a plan draws beside itself: identical symbols stacked in a row.

    A sheet carries its window and door schedule next to the plan - the same symbol, the
    same width, one under the other at a pitch far smaller than the symbol itself. They are
    openings in the file and not one of them is a hole in a wall. Repetition alone is not
    the sign: a facade of identical windows is also a row of identical widths, evenly
    spaced - but a facade spaces its windows further apart than they are wide, and a
    schedule stacks them closer together than they are wide. That ratio is what is measured
    here, and nothing is taken out of the drawing to say it.
    """
    grouped = defaultdict(list)
    for opening in openings:
        if opening.get("host"):
            continue
        grouped[round((opening.get("width") or 0.0) / 10.0)].append(opening)
    legends = []
    for width_key, items in grouped.items():
        if len(items) < 3:
            continue
        width = width_key * 10.0
        for axis in (0, 1):
            buckets = defaultdict(list)
            for opening in items:
                buckets[round(opening["center"][axis] / tol) * tol].append(opening)
            for members in buckets.values():
                if len(members) < 3:
                    continue
                ordered = sorted(members, key=lambda o: o["center"][1 - axis])
                gaps = [b["center"][1 - axis] - a["center"][1 - axis]
                        for a, b in zip(ordered, ordered[1:])]
                if min(gaps) <= 0:
                    continue
                # Evenly spaced, and stacked closer together than one symbol is wide.
                if max(gaps) - min(gaps) > tol:
                    continue
                if sum(gaps) / len(gaps) >= width * 0.5:
                    continue
                legends.extend(ordered)
    seen, unique = set(), []
    for opening in legends:
        if id(opening) in seen:
            continue
        seen.add(id(opening))
        unique.append(opening)
    return unique


def _windows(drawing, window_layers):
    """A window, read from the shape the file actually draws.

    Two drawings from the same office do not draw a window the same way: one writes a pair of
    jamb ticks, another draws each sash as a closed polyline with its swing arc. A rule that
    knows only the ticks reads the second drawing as zero windows while 128 primitives on the
    window layer say otherwise, which is what 26-3 did: 128 primitives and 0 windows.

    So the shapes are grouped first: every primitive on a window layer belongs to one symbol by
    its own extent. Then two symbols of the same size standing one beside the other are one
    window with two sashes - measured on 26-3, 64 symbols paired into 32 windows, every pair
    identical in width and height to the millimetre, 1,400 mm apart against a 700 mm sash.
    A symbol with no such partner is one window on its own.
    """
    prims = [prim for prim in drawing.prims
             if prim["layer"] in window_layers and len(prim.get("pts") or []) >= 2]
    symbols = []
    for prim in prims:
        points = prim["pts"]
        xs = [point[0] for point in points]
        ys = [point[1] for point in points]
        box = [min(xs), min(ys), max(xs), max(ys)]
        for symbol in symbols:
            other = symbol["box"]
            if not (box[2] < other[0] - WINDOW_TOUCH or box[0] > other[2] + WINDOW_TOUCH
                    or box[3] < other[1] - WINDOW_TOUCH or box[1] > other[3] + WINDOW_TOUCH):
                other[0] = min(other[0], box[0]); other[1] = min(other[1], box[1])
                other[2] = max(other[2], box[2]); other[3] = max(other[3], box[3])
                symbol["prims"].append(prim.get("id"))
                break
        else:
            symbols.append({"box": box, "prims": [prim.get("id")], "layer": prim["layer"]})
    if not symbols:
        return []

    def size(symbol):
        return (round(symbol["box"][2] - symbol["box"][0], 1),
                round(symbol["box"][3] - symbol["box"][1], 1))

    def centre(symbol):
        return ((symbol["box"][0] + symbol["box"][2]) / 2.0,
                (symbol["box"][1] + symbol["box"][3]) / 2.0)

    # A sash's partner is the symbol of its own size that stands nearest to it, and the pairing
    # is mutual: two sashes that each name the other are one window. A symbol whose nearest
    # same-size neighbour names something else is a window on its own, and stays one.
    nearest = {}
    for index, symbol in enumerate(symbols):
        mine = size(symbol)
        best = None
        for other_index, other in enumerate(symbols):
            if other_index == index or size(other) != mine:
                continue
            distance = math.hypot(centre(symbol)[0] - centre(other)[0],
                                  centre(symbol)[1] - centre(other)[1])
            # The bound is a sanity limit, not the rule: two sashes of one window stand in the
            # same opening, and a symbol on the other side of the plan is not that symbol's
            # partner however equal its size. What decides the pair is identical size and a
            # mutual nearest neighbour; the distance only keeps a pairing from reaching across
            # the building.
            if distance <= WINDOW_PAIR_REACH * max(mine) and (best is None or distance < best[0]):
                best = (distance, other_index)
        if best:
            nearest[index] = best[1]
    windows, used = [], set()
    for index, symbol in enumerate(symbols):
        if index in used:
            continue
        partner = nearest.get(index)
        if partner is not None and partner not in used and nearest.get(partner) == index:
            used |= {index, partner}
            both = [symbol["box"], symbols[partner]["box"]]
            box = [min(b[0] for b in both), min(b[1] for b in both),
                   max(b[2] for b in both), max(b[3] for b in both)]
            prims_of = symbol["prims"] + symbols[partner]["prims"]
            form = "two sashes"
        else:
            used.add(index)
            box = symbol["box"]
            prims_of = symbol["prims"]
            form = "one sash"
        windows.append({
            "kind": "window",
            "id": "W:" + ",".join(str(name) for name in prims_of),
            "center": [round((box[0] + box[2]) / 2.0, 1), round((box[1] + box[3]) / 2.0, 1)],
            "width": round(max(box[2] - box[0], box[3] - box[1]), 1),
            "layer": symbol["layer"],
            "symbol": form,
            "prims": prims_of,
            # The four corners of the window's own extent: the placement rule measures the
            # distance to a wall from these, so a window is not missed because its centre sits
            # in the wall's thickness while its frame does not.
            "pts": [[box[0], box[1]], [box[2], box[1]], [box[2], box[3]], [box[0], box[3]]],
        })
    return windows


def _columns(drawing, column_layers):
    """Every column, whether it is drawn as a block or as its own outline.

    A column is a block in most drawings, and a closed polyline on a column layer in others -
    and a reader that only knew the block counted the second kind as nothing at all while the
    ledger called it a column block, so the page said "0 columns" and "everything read" at the
    same time. Both shapes are read, and a block and its own outline at the same centre are
    one column, not two.
    """
    columns, seen = [], set()

    def add(center, width, depth, block, layer, prim_id=None):
        key = (round(center[0] / 5.0), round(center[1] / 5.0))
        if key in seen:
            return
        seen.add(key)
        columns.append({"center": [round(center[0], 1), round(center[1], 1)],
                        "width": round(width, 1), "depth": round(depth, 1),
                        "block": block, "layer": layer,
                        "prims": [prim_id] if prim_id else []})

    for prim in drawing.prims:
        on_column_layer = prim["layer"] in column_layers
        if prim["type"] == "insert":
            by_name = bool(_COLUMN_BLOCK.search(prim.get("name") or ""))
            if not (on_column_layer or by_name):
                continue
            pts = prim.get("pts") or [(0.0, 0.0)]
            add(pts[0], prim.get("width") or 0.0, prim.get("depth") or 0.0,
                prim.get("name") or "", prim["layer"], prim.get("id"))
            continue
        if not on_column_layer or not prim.get("closed"):
            continue
        pts = prim.get("pts") or []
        if len(pts) < 3:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        width, depth = max(xs) - min(xs), max(ys) - min(ys)
        if width <= 0 or depth <= 0:
            continue
        add(((max(xs) + min(xs)) / 2.0, (max(ys) + min(ys)) / 2.0), width, depth,
            prim.get("name") or "", prim["layer"], prim.get("id"))
    return columns


def _stairs(drawing, stair_layers):
    """A stair is a flight: a run of parallel treads. One tread line is not a stair."""
    prims = [p for p in drawing.prims if p["layer"] in stair_layers]
    flights = []
    for group in _cluster(prims):
        treads = 0
        for prim in group["prims"]:
            pts = prim.get("pts") or []
            if prim["type"] in ("line", "poly") and len(pts) >= 2:
                (x1, y1), (x2, y2) = pts[0], pts[-1]
                if abs(y1 - y2) <= TOL or abs(x1 - x2) <= TOL:
                    treads += 1
        if treads >= 6:
            x0, y0, x1, y1 = group["bbox"]
            flights.append({"bbox": [round(v, 1) for v in group["bbox"]],
                            "width": round(min(x1 - x0, y1 - y0), 1),
                            "length": round(max(x1 - x0, y1 - y0), 1),
                            "treads": treads,
                            "prims": [p.get("id") for p in group["prims"] if p.get("id")]})
    return flights


# ------------------------------------------------------------------ curved walls
def _curved(drawing, wall_layers):
    # Every arc is counted, whatever layer it is on, and the layer is recorded rather than used
    # as a filter. Filtering first cut four arcs off WC01: a concrete wall's arcs sat on
    # a_bu_concrete_e as well as a_bu_concrete_s, and the filter kept the four on the cut layer
    # and dropped the four that fill its gaps, leaving 212.7 of 360 degrees and a 147 degree hole
    # that was not in the drawing. A ring is a wall when one of its layers is a wall layer; the
    # rest are its continuation and are named in `layers`.
    rings = defaultdict(lambda: {"arcs": 0, "layer": None, "layers": set()})
    for prim in drawing.prims:
        if prim["type"] not in ("arc", "circle") and not prim.get("arc"):
            continue
        centre = prim.get("center") or (0.0, 0.0)
        key = (round(centre[0] / 10.0), round(centre[1] / 10.0), round((prim.get("r") or 0.0) / 10.0))
        rings[key]["arcs"] += 1
        rings[key]["layers"].add(prim["layer"])
        if prim["layer"] in wall_layers or rings[key]["layer"] is None:
            rings[key]["layer"] = prim["layer"]
        rings[key]["centre"] = centre
        rings[key]["r"] = prim.get("r")
        # The arc's own ends give the wall its extent. Without them a curved wall had a radius
        # and no length, and a renderer given a centre at the origin and no ends drew a cylinder
        # across the frame. The angles are read from the points the arc was drawn with, about the
        # centre it was drawn around.
        points = prim.get("pts") or []
        if len(points) >= 2:
            angles = [math.atan2(q[1] - centre[1], q[0] - centre[0]) for q in points]
            span = 0.0
            for first, second in zip(angles, angles[1:]):
                delta = second - first
                while delta > math.pi:
                    delta -= 2 * math.pi
                while delta < -math.pi:
                    delta += 2 * math.pi
                span += abs(delta)
            rings[key].setdefault("spans", []).append((angles[0], angles[-1], span))
            rings[key].setdefault("first_point", points[0])
            rings[key]["last_point"] = points[-1]
    out = []
    rings_off_walls = []
    for key, ring in rings.items():
        if ring["arcs"] < 2:
            continue
        if not (ring["layers"] & set(wall_layers)):
            # A ring on no wall layer is a circle in the drawing, not a wall: it is counted apart
            # so the exclusion is a number and not a silence.
            rings_off_walls.append(key)
            continue
        entry = {"center": [round(ring["centre"][0], 1), round(ring["centre"][1], 1)],
                 "radius": round(ring["r"], 1), "arcs": ring["arcs"], "layer": ring["layer"],
                 "layers": sorted(ring["layers"])}
        spans = ring.get("spans") or []
        if spans:
            # A ring drawn as four arcs is four segments, not one: WC01 on 26-3 is 4 arcs of
            # 53.2 degrees each, covering 212.8 of 360. Taking the longest as "the" arc described
            # one segment and called it the wall.
            unique = sorted({(round(first, 4), round(last, 4), round(span, 4))
                             for first, last, span in spans})
            total = sum(span for _first, _last, span in unique)
            entry["segments"] = [{"start_angle": first, "end_angle": last,
                                  "sweep_deg": round(math.degrees(span), 1)}
                                 for first, last, span in unique]
            entry["sweep_deg"] = round(math.degrees(total), 1)
            if total >= math.radians(350.0):
                entry["extent"] = "closed_ring"
                entry["extent_reason"] = None
            else:
                entry["extent"] = f"{len(unique)} arcs"
                entry["extent_reason"] = (
                    f"the wall is {len(unique)} separate arcs covering "
                    f"{round(math.degrees(total), 1)} of 360 degrees, so it has no single start "
                    f"and end; each segment's ends are in `segments`")
            entry["start_angle"] = unique[0][0]
            entry["end_angle"] = unique[0][1]
        else:
            entry["extent"] = None
            entry["extent_reason"] = ("the arcs carry no points, so the wall's extent cannot be "
                                      "measured; the radius is known and the ends are not")
        out.append(entry)
    return _merge_curved_faces(out)


def _merge_curved_faces(rings):
    """Two rings of one centre are the two faces of one circular wall, not two walls.

    A circular wall is drawn as an inner ring and an outer ring: same centre, same layer, the
    same arcs, and radii that differ by the wall's own thickness. Counted apart it says the
    building has two curved walls where it has one - 26-3 read 185 straight + 2 curved = 187,
    which matched the drawing's own reading of 187 while both were counting faces. The merge is
    written into the entry rather than done quietly: a merge nobody can see is a number nobody
    can check.
    """
    by_centre = defaultdict(list)
    for ring in rings:
        by_centre[(tuple(ring["center"]), ring["layer"], ring["arcs"])].append(ring)
    walls = []
    for _key, group in sorted(by_centre.items(), key=lambda item: str(item[0])):
        group.sort(key=lambda ring: ring["radius"])
        index = 0
        while index < len(group):
            first = group[index]
            second = group[index + 1] if index + 1 < len(group) else None
            if second is not None and 0 < second["radius"] - first["radius"] <= CURVED_MAX_THICKNESS:
                thickness = round(second["radius"] - first["radius"], 1)
                walls.append({
                    "center": first["center"],
                    "radius": round((first["radius"] + second["radius"]) / 2.0, 1),
                    "r_inner": first["radius"], "r_outer": second["radius"],
                    "thickness": thickness, "arcs": first["arcs"], "layer": first["layer"],
                    "layers": sorted(set(first.get("layers") or [])
                                     | set(second.get("layers") or [])),
                    "faces": 2,
                    # The extent belongs to the wall, not to one of its two faces: it travels
                    # through the merge, or the merged wall is a radius with no ends again.
                    "extent": first.get("extent"),
                    "extent_reason": first.get("extent_reason"),
                    "sweep_deg": first.get("sweep_deg"),
                    "segments": first.get("segments"),
                    "start_angle": first.get("start_angle"),
                    "end_angle": first.get("end_angle"),
                    "merged": (f"r{first['radius']} + r{second['radius']} -> one wall, "
                               f"thickness {thickness}"),
                })
                index += 2
            else:
                walls.append({**first, "faces": 1})
                index += 1
    for number, wall in enumerate(walls, start=1):
        wall["id"] = f"WC{number:02d}"
        # A curved wall's ends and length, from the arc it was drawn with: the start and end sit
        # on the wall's own axis circle, and the length is the radius times the sweep. A closed
        # ring has no ends, and it says so instead of leaving three nulls with no reason.
        centre = wall.get("center") or [0.0, 0.0]
        radius = wall.get("radius")
        sweep_deg = wall.get("sweep_deg")
        if radius and sweep_deg is not None:
            segments = wall.get("segments") or []
            if len(segments) > 1:
                centre_xy = (centre[0], centre[1])
                for segment in segments:
                    a0 = segment["start_angle"]; a1 = segment["end_angle"]
                    segment["start"] = [round(centre_xy[0] + radius * math.cos(a0), 1),
                                        round(centre_xy[1] + radius * math.sin(a0), 1)]
                    segment["end"] = [round(centre_xy[0] + radius * math.cos(a1), 1),
                                      round(centre_xy[1] + radius * math.sin(a1), 1)]
                    segment["length_mm"] = round(radius * math.radians(segment["sweep_deg"]), 1)
                wall["length"] = round(sum(s["length_mm"] for s in segments), 1)
                wall["start"] = wall["end"] = None
            elif wall.get("extent") == "closed_ring":
                wall["start"] = wall["end"] = [round(centre[0] + radius, 1), round(centre[1], 1)]
                wall["length"] = round(2 * math.pi * radius, 1)
                wall["extent_reason"] = "a closed ring: it has no ends, and its length is the circle"
            else:
                a0 = wall.get("start_angle") or 0.0
                a1 = wall.get("end_angle") or 0.0
                wall["start"] = [round(centre[0] + radius * math.cos(a0), 1),
                                 round(centre[1] + radius * math.sin(a0), 1)]
                wall["end"] = [round(centre[0] + radius * math.cos(a1), 1),
                               round(centre[1] + radius * math.sin(a1), 1)]
                wall["length"] = round(radius * math.radians(sweep_deg), 1)
                wall["extent_reason"] = None
        else:
            wall["start"] = wall["end"] = wall["length"] = None
            wall.setdefault("extent_reason",
                            "the arc's angles were not read, so the ends and the length are "
                            "unknown; the radius and the centre are measured")
    return walls


# ------------------------------------------------------------------ rooms, grid, labels
def _facade_lines(segs, gap=200.0):
    """The facade's own lines, each offset joined into the runs it is drawn in.

    A curtain wall is drawn as a chain of abutting segments per line - 217 pieces along one
    offset on 26-3 - so a single piece says nothing about how long the surface is. The pieces
    are joined first, and the stack is read from the joined lines.
    """
    runs = []
    grouped = defaultdict(list)
    for s in segs:
        grouped[(s["o"], round(s["off"], 1))].append(s)
    for (o, off), group in grouped.items():
        group.sort(key=lambda s: s["a"])
        current = None
        for s in group:
            if current is not None and s["a"] - current["b"] <= gap:
                current["b"] = max(current["b"], s["b"])
                if s["prim"].get("id"):
                    current["prims"].add(s["prim"]["id"])
                current["layers"].add(s["layer"])
            else:
                if current is not None:
                    runs.append(current)
                current = {"o": o, "off": off, "a": s["a"], "b": s["b"],
                           "prims": {s["prim"]["id"]} if s["prim"].get("id") else set(),
                           "layers": {s["layer"]}}
        if current is not None:
            runs.append(current)
    return runs


def _stack_surfaces(runs, centre, form, min_length, max_length=None):
    """One surface per stack of parallel runs, over the runs that qualify for this kind.

    The stack is the surface: the line furthest out is its face, the depth of the stack is its
    thickness, and the span its own long lines share is its length. Two kinds are read this way
    and they are never mixed, because they are not the same thing: the envelope runs the length
    of the building, and a window assembly is a stack two metres long standing in it.
    """
    picked = [r for r in runs
              if (r["b"] - r["a"]) >= min_length
              and (max_length is None or (r["b"] - r["a"]) < max_length)]
    out = []
    for o in ("H", "V"):
        side = sorted((r for r in picked if r["o"] == o), key=lambda r: r["off"])
        stacks = []
        for r in side:
            if stacks and r["off"] - stacks[-1]["lo"] <= FACADE_STACK \
                    and r["a"] <= stacks[-1]["hi_run"] and r["b"] >= stacks[-1]["lo_run"]:
                stack = stacks[-1]
                stack["runs"].append(r)
                stack["hi"] = max(stack["hi"], r["off"])
                stack["lo_run"] = min(stack["lo_run"], r["a"])
                stack["hi_run"] = max(stack["hi_run"], r["b"])
            else:
                stacks.append({"lo": r["off"], "hi": r["off"], "lo_run": r["a"],
                               "hi_run": r["b"], "runs": [r]})
        for stack in stacks:
            longest_per_offset = {}
            for r in stack["runs"]:
                best = longest_per_offset.get(r["off"])
                if best is None or (r["b"] - r["a"]) > (best["b"] - best["a"]):
                    longest_per_offset[r["off"]] = r
            lines = list(longest_per_offset.values())
            offs = sorted(longest_per_offset)
            if len(offs) < 2 or offs[-1] - offs[0] < FACADE_MIN_DEPTH:
                continue
            span = max(r["b"] - r["a"] for r in lines)
            main = [r for r in lines if (r["b"] - r["a"]) >= 0.5 * span]
            run_a = max(r["a"] for r in main)
            run_b = min(r["b"] for r in main)
            if run_b - run_a < FACADE_MIN_RUN:
                continue
            covering = [r for r in lines if r["a"] <= run_a + 1e-6 and r["b"] >= run_b - 1e-6]
            face_offsets = sorted({r["off"] for r in covering})
            if len(face_offsets) < 2 or face_offsets[-1] - face_offsets[0] < FACADE_MIN_DEPTH:
                continue
            # The outside face: furthest from the building's centre line, and where two lines
            # are equally far - one stack on its own page - the higher number, so the same
            # drawing always gives the same face.
            face = max(face_offsets, key=lambda v: (abs(v - centre[o]), v))
            out.append({"o": o, "face": face, "form": form,
                        "depth": face_offsets[-1] - face_offsets[0],
                        "a": run_a, "b": run_b,
                        "prims": sorted({p for r in covering for p in r["prims"]}),
                        "layers": sorted({l for r in covering for l in r["layers"]})})
    return out


def _facades(drawing, curtain_layers):
    """The building's skin, as surfaces: the envelope, and the assemblies standing in it.

    A curtain wall is not a wall body: it is drawn as a stack - glazing, mullion, steel,
    insulation, facing - five parallel lines a few tens of millimetres apart, each of them a
    chain of abutting pieces. Pairing faces the way a masonry wall is paired turns one stack
    into ten overlapping panes: 3,944 curtain primitives on 26-3 became 1,028 panels and
    1,250 m of facade, where the building has one skin.

    Two kinds are read, and the difference matters because a count that mixes them says
    "thirteen sides" about a building with four:
    * the envelope - stacks whose lines run the length of the building, which is what closes
      the building and what the floor plate follows;
    * the detail stacks - a window assembly two metres long standing in a wall, which is glass
      and mullions and is not a side of anything.
    Nothing is capped: every stack that yields a run is a surface, and every surface names the
    primitives it was measured from.
    """
    if not curtain_layers:
        return []
    segs = _segments(drawing, curtain_layers)
    if not segs:
        return []
    runs = _facade_lines(segs)
    if not runs:
        return []
    longest = max(r["b"] - r["a"] for r in runs)
    # The building's own centre line, so "furthest out" means the outside of the building
    # rather than the higher of two numbers.
    centre = {}
    for o in ("H", "V"):
        offs = sorted(r["off"] for r in runs if r["o"] == o)
        centre[o] = offs[len(offs) // 2] if offs else 0.0
    envelope_min = max(FACADE_MIN_RUN, 0.2 * longest)
    panels = _stack_surfaces(runs, centre, "curtain_wall", envelope_min)
    panels += _stack_surfaces(runs, centre, "facade_detail", FACADE_MIN_RUN, envelope_min)
    out = []
    for index, p in enumerate(panels, start=1):
        if p["o"] == "H":
            start, end = (p["a"], p["face"]), (p["b"], p["face"])
        else:
            start, end = (p["face"], p["a"]), (p["face"], p["b"])
        out.append({
            "id": f"FA{index:03d}",
            "start": [round(start[0], 1), round(start[1], 1)],
            "end": [round(end[0], 1), round(end[1], 1)],
            "thickness": round(p["depth"], 1),
            "length": round(p["b"] - p["a"], 1),
            "layer": p["layers"][0] if p["layers"] else "",
            "layers": p["layers"],
            "prims": p["prims"],
            "form": p["form"],
            "certainty": "observed",
        })
    return out


# An opening's rung, in the words of the ladder, from the word the reading used. One table, so the
# payload and the count cannot say two things about one opening: the payload wrote "observed" as a
# constant while the count said 26 of 109 openings on 26-3 were derived.
_OPENING_RUNG = {"measured": "observed", "observed": "observed", "derived": "derived",
                 "inferred": "inferred", "assumed": "assumed", "approved": "approved"}


def opening_rung(opening: dict) -> str:
    """The ladder rung for an opening, from the word its reading set."""
    return _OPENING_RUNG.get(opening.get("certainty") or "", "derived")


def _wall_rungs(walls) -> dict:
    """Walls by rung. A wall exists because two faces were paired, not because the file says
    "wall", so an unmarked wall is derived; a wall whose thickness the drawing does not settle is
    assumed, and counting it derived would report a reading it does not have."""
    out = {}
    for wall in walls:
        rung = "assumed" if wall.get("certainty") == "assumed" else "derived"
        out[rung] = out.get(rung, 0) + 1
    return out

def _rooms(segs, min_area=1.0e6, bodies=()):
    """Closed regions bounded by wall faces, with their area in mm².

    A wall drawn as a closed rectangle - two faces and two end caps - polygonizes into a closed
    region too, and calling that a room names the wall a room: seven walls came back as seven
    rooms whose areas were the walls' own areas. A face that is a wall body's own rectangle is
    the wall, not a space inside it.
    """
    try:
        from shapely.geometry import LineString
        from shapely.ops import polygonize, unary_union
    except Exception as exc:  # shapely missing: say so, do not answer zero rooms
        _rooms.error = f"rooms were not counted: {type(exc).__name__} ({exc})"
        return []
    lines = [LineString([(s["a"], s["off"]), (s["b"], s["off"])]) if s["o"] == "H"
             else LineString([(s["off"], s["a"]), (s["off"], s["b"])]) for s in segs]
    if not lines:
        return []
    faces = list(polygonize(unary_union(lines)))
    # Every wall body's own rectangle, so a closed wall is never mistaken for a room.
    # A wall body is a rectangle: its area and its two dimensions together are the test. The
    # edges alone missed three of them - a region whose area equals a wall's but whose faces
    # sit a few millimetres off is that wall, not a room.
    wall_boxes = []
    for body in bodies:
        lo, hi = sorted((body["f1"], body["f2"]))
        length = body["b"] - body["a"]
        thickness = hi - lo
        if body["o"] == "H":
            box = (body["a"], lo, body["b"], hi)
        else:
            box = (lo, body["a"], hi, body["b"])
        wall_boxes.append({"box": box, "area": length * thickness,
                           "length": length, "thickness": thickness})
    rooms = []
    wall_strips = 0
    for face in faces:
        if face.area < min_area:
            continue
        x0, y0, x1, y1 = face.bounds
        width, height = x1 - x0, y1 - y0
        long_side, short_side = max(width, height), min(width, height)
        if any(abs(face.area - box["area"]) <= 0.01 * max(box["area"], 1.0)
               and abs(long_side - max(box["length"], box["thickness"])) <= 10.0
               and abs(short_side - min(box["length"], box["thickness"])) <= 10.0
               for box in wall_boxes):
            wall_strips += 1
            continue
        # A space 600 mm across is not a room, it is a wall: the strip between two faces of a
        # wall whose body was never paired still closes into a region, and its area is the
        # wall's area. No room is thinner than the thickest wall.
        if min(x1 - x0, y1 - y0) <= T_MAX:
            wall_strips += 1
            continue
        x0, y0, x1, y1 = face.bounds
        # A room with no boundary is a room a page can only draw as a rectangle, and a room with
        # no id is one nothing can point at: the page selects it and the model cannot say which
        # room was selected. Both travel with the room itself.
        boundary = [[round(x, 1), round(y, 1)] for x, y in face.exterior.coords]
        rooms.append({"area_m2": round(face.area / 1.0e6, 2), "source": "wall_closure",
                      "certainty": "derived",
                      "bbox": [round(v, 1) for v in face.bounds],
                      "centroid": [round(face.centroid.x, 1), round(face.centroid.y, 1)],
                      "boundary": boundary})
    _rooms.wall_strips = wall_strips
    rooms.sort(key=lambda r: -r.get("area_m2") or 0.0)
    # A space whose centre is outside every wall the drawing has is not a room the drawing
    # states: it is a loop closed between walls that never met, and calling it `derived` claims
    # a reading the geometry does not support. It is kept and named `suspect`, with the envelope
    # it fell outside, so a page can draw it as a question instead of as a room.
    if wall_boxes:
        xs = [box["box"][0] for box in wall_boxes] + [box["box"][2] for box in wall_boxes]
        ys = [box["box"][1] for box in wall_boxes] + [box["box"][3] for box in wall_boxes]
        envelope = (min(xs), min(ys), max(xs), max(ys))
        for room in rooms:
            cx, cy = room.get("centroid") or (None, None)
            if cx is None:
                continue
            if not (envelope[0] <= cx <= envelope[2] and envelope[1] <= cy <= envelope[3]):
                room["certainty"] = "suspect"
                room["suspect_reason"] = (
                    f"the centre ({cx}, {cy}) is outside the envelope the walls span "
                    f"({envelope[0]}, {envelope[1]}) to ({envelope[2]}, {envelope[3]})")
    return rooms


def _floor_rooms(drawing, floor_layers, min_area=1.0e6) -> list:
    """Rooms from the floors the drawing draws: a closed floor boundary is the space itself.

    A room closed out of the walls around it is derived, and it is right only when the walls
    close. A floor is drawn as the space it covers, so its area is measured rather than
    inferred - and a drawing that has floors and no closed wall loop had no rooms at all until
    they were read from here.
    """
    rooms = []
    for prim in drawing.prims:
        if prim["layer"] not in floor_layers or prim["type"] != "poly" or not prim.get("closed"):
            continue
        pts = prim.get("pts") or []
        if len(pts) < 3:
            continue
        area = 0.0
        for index, (x1, y1) in enumerate(pts):
            x2, y2 = pts[(index + 1) % len(pts)]
            area += x1 * y2 - x2 * y1
        area = abs(area) / 2.0
        if area < min_area:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        rooms.append({"area_m2": round(area / 1.0e6, 2),
                      "bbox": [round(min(xs), 1), round(min(ys), 1),
                               round(max(xs), 1), round(max(ys), 1)],
                      "centroid": [round(sum(xs) / len(xs), 1), round(sum(ys) / len(ys), 1)],
                      "boundary": [[round(x, 1), round(y, 1)] for x, y in pts],
                      "source": "floor_boundary", "certainty": "measured",
                      "prim": prim.get("id")})
    return rooms


def _grid(drawing, axis_layers):
    """The grid, and every axis primitive that did not become a line of it.

    An axis drawn with its bubble tail is one polyline with a bend in it - 16 of them on 26-3 -
    and reading only its first and last point dropped them in silence: 264 axis polylines in
    the file, 248 lines reported, and nothing saying where the other 16 went. Each axis prim
    now becomes the line of its longest axis-aligned run, the rest of the run is counted as a
    tail, and a prim that cannot be a line is named with the reason.
    """
    lines, bent, skipped = [], [], []
    for prim in drawing.prims:
        if prim["layer"] not in axis_layers:
            continue
        if prim["type"] not in ("line", "poly"):
            # An axis bubble or its block is on the axis layer and is not a line of the grid.
            # Counted with its type, so the axis layer adds up.
            skipped.append({"id": prim.get("id"), "layer": prim["layer"],
                            "reason": "not_linework", "type": prim["type"],
                            "space": prim.get("space") or "model"})
            continue
        pts = prim.get("pts") or []
        if len(pts) < 2:
            skipped.append({"id": prim.get("id"), "layer": prim["layer"],
                            "reason": "one_point", "space": prim.get("space") or "model"})
            continue
        runs = []
        for a, b in zip(pts, pts[1:]):
            if abs(a[1] - b[1]) <= TOL or abs(a[0] - b[0]) <= TOL:
                length = abs(a[0] - b[0]) + abs(a[1] - b[1])
                if length > TOL:
                    runs.append((length, a, b))
        if not runs:
            skipped.append({"id": prim.get("id"), "layer": prim["layer"],
                            "reason": "no_axis_aligned_run", "space": prim.get("space") or "model"})
            continue
        runs.sort(key=lambda run: -run[0])
        length, (x1, y1), (x2, y2) = runs[0]
        horizontal = abs(y1 - y2) <= TOL
        entry = {"o": "H" if horizontal else "V",
                 "off": round(y1 if horizontal else x1, 1),
                 "a": round(min(x1, x2) if horizontal else min(y1, y2), 1),
                 "b": round(max(x1, x2) if horizontal else max(y1, y2), 1),
                 "layer": prim["layer"],
                 # Which primitive this line came from: a count nothing can point at is a
                 # number nobody can check.
                 "prims": [prim.get("id")],
                 "space": prim.get("space") or "model"}
        if len(runs) > 1:
            entry["tail_segments"] = len(runs) - 1
        lines.append(entry)
        if len(pts) > 2:
            bent.append({"id": prim.get("id"), "layer": prim["layer"], "points": len(pts),
                         "space": prim.get("space") or "model",
                         "tail_segments": len(runs) - 1})
    _grid.bent = bent
    _grid.skipped = skipped
    return lines



def _axis_on_paper(drawing, axis_layers) -> int:
    """Axis linework on the printed sheet, which the model never sees."""
    count = 0
    for prim in getattr(drawing, "sheet_prims", ()) or ():
        if prim.get("layer") in axis_layers and prim.get("type") in ("line", "poly"):
            pts = prim.get("pts") or []
            if len(pts) >= 2:
                count += 1
    return count


def _labels(drawing, text_layers, limit=400):
    out = []
    for prim in drawing.prims:
        if prim["layer"] not in text_layers or prim["type"] != "text":
            continue
        text = (prim.get("text") or "").strip()
        if not text:
            continue
        pts = prim.get("pts") or [(0.0, 0.0)]
        out.append({"text": text[:120], "at": [round(pts[0][0], 1), round(pts[0][1], 1)],
                    "layer": prim["layer"]})
        if len(out) >= limit:
            break
    return out


# ------------------------------------------------------------------ ledger
def _ledger(drawing, used_prims, segments_report=None, walls=(), refused_layers=None):
    """Every primitive either took part in something or is named here. No "unknown" bucket.

    Amr's rule: nothing passes unread or unnamed. A type is read when a rule claims it; when
    no rule does, the type is named with its layer and its count, and the ledger says the
    reading is incomplete. A count that looks complete while part of the file was skipped is
    the failure this exists to prevent.
    """
    by_type = defaultdict(lambda: {"read": 0, "unread": 0, "layers": set()})
    named = defaultdict(int)
    unread_records = []
    for prim in drawing.prims:
        kind = prim["type"]
        role = drawing.layers.get(prim["layer"], {}).get("role")
        slot = by_type[kind]
        slot["layers"].add(prim["layer"])
        claim = used_prims.get(id(prim))
        if claim:
            slot["read"] += 1
            named[claim] += 1
        elif kind == "text":
            slot["read"] += 1
            named["text/annotation"] += 1
        elif prim.get("fill"):
            slot["read"] += 1
            named["hatch/fill"] += 1
        elif role in ("dimension", "frame", "reference"):
            slot["read"] += 1
            named[f"{role} linework"] += 1
        elif prim.get("parent"):
            slot["read"] += 1
            named["block content"] += 1
        elif kind == "hatch_line":
            # A hatch line is the fill the reader itself generated from a HATCH it read. It is
            # not a file record and it is not an element: counting it as unread made a drawing
            # with 5,001 correctly read fills look like 5,001 failures.
            slot["read"] += 1
            named["hatch/fill lines"] += 1
        elif kind == "viewport":
            # A viewport is the window a sheet looks through, not a piece of the drawing. It is
            # read, and the one type a drawing may carry without being drawn.
            slot["read"] += 1
            named["viewport (a window, not geometry)"] += 1
        elif kind in ("line", "poly", "circle", "text", "insert"):
            # a type the reader understands, on a layer no rule claims: named by what it is
            slot["read"] += 1
            named[f"{role or 'unclaimed'} linework on {prim['layer']}"] += 1
        else:
            # a type the reader has no handler for: this is the one thing that must be refused
            slot["unread"] += 1
            named[f"UNREAD {kind} on {prim['layer']}"] += 1
            # A count says the drawing has a problem; the handle says which record it is.
            unread_records.append({"kind": kind, "layer": prim["layer"],
                                   "id": prim.get("id"), "handle": prim.get("handle")})
    # The file's own record names, before any rule. The decoder builds primitives only from
    # the types it knows, so a type it does not know leaves no trace above: without this pass
    # the ledger would call a file complete while 560 dimensions in it were never looked at.
    from .drawing import HANDLED_TYPES, READ_PAST_TYPES
    # The file's own record names against what the decoder says it read, type by type. This is
    # the column a second reader can be compared against: DIMENSION 560 in the file, 560 read,
    # where a ledger that only counted primitives would have said nothing at all.
    read_by_kind = drawing.meta.get("read_by_kind") or {}
    record_types = {}
    unread_types = {}
    for name, count in (drawing.meta.get("file_types") or {}).items():
        if name in READ_PAST_TYPES or name in ("SECTION", "ENDSEC", "EOF", "BLOCK", "ENDBLK"):
            continue
        was_read = int(read_by_kind.get(name) or 0)
        record_types[name] = {"in_file": count, "read": was_read,
                              "expanded": was_read > count}
        if was_read < count:
            unread_types[name] = count - was_read
            # A file record that never became a primitive is unread, and it is counted in
            # `unread_types`, not in `named`. Putting it in both made the buckets sum to 2,440
            # more than the primitives they were supposed to divide.
            for record in (drawing.meta.get("unsupported_records") or []):
                if record.get("kind") == name:
                    unread_records.append({"kind": name, "handle": record.get("handle"),
                                           "source": "file record"})
    # Records defined in a block the drawing never places are defined, not drawn. They leave the
    # "unread" column and get their own, because an unused definition is not a reading failure.
    unused = dict(drawing.meta.get("unused_block_records") or {})
    for name, count in list(unread_types.items()):
        spare = min(count, unused.get(name, 0))
        if not spare:
            continue
        unread_types[name] = count - spare
        if not unread_types[name]:
            del unread_types[name]

    types = {kind: {"read": value["read"], "unread": value["unread"],
                    "layers": sorted(value["layers"])[:12]}
             for kind, value in sorted(by_type.items())}
    # One definition of unread, in one place: a record the file carries that no rule read. It has
    # two named parts and no third - primitives whose type has no handler, and file records that
    # never became primitives - and the buckets beside it divide the primitives exactly.
    unread_primitives = sum(count for name, count in named.items()
                            if name.startswith("UNREAD") and count > 0)
    unread_file_records = sum(unread_types.values())
    unread = sorted([name for name, count in named.items()
                     if name.startswith("UNREAD") and count > 0]
                    + [f"UNREAD {name} (a file record no rule reads)"
                       for name, count in unread_types.items() if count > 0])
    primitive_buckets = sum(named.values())
    _lost_linework = {k: v for k, v in (segments_report or {}).items()
                      if k.startswith("dropped_") and v}
    # No wall layer at all is the loudest loss there is: the drawing has linework and nothing
    # in the reading was asked to be a wall. A plan whose walls sit on layer 0 - the default
    # every export leaves them on - read as zero walls and reported `complete: true`, which is
    # the worst answer available. Counted by name, so the number that follows is not trusted.
    _roles = {name: (state or {}).get("role") for name, state in (drawing.layers or {}).items()}
    _cut_walls = {n for n, r in _roles.items() if r == "wall" and _is_cut(n)}
    _wall_prims = {str(prim) for wall in (walls or ())
                   for prim in (wall.get("prims") or ())}
    # The counter is about a drawing whose walls were never asked for: no layer carries the
    # wall role, so the reading never looked for a wall and the linework on those layers
    # entered nothing. On a drawing that has a wall layer the unused ink is annotation, hatch
    # and furniture, and counting it here flooded 26-3 with 6,655 lines that are not walls.
    _unclaimed = {}
    for prim in (drawing.prims if not _cut_walls else ()):
        if prim.get("type") not in ("line", "poly"):
            continue
        if prim.get("fill") or prim.get("pattern") is not None:
            continue
        if prim.get("id") in used_prims or str(prim.get("id")) in _wall_prims:
            continue
        if _roles.get(prim.get("layer")) == "wall":
            continue
        layer = prim.get("layer")
        _unclaimed[layer] = _unclaimed.get(layer, 0) + 1
    if _unclaimed and sum(_unclaimed.values()) >= 8:
        _lost_linework["no_wall_layer"] = sum(_unclaimed.values())
        _lost_linework["no_wall_layer_by_name"] = dict(
            sorted(_unclaimed.items(), key=lambda kv: -kv[1]))
    if refused_layers:
        # Every layer that carries pairs and was not accepted as walls, by name and with the
        # reason it was refused. The name of a layer is a hint; a layer the geometry looked at
        # and turned down has to be visible with its reason, or it disappears and the drawing
        # reads as complete when it is not.
        _lost_linework["layers_refused_by_geometry"] = {
            name: reason for name, reason in sorted(refused_layers.items())
            if not name.startswith("_")}
    return {
        "types": types,
        "named": dict(sorted(named.items(), key=lambda kv: -kv[1])),
        "primitives": len(drawing.prims),
        "named_total": primitive_buckets,
        # The buckets divide the primitives: every primitive is in exactly one, and a total that
        # does not match is a defect in this ledger rather than a property of the drawing.
        "buckets_divide_the_primitives": primitive_buckets == len(drawing.prims),
        "unread": unread,
        "unread_primitives": unread_primitives,
        "unread_file_records": unread_file_records,
        "unread_total": unread_primitives + unread_file_records,
        "unread_definition": (
            "a record the file carries that no rule read: primitives whose type has no handler "
            "(`unread_primitives`) plus file records that never became primitives "
            "(`unread_file_records`); `named` divides the primitives and nothing else"),
        # The same unread set, named record by record: kind, layer, primitive id and the file's
        # own handle. A number with no handle is a number nobody can go and look at.
        "unread_records": unread_records,
        "unread_types": dict(sorted(unread_types.items(), key=lambda kv: -kv[1])),
        "record_types": dict(sorted(record_types.items(), key=lambda kv: -kv[1]["in_file"])),
        "unused_block_records": dict(sorted(unused.items(), key=lambda kv: -kv[1])),
        # A file whose wall linework was dropped on the way to a wall is not a complete reading,
        # whatever the unread column says: the two are different failures and only one of them
        # was counted. The drop counters come from the wall segment reader, where a face off the
        # axis (a 45-degree wall) or a face with no pair is dropped with its reason.
        "lost_linework": _lost_linework,
        "complete": (not unread) and not _lost_linework,
        "primitives": len(drawing.prims),
        "expansion": drawing.meta.get("expansion") or {},
        # What the block table holds against what the drawing places. A file can carry seven
        # hundred definitions and place none of them: eval2-12 is 7.2 MB, 753 definitions, 15,811
        # entities inside them, and zero inserts in its entity section, so its model space holds
        # a furniture sheet and the rest of the file is a symbol library. That is not a lost
        # drawing and it is not a floor plan either, and a ledger that says neither leaves the
        # reader looking for walls in a library.
        "blocks": _blocks_summary(drawing.meta.get("blocks") or {}),
    }



def _blocks_summary(blocks: dict) -> dict:
    """The block table's own numbers, with the one sentence that matters when nothing is placed."""
    if not blocks:
        return {}
    definitions = int(blocks.get("definitions") or 0)
    placed = int(blocks.get("inserts_placed") or 0)
    entities = int(blocks.get("definition_entities") or 0)
    summary = {
        "definitions": definitions,
        "definition_entities": entities,
        "inserts_placed": placed,
        "unterminated_definitions": int(blocks.get("unterminated_definitions") or 0),
        "name_collisions": int(blocks.get("name_collisions") or 0),
        "unused_records": int(blocks.get("unused_records") or 0),
    }
    if definitions and not placed:
        summary["content_not_placed"] = (
            f"{definitions} block definitions carry {entities} entities and nothing in the "
            "drawing places one of them: the file is a symbol library, not a drawing of a "
            "building, and the walls it appears to have are inside definitions no insert uses")
    return summary

def _openings_from_gaps(walls, symbols, min_width=100.0, max_width=4000.0):
    """An opening is a gap in a wall, and a door or window symbol is a leaf.

    The drawing states an opening the same way a builder builds one: the wall stops, the space
    is left, and the wall carries on. A door symbol is what fills that space, so it names the
    kind and it is reported as the leaf - counting the symbol as the opening counted one
    opening twice and put it where the leaf is drawn, not where the wall is cut. A symbol with
    no gap around it is a leaf on its own, and no opening at all.
    """
    groups = defaultdict(list)
    for wall in walls:
        start, end = wall.get("start") or (0, 0), wall.get("end") or (0, 0)
        horizontal = abs(start[1] - end[1]) <= 1.0
        if horizontal:
            a, b, off = sorted((start[0], end[0])) + [start[1]]
        else:
            a, b, off = sorted((start[1], end[1])) + [start[0]]
        groups[("H" if horizontal else "V", round(off / 25.0))].append((a, b, off, wall))
    # One primitive can arrive as two symbols - a closed polyline on the door layer and the arc
    # drawn inside it - and both were then claimed by an opening, so 87 doors produced 88 leaf
    # placements. A symbol is its primitive: the first entry for an id is the symbol, the rest
    # are the same thing seen twice.
    seen_ids, unique = set(), []
    for symbol in symbols:
        sid = symbol.get("id")
        if sid and sid in seen_ids:
            continue
        if sid:
            seen_ids.add(sid)
        unique.append(symbol)
    symbols = unique
    openings, used_symbols = [], set()
    for (orientation, _key), bodies in groups.items():
        bodies.sort(key=lambda row: row[0])
        for (a1, b1, off1, first), (a2, b2, off2, second) in zip(bodies, bodies[1:]):
            gap = a2 - b1
            if gap < min_width or gap > max_width:
                continue
            thickness = max(first.get("thickness") or 0.0, second.get("thickness") or 0.0)
            reach = max(thickness, 200.0) + 200.0
            lo, hi = b1 - 1.0, a2 + 1.0
            inside = []
            claimed = {sid for opening in openings for sid in (opening.get("symbol") or [])
                       if isinstance(sid, str)}
            for index, symbol in enumerate(symbols):
                if symbol.get("id") and symbol.get("id") in claimed:
                    continue
                # Any part of the symbol inside the gap makes it that gap's opening. Measured
                # from the centre only, a door leaf drawn open sits half a leaf inside the room
                # and a window's centre sits in the wall: both were read as symbols with no gap
                # while their own geometry was in it.
                points = symbol.get("pts") or [symbol.get("center") or (0.0, 0.0)]
                for point in points:
                    along = point[0] if orientation == "H" else point[1]
                    across = point[1] if orientation == "H" else point[0]
                    if lo <= along <= hi and abs(across - (off1 + off2) / 2.0) <= reach:
                        inside.append(index)
                        break
            for index in inside:
                used_symbols.add(index)
            kind = "opening"
            kinds = {(symbols[index].get("kind") or "").lower() for index in inside}
            if "door" in kinds:
                kind = "door"
            elif "window" in kinds:
                kind = "window"
            centre = ((b1 + a2) / 2.0, (off1 + off2) / 2.0) if orientation == "H" \
                else ((off1 + off2) / 2.0, (b1 + a2) / 2.0)
            openings.append({
                "kind": kind, "width": round(gap, 1),
                "center": [round(centre[0], 1), round(centre[1], 1)],
                # The gap's midpoint is between the two walls, not on the axis of the one that
                # hosts it: the point on the axis is the midpoint of the gap along the wall, at
                # the host's own offset.
                "axis_point": ([round((b1 + a2) / 2.0, 1), round(off1, 1)] if orientation == "H"
                               else [round(off1, 1), round((b1 + a2) / 2.0, 1)]),
                "host": first.get("id") or second.get("id"),
                "host_type": "wall",
                "inside_wall": True,
                "station_mm": round((b1 + a2) / 2.0, 1),
                "offset": round((off1 + off2) / 2.0, 1),
                "lateral_mm": round(abs(off2 - off1) / 2.0, 1),
                "source": "gap_between_walls",
                "certainty": "measured",
                "layer": first.get("layer") or second.get("layer") or "",
                "prims": [],
                "symbol": [symbols[index].get("id") for index in inside],
                # The symbols standing in this gap are the leaves that fill it. An opening
                # that does not name its own leaves shows zero leaves while the same leaves
                # are counted beside it, and the two numbers then contradict each other.
                "leaves": [symbols[index].get("id") for index in inside],
                "gap_between": [first.get("id"), second.get("id")],
                # A door drawn as a gap has two walls for a host, and its station is a distance
                # from the first of them: the midpoint of the gap sits past that wall's own end,
                # because the gap is exactly the part the wall does not cover. Measured against
                # one wall it reads as an opening outside its wall - 84 of them on 26-3 - and the
                # reading is right, the question was wrong.
                "host_pair": [first.get("id"), second.get("id")],
                "station_from_pair_start_mm": round((b1 + a2) / 2.0 - min(a1, a2), 1),
                "pair_span_mm": round(max(b1, b2) - min(a1, a2), 1),
            })
    # A window is not drawn as a gap: it is drawn inside the wall, between the two faces, and
    # the wall runs straight through it. Under a gap-only rule every window in the drawing
    # stopped being an opening - 32 of them on one file - which is a loss, not a definition. A
    # symbol standing inside a wall's thickness is an opening in that wall; a symbol standing
    # nowhere near a wall is only a leaf.
    placed_ids = {sid for opening in openings for sid in (opening.get("symbol") or [])
                  if isinstance(sid, str)}
    # A door is drawn as a leaf and its swing, and the two meet at the hinge. Placing each of
    # them as an opening of its own counted one door twice: a wall with one door drawn as two
    # polylines read "2 openings" on a drawing that has one. A symbol that meets a symbol
    # already placed, at a point they share, is part of that door and not a second one.
    hinge_owner = {}
    for index, symbol in enumerate(symbols):
        if index in used_symbols or (symbol.get("id") and symbol.get("id") in placed_ids):
            continue
        centre = symbol.get("center") or (0.0, 0.0)
        for wall in walls:
            start, end = wall.get("start") or (0, 0), wall.get("end") or (0, 0)
            horizontal = abs(start[1] - end[1]) <= 1.0
            along, across = (centre[0], centre[1]) if horizontal else (centre[1], centre[0])
            lo, hi = (sorted((start[0], end[0])) if horizontal else sorted((start[1], end[1])))
            axis = start[1] if horizontal else start[0]
            # The wall's span is tested against the symbol's own extent, not against its middle.
            # A door hung at the end of a wall has its centre past that end while its leaf and
            # swing are still in the wall: on 26-3 D077's centre is 450 mm before the start of a
            # 940 mm wall and D080's is 550 mm past the end of a 1,700 mm one, so both were
            # reported as symbols with no wall while standing 602 and 585 mm from a wall they
            # touch. What decides is whether any part of the symbol is within the wall's run.
            # A door is read this way and a window is not: a door hangs from a jamb and swings
            # into the room, so its middle sits off the wall's end while the leaf is in it; a
            # window is drawn inside the wall's opening, and its middle is the wall's middle.
            # Applying the extent test to windows moved 14 of them off the curtain wall they
            # belong to and onto the wall body behind it.
            if (symbol.get("kind") or "").lower() == "door":
                along_points = [(point[0] if horizontal else point[1])
                                for point in (symbol.get("pts") or []) if len(point) >= 2]
                inside_span = any(lo - 1.0 <= value <= hi + 1.0 for value in along_points)
            else:
                inside_span = False
            if not inside_span and not (lo - 1.0 <= along <= hi + 1.0):
                continue
            # A door's distance from its wall is measured from the part of it that meets the
            # wall, not from the middle of the leaf: a 900 mm leaf drawn open has its centre
            # half a leaf inside the room, and measuring there left 75 of the 87 doors on 26-3
            # outside every wall and therefore not openings at all.
            across_points = [(point[1] if horizontal else point[0])
                             for point in (symbol.get("pts") or []) if len(point) >= 2]
            nearest_across = min((abs(value - axis) for value in across_points),
                                 default=abs(across - axis))
            # A leaf is attached to its wall at the hinge, so the furthest any part of it can
            # be from the wall's axis is its own width plus half the wall. Measuring against a
            # fixed 150 mm reach counted only the symbols drawn closed, which is 20 of 87 on
            # 26-3; the leaf's own width is the length it can actually reach.
            reach = (wall.get("thickness") or 0.0) / 2.0 + max(150.0, symbol.get("width") or 0.0)
            if nearest_across > reach:
                continue
            hinge = None
            for point in symbol.get("pts") or ():
                if len(point) >= 2 and (round(point[0], 1), round(point[1], 1)) in hinge_owner:
                    hinge = hinge_owner[(round(point[0], 1), round(point[1], 1))]
                    break
            if hinge is not None:
                openings[hinge]["leaves"].append(symbol.get("id"))
                used_symbols.add(index)
                break
            openings.append({
                "kind": (symbol.get("kind") or "opening").lower(),
                "width": round(symbol.get("width") or 0.0, 1),
                "center": [round(centre[0], 1), round(centre[1], 1)],
                # The point ON the wall's axis, not the symbol's centre: a door leaf's centre
                # sits half a leaf inside the room, so a field named axis_point that held it was
                # 160 to 2,000 mm off the wall it named. `center` stays as it is - the shell
                # draws the leaf with it.
                "axis_point": ([round(along, 1), round(axis, 1)] if horizontal
                               else [round(axis, 1), round(along, 1)]),
                "host": wall.get("id"), "host_type": "wall", "inside_wall": True,
                "station_mm": round(along, 1), "axis_coordinate_mm": round(axis, 1),
                # Signed, from the wall's axis: positive on the left of start->end, zero when
                # the symbol's centre is on the axis. It used to be the nearest distance from
                # any point of the symbol, which read 1,430 mm on a 600 mm wall.
                "lateral_mm": round(across - axis, 1),
                "source": "symbol_in_wall", "certainty": "observed",
                "layer": symbol.get("layer") or "", "prims": symbol.get("prims") or [],
                "symbol": [symbol.get("id")], "gap_between": None,
                "leaves": [symbol.get("id")],
            })
            for point in symbol.get("pts") or ():
                if len(point) >= 2:
                    hinge_owner[(round(point[0], 1), round(point[1], 1))] = len(openings) - 1
            used_symbols.add(index)
            break
    leaves = [dict(symbol, leaf=True, is_opening=False)
              for index, symbol in enumerate(symbols) if index not in used_symbols]
    # A symbol the wall rules did not reach is still a door or a window the drawing carries. The
    # drawing names its own openings by putting them on a door or a window layer, and a reader
    # that drops one because it could not find its wall has lost a door and said nothing. It is
    # recorded with no host and the reason, so the count is the drawing's and the doubt is
    # visible. A drawing with no wall body at all keeps the older answer: there, a symbol is a
    # symbol, and calling 36 of them openings would put a number on a page that cannot carry it.
    if walls:
        for index, symbol in enumerate(symbols):
            if index in used_symbols or (symbol.get("id") and symbol.get("id") in placed_ids):
                continue
            used_symbols.add(index)
            placed_ids.add(symbol.get("id"))
            centre = symbol.get("center") or (0.0, 0.0)
            openings.append({
                "kind": (symbol.get("kind") or "opening").lower(),
                "width": round(symbol.get("width") or 0.0, 1),
                "center": [round(centre[0], 1), round(centre[1], 1)],
                "axis_point": [round(centre[0], 1), round(centre[1], 1)],
                "host": None, "host_type": None, "inside_wall": False,
                "station_mm": None, "axis_coordinate_mm": None, "lateral_mm": None,
                "source": "symbol_without_a_wall",
                # "No wall within its own width" is not the same fact as "no wall anywhere
                # near": the distance is what tells a reader whether the rule missed a wall it
                # should have found (585 mm) or the symbol stands in open space (3,896 mm), and
                # those are two different defects with two different fixes.
                "measured_from": ("symbol only: the nearest wall face is "
                                  f"{round(_nearest_wall_mm(symbol, walls), 1)} mm away"),
                "nearest_wall_mm": round(_nearest_wall_mm(symbol, walls), 1),
                # A symbol on a door layer that is one straight segment is not a door: a door
                # needs a leaf and a swing. It is still counted - the drawing carries it and a
                # person's own count includes it - but it says what it is.
                "symbol_shape": ("one straight segment" if len(symbol.get("pts") or []) == 2
                                 and not symbol.get("closed") else None),
                "certainty": "observed",
                "layer": symbol.get("layer") or "", "prims": symbol.get("prims") or [],
                "symbol": [symbol.get("id")], "gap_between": None,
                "leaves": [symbol.get("id")],
            })

    # A leaf is a symbol no rule placed. The list was built from the gap pass, before the wall
    # pass and the no-wall pass ran, so it still held symbols that became openings - 39 leaves
    # beside 110 openings, two numbers contradicting each other on one drawing. Rebuilt here
    # from what actually stayed unplaced.
    leaves = [symbol for index, symbol in enumerate(symbols) if index not in used_symbols]
    return openings, leaves, used_symbols


def _nearest_wall_mm(symbol, walls):
    """How far the nearest wall face is from this symbol, in millimetres."""
    points = [point for point in (symbol.get("pts") or []) if len(point) >= 2] \
        or [symbol.get("center") or (0.0, 0.0)]
    best = None
    for wall in walls:
        (x1, y1), (x2, y2) = wall.get("start") or (0, 0), wall.get("end") or (0, 0)
        length = math.hypot(x2 - x1, y2 - y1) or 1.0
        for px, py in points:
            t = max(0.0, min(1.0, ((px - x1) * (x2 - x1) + (py - y1) * (y2 - y1)) / (length * length)))
            distance = math.hypot(px - (x1 + t * (x2 - x1)), py - (y1 + t * (y2 - y1)))
            if best is None or distance < best:
                best = distance
    return best if best is not None else 0.0


def _clear_widths(openings):
    """Every opening states its clear width, or says why it has none.

    The clear width is the passage a person walks through, and it travels with the rule that read
    it. A gap between two wall bodies IS that passage: the walls' own faces bound it and nothing
    else is drawn in it. A symbol inside a wall states its own extent and no more, so that is all
    it says. A symbol with no wall states no opening, and a width invented for it would be a
    number with nothing behind it - so it stays null and says why.

    The gap openings never reached `_attach_hosts`, so every one of 26-3's 109 openings carried
    `clear_width_mm: null` beside a width the file states: an absent value written as a measured
    one, and a door with no width for a quantities table to count.
    """
    for opening in openings:
        if opening.get("clear_width_mm") is not None:
            opening.setdefault("clear_width_source", opening.get("measured_from"))
            continue
        source = opening.get("source") or opening.get("opening_source")
        if source in ("gap_between_walls", "symbol_in_wall"):
            opening["clear_width_mm"] = round(opening.get("width") or 0.0, 1)
            opening["clear_width_source"] = (
                "the gap between the two wall bodies" if source == "gap_between_walls"
                else "the symbol's own extent, inside a wall")
        else:
            opening["clear_width_mm"] = None
            opening["clear_width_source"] = (
                "none: a symbol with no wall states no opening for a clear width to be the width "
                "of, and the symbol's own extent is not a passage through anything")
    return openings


def _attach_hosts(walls, openings):
    """Which wall each opening is cut into, and where along it.

    An opening is measured the way it is drawn: its symbol's extent projected on the wall's own
    axis gives its width, the middle of that extent gives its centre, and the wall it belongs to
    is the one whose axis that centre actually lies on. Matching on the nearest point instead
    picked whichever parallel wall a leaf or a swing happened to come close to, and put every
    door a metre off its own axis while looking matched.
    """
    for opening in openings:
        jamb_pts = [tuple(point) for point in (opening.get("pts") or []) if point] or [tuple(opening["center"])]
        best = None
        for wall in walls:
            (x1, y1), (x2, y2) = wall["start"], wall["end"]
            length = math.hypot(x2 - x1, y2 - y1) or 1.0
            ux, uy = (x2 - x1) / length, (y2 - y1) / length
            stations = [(px - x1) * ux + (py - y1) * uy for px, py in jamb_pts]
            laterals = [(px - x1) * (-uy) + (py - y1) * ux for px, py in jamb_pts]
            station = (min(stations) + max(stations)) / 2.0
            lateral = (min(laterals) + max(laterals)) / 2.0
            if not (-300.0 <= station <= length + 300.0):
                continue
            # A wall drawn as one line has no thickness in the file; the tolerance is the
            # only thing left to match on, and it is not a default thickness.
            if abs(lateral) > (wall.get("thickness") or 0.0) / 2.0 + 1500.0:
                continue
            if best is None or abs(lateral) < abs(best[0]):
                best = (lateral, wall, station, max(stations) - min(stations))
        if not best:
            opening["host"] = None
            opening["axis_coordinate_mm"] = None
            opening["host_type"] = None
            opening["station_mm"] = None
            opening["lateral_mm"] = None
            opening["clear_width_mm"] = None
            opening["inside_wall"] = False
            opening["measured_from"] = "none"
            continue
        lateral, wall, station, span = best
        (x1, y1), (x2, y2) = wall["start"], wall["end"]
        length = math.hypot(x2 - x1, y2 - y1) or 1.0
        ux, uy = (x2 - x1) / length, (y2 - y1) / length
        # The width comes from the whole symbol projected on the axis, but the centre comes only
        # from the part of it that meets the wall: a door's leaf and swing reach a metre into the
        # room, and the middle of the whole symbol is half a leaf inside the room, not in the wall.
        near = []
        for px, py in jamb_pts:
            here_lat = (px - x1) * (-uy) + (py - y1) * ux
            if abs(here_lat) <= (wall.get("thickness") or 0.0) / 2.0 + 100.0:
                near.append(((px - x1) * ux + (py - y1) * uy, here_lat))
        if len(near) >= 2:
            station = (min(t for t, _ in near) + max(t for t, _ in near)) / 2.0
            lateral = (min(l for _, l in near) + max(l for _, l in near)) / 2.0
        elif near:
            station, lateral = near[0]
        else:
            station, lateral = station, min(
                ((px - x1) * (-uy) + (py - y1) * ux) for px, py in jamb_pts)
        opening["host"] = wall["id"]
        opening["host_type"] = "plate" if wall["id"].startswith("P") else "wall"
        # The station is a distance along the wall; the axis coordinate is where the wall sits
        # in the drawing. One field holding both is how a wall at x=38,425 was drawn 38,425 mm
        # long: the shell read the coordinate as a station.
        opening["station_mm"] = round(station, 1)
        opening["axis_coordinate_mm"] = round(
            wall["start"][1] if abs(wall["start"][1] - wall["end"][1]) < 1.0 else wall["start"][0], 1)
        opening["axis_point"] = [round(x1 + ux * station, 1), round(y1 + uy * station, 1)]
        opening["lateral_mm"] = round(lateral, 1)
        opening["clear_width_mm"] = round(span if span > 1.0 else (opening.get("width") or 0.0), 1)
        opening["measured_from"] = "symbol extent on the axis"
        opening["inside_wall"] = abs(lateral) <= (wall.get("thickness") or 0.0) / 2.0 + TOL
    _clear_widths(openings)
    return openings


class _BuildingOnly:
    """The drawing without the sheet's own annotation geometry.

    Paper space holds two different things: linework a draughtsman put on the sheet, and the
    legend, the notes, the title block. On 26-3 twelve paper-space primitives on
    a_bu_drywall_s sit at x 1,712,016-1,740,015 - a legend's width away from a building whose
    model space runs to x -9,406,837 - and they paired into six walls that are not in the
    building. They are a wall-type legend.

    So paper-space geometry is read and kept: it is lines and texts in the model, with its
    coordinates. It never becomes a solid, because a legend is a picture of a wall, not a wall.
    """

    def __init__(self, drawing):
        self._drawing = drawing
        self.prims = [p for p in drawing.prims if p.get("space") != "paper"]

    def __getattr__(self, name):
        return getattr(self._drawing, name)


def _segment_angles(prims):
    """(angle mod 90, length, layer) for every straight segment that could be a face."""
    for prim in prims or ():
        # A hatch fill is drawn at 45 degrees and outnumbers the building's own lines; a
        # rotation read from it would turn a straight plan by half a right angle.
        if prim.get("fill") or prim.get("pattern") is not None:
            continue
        pts = prim.get("pts") or ()
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            length = math.hypot(x2 - x1, y2 - y1)
            if length <= 0.0:
                continue
            yield (math.degrees(math.atan2(y2 - y1, x2 - x1)) % 90.0), length, prim.get("layer")


def _dominant_rotation(prims, layers=None) -> float:
    """The angle the drawing is drawn at, from the whole file's segments.

    A plan is drawn along its own axes, and a drawing from a survey or a consultant's model is
    often turned 20 or 30 degrees against the world. The wall rules read horizontal and
    vertical faces only, so on a turned plan they find nothing and report zero walls without
    saying why.

    The angle cannot be the busiest bin: a site's contour lines or a 45-degree hatch can
    outnumber the building. So the candidates come from a length-weighted histogram over the
    whole model space, and the winner is the candidate that puts the most length of the
    drawing's own wall layers on the axes. When the drawing names no wall layer, every layer
    votes. One element can be at any angle; the file's walls are not.
    """
    roles = {name: (state or {}).get("role") for name, state in (layers or {}).items()}
    wall_layers = {name for name, role in roles.items() if role == "wall"}
    segments = list(_segment_angles(prims))
    if not segments:
        return 0.0
    # The drawing's own wall layers say which way the building runs; a site plan's contour
    # lines and a hatch do not. They are the candidates when the drawing has them, and every
    # layer is only the fallback for a drawing that names none.
    primary = [seg for seg in segments if seg[2] in wall_layers] if wall_layers else []
    if len(primary) < 20:
        primary = segments
    hist = defaultdict(float)
    for angle, length, _layer in primary:
        hist[round(angle * 2.0) / 2.0] += length
    candidates = [angle for angle, _ in sorted(hist.items(), key=lambda kv: -kv[1])[:8]]
    best_angle, best_score = candidates[0], -1.0
    for candidate in candidates:
        score = 0.0
        for angle, length, layer in segments:
            if wall_layers and layer not in wall_layers:
                continue
            delta = (angle - candidate + 45.0) % 90.0 - 45.0
            if abs(delta) <= 1.0:
                score += length
        if score > best_score:
            best_angle, best_score = candidate, score
    num = den = 0.0
    for angle, length, layer in segments:
        if wall_layers and layer not in wall_layers:
            continue
        delta = (angle - best_angle + 45.0) % 90.0 - 45.0
        if abs(delta) <= 3.0:
            num += delta * length
            den += length
    angle = best_angle + (num / den if den else 0.0)
    return (angle + 45.0) % 90.0 - 45.0


def _turn(point, cos_a, sin_a):
    x, y = point
    return (x * cos_a - y * sin_a, x * sin_a + y * cos_a)


class _Rotated:
    """The same drawing turned into its own axes.

    Rules that pair horizontal and vertical faces can then run on a plan drawn at any angle.
    Every coordinate is turned back before it is reported, so the numbers a caller sees stay in
    the file's own space; only the model's `rotation` field says the drawing was turned at all.
    """

    def __init__(self, drawing, deg: float):
        self._drawing = drawing
        self._cos = math.cos(math.radians(deg))
        self._sin = math.sin(math.radians(deg))
        prims = []
        for prim in drawing.prims:
            turned = dict(prim)
            turned["pts"] = [_turn(p, self._cos, self._sin) for p in (prim.get("pts") or ())]
            for key in ("center", "insertion_pt", "align_pt"):
                if prim.get(key):
                    turned[key] = _turn(prim[key], self._cos, self._sin)
            prims.append(turned)
        self.prims = prims

    def __getattr__(self, name):
        return getattr(self._drawing, name)


def _turn_back(plan: dict, deg: float) -> None:
    """Put every reported coordinate back in the file's own space.

    The pipeline runs on geometry turned by -deg, so putting it back is a turn by +deg. It was
    a turn by -deg, which turned a wall at 5 degrees into one at 10: every coordinate of a
    turned plan was reported twice as far round as the drawing is, and the numbers looked
    plausible because they were still walls in roughly the right place.
    """
    cos_a = math.cos(math.radians(deg))
    sin_a = math.sin(math.radians(deg))

    def turn(point):
        if not point or len(point) < 2:
            return point
        x, y = _turn(point[:2], cos_a, sin_a)
        return [round(x, 1), round(y, 1)]

    def turn_box(box):
        if not box or len(box) < 4:
            return box
        x0, y0, x1, y1 = box[:4]
        corners = [_turn(c, cos_a, sin_a) for c in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
        xs = [c[0] for c in corners]
        ys = [c[1] for c in corners]
        return [round(min(xs), 1), round(min(ys), 1), round(max(xs), 1), round(max(ys), 1)]

    # Every coordinate an element reports, not only its two ends. Turning back `start` and
    # `end` alone left `axis`, `face_left`, `face_right` and `path` in the turned space, so one
    # wall carried its ends in the file's coordinates and its axis in the model's - on a plan
    # turned 30 degrees the same wall read 3414 mm one way and 4000 mm the other. Anything that
    # uses the axis (drawing, export, a door placed on its wall) put the element somewhere else.
    _POINTS = ("start", "end", "center", "mid", "insertion")
    _POINT_LISTS = ("axis", "face_left", "face_right", "path", "faces")
    for key in ("walls", "plates", "curved_walls"):
        for element in plan.get(key) or ():
            for name in _POINTS:
                if element.get(name):
                    element[name] = turn(element[name])
            for name in _POINT_LISTS:
                if element.get(name):
                    element[name] = [turn(point) for point in element[name]]
            if element.get("path"):
                element["path"] = [turn(point) for point in element["path"]]
    for key in ("openings", "columns", "legend_items"):
        for element in plan.get(key) or ():
            if element.get("center"):
                element["center"] = turn(element["center"])
            if element.get("bbox"):
                element["bbox"] = turn_box(element["bbox"])
    for element in plan.get("stairs") or ():
        if element.get("bbox"):
            element["bbox"] = turn_box(element["bbox"])
    for element in plan.get("rooms") or ():
        if element.get("bbox"):
            element["bbox"] = turn_box(element["bbox"])
        if element.get("centroid"):
            element["centroid"] = turn(element["centroid"])
    for line in plan.get("grid") or ():
        if line.get("o") == "H":
            start, end = (line["a"], line["off"]), (line["b"], line["off"])
        else:
            start, end = (line["off"], line["a"]), (line["off"], line["b"])
        line["p1"] = turn(list(start))
        line["p2"] = turn(list(end))


def _closed_pair(segs, body, tol=5.0, gap=MERGE_GAP * 2.0) -> bool:
    """Two faces that run the same length and are joined at both ends.

    This is what makes a pair a wall rather than two lines that happen to be parallel: the
    faces of a wall start and stop together, and something closes the thickness at each end.
    The check is used on layers whose name does not claim to be a wall, where the name cannot
    be the evidence and the geometry has to be.
    """
    faces = body.get("faces") or ()
    if len(faces) != 2:
        return False
    first, second = faces
    a1 = max((seg["b"] - seg["a"] for seg in segs if seg["prim"] is first), default=0.0)
    b1 = max((seg["b"] - seg["a"] for seg in segs if seg["prim"] is second), default=0.0)
    if a1 <= 0.0 or b1 <= 0.0:
        return False
    if abs(a1 - b1) > max(tol * 10.0, 0.05 * max(a1, b1)):
        return False
    low, high = sorted((body["f1"], body["f2"]))
    closes = 0
    for end in (body["a"], body["b"]):
        for seg in segs:
            if seg["o"] == body["o"]:
                continue
            if abs(seg["off"] - end) > gap:
                continue
            # The face that closes a wall's end runs ACROSS the thickness, so it starts at or
            # before the near face and ends at or past the far one. Asking for the closing face
            # to sit inside the thickness band rejected every real corner: the perpendicular
            # wall's face is 4,000 mm long and 230 mm wide, and it was refused for being longer
            # than the wall it closes.
            near, far = sorted((seg["a"], seg["b"]))
            if near <= low + gap and far >= high - gap:
                closes += 1
                break
    return closes == 2


def _walls_by_geometry(building, known_walls, min_pairs=2, skip=()):
    """Layers that carry walls but do not say so in their name.

    A layer called Paredes can hold 60 short marks and no wall at all while the building stands
    on a layer called 1. The name is a hint, not the evidence: a layer whose own segments pair
    into closed, equal-length faces inside the thickness band carries walls, whatever it is
    called.

    The judgement is made on each connected network of pairs, not on the layer's pile of them.
    A room's four walls join each other at their corners; a bed drawn with a double border joins
    only itself. Judged as one pile, a bed beside a room either drags the room down or rides in
    on it as a fifth wall - both measured. Judged as networks, the room is structure and the bed
    is recorded as a network that is too small to be one.
    """
    found = {}
    rules = {}
    refused = {}
    faces = {}
    # The reference is the drawing's own walls, read from the layers that name themselves
    # walls. Nothing here is a fixed number: a file whose walls are 100 mm partitions is
    # measured against its own 100 mm, and a claim that is half the file's own wall thickness
    # or half its own shortest wall is not a wall. Fixed millimetre figures in this rule would
    # reject every partition drawing and accept every furniture symbol in a masonry one.
    reference_thickness = None
    reference_length = None
    if known_walls:
        named_bodies = [body for body in _bodies(_segments(building, known_walls))
                        if body["b"] - body["a"] >= MIN_WALL]
        if named_bodies:
            thicknesses = sorted(body["t"] for body in named_bodies)
            reference_thickness = thicknesses[len(thicknesses) // 2]
            lengths = sorted(body["b"] - body["a"] for body in named_bodies)
            reference_length = lengths[len(lengths) // 4]
    for name in building.layers:
        if name in known_walls:
            continue
        # A layer the file itself puts to another use - a floor covering, a fill, a piece of
        # text - is not asked whether it is a wall. It is named here with the reason rather
        # than dropped: on 26-3 the geometry claimed `a_bu_floorcover_e_U1` with 390 pairs and
        # the drawing went from 220 walls to 484, because a carpet's edges are drawn as long
        # parallel lines and pair exactly like a wall's faces do.
        if name in skip:
            refused[name] = {"reason": "layer_is_not_structure", "segments": 0, "pairs": 0,
                             "network": 0}
            continue
        segs = _segments(building, {name})
        if len(segs) < 4:
            continue

        def _ends(body):
            """The four corners of a pair's two faces: where it can meet another pair."""
            points = []
            for face in body.get("faces") or ():
                pts = (face or {}).get("pts") or []
                if pts:
                    points.append(tuple(pts[0]))
                    points.append(tuple(pts[-1]))
            return points

        def _network(bodies):
            """The largest set of pairs that meet each other end to end."""
            ends = [_ends(body) for body in bodies]
            join = MERGE_GAP * 2.0
            parent = list(range(len(bodies)))

            def find(i):
                while parent[i] != i:
                    parent[i] = parent[parent[i]]
                    i = parent[i]
                return i

            for i in range(len(bodies)):
                for j in range(i + 1, len(bodies)):
                    meets = False
                    for p in ends[i]:
                        for q in ends[j]:
                            if abs(p[0] - q[0]) <= join and abs(p[1] - q[1]) <= join:
                                meets = True
                                break
                        if meets:
                            break
                    if meets:
                        a, b = find(i), find(j)
                        if a != b:
                            parent[b] = a
            groups = {}
            for index in range(len(bodies)):
                groups.setdefault(find(index), []).append(bodies[index])
            if not groups:
                return []
            return max(groups.values(), key=len)

        def acceptable(network):
            """Whether one network of pairs is structure. Returns the reason it is not."""
            if len(network) < max(3, min_pairs):
                return "network_too_small"
            # A wall run reaches across the drawing it walls; furniture is drawn at furniture
            # size. A bed's double border joins at its four corners exactly as a room's walls
            # do, and only its size separates it from a room.
            xs = [p[0] for body in network for p in _ends(body)]
            ys = [p[1] for body in network for p in _ends(body)]
            if not xs:
                return "no_geometry"
            if (max(xs) - min(xs)) < STRUCTURE_SPAN or (max(ys) - min(ys)) < STRUCTURE_SPAN:
                return "spans_less_than_%g_mm" % STRUCTURE_SPAN
            if len(segs) >= 5000 and len(network) < 0.005 * len(segs):
                return "too_few_pairs_for_a_survey"
            # Against the drawing's own walls, not against a number written here. On 03-FLOOR
            # the geometry claimed layer 4 - thirty pairs, 91 to 94 mm thick, 452 to 1,040 mm
            # long - while the file's walls on `WALL` are thicker and longer, and the drawing
            # went from 57 walls to 79. A claim at half the file's own wall thickness or half
            # its own shortest wall is a symbol, not structure.
            network_thicknesses = sorted(body["t"] for body in network)
            network_thickness = network_thicknesses[len(network_thicknesses) // 2]
            network_lengths = sorted(body["b"] - body["a"] for body in network)
            network_length = network_lengths[len(network_lengths) // 2]
            if reference_thickness and network_thickness < 0.5 * reference_thickness:
                return "thinner_than_the_drawings_own_walls"
            if reference_length and network_length < 0.5 * reference_length:
                return "shorter_than_the_drawings_own_walls"
            thicknesses = sorted(body["t"] for body in network)
            median = thicknesses[len(thicknesses) // 2]
            # A building is drawn to a few thicknesses. The window is a fifth of the median,
            # not a tenth: 375, 420, 445 and 491 mm are one wall thickness drawn by one hand,
            # and a tenth rejected the layer over the difference between 375 and 445.
            agree = sum(1 for t in thicknesses if abs(t - median) <= 0.2 * max(median, 1.0))
            if agree < 0.7 * len(thicknesses):
                return "thicknesses_disagree"
            return None

        bodies = [body for body in _bodies(segs) if body["b"] - body["a"] >= MIN_WALL]
        network = _network(bodies)
        why = acceptable(network)
        if why is not None:
            refused[name] = {"reason": why, "pairs": len(bodies), "network": len(network),
                             "segments": len(segs)}
            continue
        found[name] = len(network)
        rules[name] = "network"
        faces[name] = sorted({str(face.get("id")) for body in network
                              for face in (body.get("faces") or ())})
    found["_rules"] = rules
    if faces:
        found["_faces"] = faces
    if refused:
        found["_refused"] = refused
    return found


def _dimensions(drawing):
    """The dimensions a drawing states, and the chains they are drawn in.

    A chain is one line of dimension divided into segments: 1.75 + 1.75 + 1.30 + 0.50 + 2.65
    under one overall. The reader used to draw each dimension's block and keep none of it, so
    the number on the sheet was the only record. Each dimension now carries its own measurement
    and the two points it runs between, and dimensions that sit on one line are grouped into
    the chain the drawing means.
    """
    items = []
    raw = []
    for prim in drawing.prims:
        if prim.get("type") == "dimension":
            pts = prim.get("pts") or []
            if len(pts) >= 2:
                drawn = math.hypot(pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1])
                stated = prim.get("measure") or 0.0
                if drawn > 0.0 and stated > 0.0:
                    raw.append(drawn / stated)
    # The number a dimension states is in the drawing's own dimension unit, which need not be
    # the geometry's: one file states 3.50 for a 3,500 mm wall and another states 8,400 for the
    # same distance. The ratio is measured across the whole drawing and applied, so a stated
    # value is compared with the geometry in one unit instead of two.
    factor = 1.0
    if raw:
        raw.sort()
        median = raw[len(raw) // 2]
        for candidate in (1.0, 1000.0, 25.4, 10.0, 100.0, 0.001, 0.001 / 25.4):
            if abs(median - candidate) <= 0.01 * candidate:
                factor = candidate
                break
    for prim in drawing.prims:
        if prim.get("type") != "dimension":
            continue
        pts = prim.get("pts") or []
        if len(pts) < 2:
            continue
        (x1, y1), (x2, y2) = pts[0], pts[-1]
        angle = round(math.degrees(math.atan2(y2 - y1, x2 - x1)) % 180.0, 1)
        horizontal = min(angle, 180.0 - angle) <= 1.0
        line = prim.get("dim_line") or [x1, y1]
        offset = round(line[1] if horizontal else line[0], 1)
        along = (x1 + x2) / 2.0 if horizontal else (y1 + y2) / 2.0
        items.append({
            "id": f"DM{len(items) + 1:04d}",
            "start": [round(x1, 1), round(y1, 1)],
            "end": [round(x2, 1), round(y2, 1)],
            # The distance between the two points is what the dimension measures; group 42 is
            # what the drawing states on the sheet. Both are reported, and where they disagree
            # the drawing is saying something a reader must not overwrite.
            "measured_mm": round(math.hypot(x2 - x1, y2 - y1), 1),
            # A dimension that carries no stated value is an associative one: the drawing
            # computes it when it opens. That is not a mismatch, it is a number the file does
            # not hold, and the geometry is the only measurement there is.
            "stated_mm": round((prim.get("measure") or 0.0) * factor, 1) if prim.get("measure") else None,
            "stated_factor": factor,
            # Where the number on the sheet and the distance between the points disagree by more
            # than one per cent, one of them is wrong: an overridden dimension or a misdrawn one.
            # The difference is on the element so the sheet can mark it instead of hiding it.
            "stated_vs_measured_mm": (round((prim.get("measure") or 0.0) * factor
                                            - math.hypot(x2 - x1, y2 - y1), 1)
                                      if prim.get("measure") else None),
            "stated_mismatch": bool(prim.get("measure")) and (
                abs((prim.get("measure") or 0.0) * factor - math.hypot(x2 - x1, y2 - y1))
                > 0.01 * max(math.hypot(x2 - x1, y2 - y1), 1.0)),
            "angle": angle,
            "type": prim.get("dim_type"),
            "text": prim.get("text") or "",
            "layer": prim["layer"] or "(no layer)",
            "prims": [prim.get("id")] if prim.get("id") else [],
            "_offset": offset,
            "_along": along,
        })
    chains = {}
    for item in items:
        chains.setdefault((item["angle"], item["_offset"]), []).append(item)
    out = []
    for index, (key, members) in enumerate(sorted(chains.items(), key=lambda kv: (-len(kv[1]), kv[0])), start=1):
        members.sort(key=lambda m: m["_along"])
        chain_id = f"DC{index:02d}"
        measured = sum(m["measured_mm"] for m in members)
        longest = max((m["measured_mm"] for m in members), default=0.0)
        for position, member in enumerate(members, start=1):
            member["chain"] = chain_id
            member["position"] = position
        out.append({
            "id": chain_id,
            "angle": key[0],
            "offset": key[1],
            "segments": len(members),
            "measured_total_mm": round(measured, 1),
            "longest_mm": round(longest, 1),
            "layer": members[0]["layer"],
            "members": [m["id"] for m in members],
        })
    for item in items:
        item.pop("_offset", None)
        item.pop("_along", None)
    return items, out


def _axis_labels(drawing, axis_layers, grid, max_gap=None):
    """The bubbles a drawing numbers its grid with, tied to the grid line each one names.

    An axis is drawn three times: a dash-dot line across the plan, a circle at its end, and the
    number inside the circle. Read separately they are lines, circles and texts, and the sheet
    shows a grid with no names. Here each label is tied to its circle and to the grid line it
    sits on, so the number and the line are one thing.
    """
    if not axis_layers:
        return []
    labels = []
    circles = [prim for prim in drawing.prims
               if prim["type"] == "circle" and prim["layer"] in axis_layers and prim.get("r")]
    texts = [prim for prim in drawing.prims
             if prim["type"] == "text" and prim.get("text")
             and len((prim.get("text") or "").strip()) <= 4
             and prim["layer"] in axis_layers]
    for text_prim in texts:
        centre = (text_prim.get("pts") or [[0.0, 0.0]])[0]
        best, best_gap = None, None
        for circle in circles:
            circle_centre = circle.get("center") or (circle.get("pts") or [[0.0, 0.0]])[0]
            gap = math.dist(centre, circle_centre)
            if gap <= max(2.0 * (circle.get("r") or 0.0), 500.0) and (best_gap is None or gap < best_gap):
                best, best_gap = circle, gap
        anchor = (best.get("center") or (best.get("pts") or [[0.0, 0.0]])[0]) if best else centre
        line = None
        for candidate in grid:
            if candidate["o"] == "H":
                along, off = anchor[0], anchor[1]
                if not (candidate["a"] - 1.0 <= along <= candidate["b"] + 1.0):
                    continue
            else:
                along, off = anchor[1], anchor[0]
                if not (candidate["a"] - 1.0 <= along <= candidate["b"] + 1.0):
                    continue
            distance = abs(candidate["off"] - off)
            if max_gap is not None and distance > max_gap:
                continue
            if line is None or distance < line[1]:
                line = (candidate, distance)
        labels.append({
            "text": (text_prim.get("text") or "").strip(),
            "at": [round(centre[0], 1), round(centre[1], 1)],
            "bubble": [round(v, 1) for v in anchor] if best else None,
            "radius": round(best.get("r") or 0.0, 1) if best else None,
            "grid": {"o": line[0]["o"], "off": line[0]["off"]} if line else None,
            "layer": text_prim["layer"],
            "prims": [text_prim.get("id")] + ([best.get("id")] if best and best.get("id") else []),
        })
    return labels


def _loop_area(loops):
    """The area a set of closed loops encloses, in the drawing's own units squared.

    The signed shoelace, and the sign taken once at the end. Taking the absolute value of each
    edge's cross product instead throws away the sign that makes the terms cancel, so the total
    depends on where the shape sits relative to the origin and not on the shape: a 560 x 600
    plate 19 m out read 23.0 where its own area is 0.336, and moving a legend 1,000 units moved
    its area from 31,932.8 to 68,803.1. A number that changes when the shape is moved is not an
    area.
    """
    twice = 0.0
    for loop in loops or ():
        for (ax, ay), (bx, by) in zip(loop, loop[1:] + loop[:1]):
            twice += ax * by - bx * ay
    return abs(twice) / 2.0


def _concrete_areas(drawing):
    """A filled region the file closes: one HATCH record, its boundary, and the lines it drew.

    The identity is the record's own, not a geometric guess. The decoder names every line a hatch
    generated `{handle}/h0..n`, every boundary it emitted `{handle}/b0..n`, and records the record
    itself in `hatch.regions` - including the boundary of a hatch that returned before emitting it.
    Grouping by the handle cannot join a boundary to lines from another record: the handle is the
    record.

    What kind of body the region is, the file does not say without a thickness or an opening - a
    raft, a slab and a section through a wall are the same picture - so `kind` is null with the
    reason beside it, rather than a name that would read as a measurement.
    """
    hatch = getattr(drawing, "hatch", None)
    if not hatch:
        hatch = (getattr(drawing, "meta", None) or {}).get("hatch") or {}
    regions = hatch.get("regions") or []
    if not regions:
        return []
    id_of = {}
    where_of = {}
    for prim in drawing.prims:
        handle = prim.get("handle")
        if handle:
            id_of[handle] = prim.get("id")
            where_of[handle] = (prim.get("layout") or "",
                                prim.get("space") or "model")
    areas = []
    # A fill's identity is its record AND its place. A block that carries a HATCH and is placed
    # twenty times emits twenty fills with the same handle at twenty places, and every one of them
    # is a real fill; the same record reached twice down two paths is the same fill twice. The key
    # is the handle together with the boundary's own coordinates, so a placement is kept and a
    # double walk is not.
    _seen_handles = {}
    _repeated = 0
    for index, region in enumerate(regions, start=1):
        lines = [id_of[h] for h in region.get("line_handles") or () if h in id_of]
        boundaries = [id_of[h] for h in region.get("boundary_handles") or () if h in id_of]
        loops = region.get("loops") or []
        # A fill that drew its pattern lines returned before it emitted its boundary, so 37 of
        # 26-3's fills have lines and no boundary handle. The loops are the boundary, and they
        # are in the record either way: skipping the region because no primitive was emitted for
        # it threw away an area the file states.
        if not lines and not boundaries and not loops:
            continue
        twice_area = _loop_area(loops)
        _place = tuple(sorted((round(x, 1), round(y, 1))
                              for loop in (region.get("loops") or []) for x, y in loop))
        _key = (region.get("handle"), _place)
        if _key in _seen_handles:
            _repeated += 1
            continue
        _seen_handles[_key] = True
        _sheet_of = region.get("layout") or ""
        _space_of = region.get("space") or "model"
        if not _sheet_of:
            for _handle in (region.get("boundary_handles") or []) + (region.get("line_handles") or []):
                if _handle in where_of:
                    _sheet_of, _space_of = where_of[_handle]
                    break
        areas.append({"id": f"CA{index:03d}",
                      "hatch": region.get("handle"),
                      "kind": None,
                      "kind_reason": ("the record states a filled region and no thickness and no "
                                      "opening: a raft, a slab and a section through a wall are "
                                      "the same picture here"),
                      "layer": region.get("layer"),
                      # Which sheet the fill is drawn on. The same loop is drawn on five sheets -
                      # a legend drawn once per sheet - and a total across sheets counts one fill
                      # five times: 36 of 26-3's 242 loops repeat across sheets, worth 318,922.5
                      # of the 540,048.3 that a single total printed.
                      "sheet": _sheet_of,
                      "space": _space_of,
                      "pattern": region.get("pattern"),
                      # The exact area and the printed one: a total summed over rounded rows
                      # is off by the rounding of every row, and 650.7 against 650.9 read as a
                      # disagreement about the drawing when it was a disagreement about where
                      # the rounding happened. Sum `area_exact`; print `area`.
                      # Three decimals, not one: rounding to a tenth turned 27 of 26-3's fills
                      # into a measured 0.0 - a 0.0093 unit fill read as no fill at all, which is
                      # an absent value written as a measured one. A loop that truly encloses
                      # nothing says so instead of carrying a zero.
                      "area": (round(twice_area, 3) if twice_area else None),
                      "area_exact": twice_area,
                      "area_absent_reason": (None if twice_area else
                                             "the loop encloses no area: its points are collinear "
                                             "or repeated"),
                      "area_unit": "drawing units squared",
                      "boundary": loops,
                      # A record that states no boundary is a fill with nothing to be the fill
                      # of. It is still a region, and it says so here rather than going quiet.
                      "boundary_stated": bool(loops),
                      "prims": [pid for pid in boundaries if pid],
                      "hatch_prims": [pid for pid in lines if pid]})
    _concrete_areas.repeated = _repeated
    return areas


def _wall_hatches(drawing, walls):
    """The fill inside each wall, tied to the wall it fills.

    A wall is drawn as two faces and the space between them is hatched. The fill was read (5,001
    lines on 26-3) and then sat in the model on its own, so a sheet could not tell a hatched wall
    from an unhatched one. Each wall now names the fill primitives inside it.
    """
    fills = [prim for prim in drawing.prims
             if prim.get("fill") or prim.get("pattern") is not None]
    if not fills or not walls:
        return {}
    found = {}
    for wall in walls:
        (x1, y1), (x2, y2) = wall["start"], wall["end"]
        length = math.hypot(x2 - x1, y2 - y1)
        if length <= 0.0:
            continue
        # The wall's own frame: along its axis and across it. The box was axis-aligned, so on a
        # wall that does not run with the axes it was not the wall's band at all - it was a
        # rectangle that could take in the fill of its neighbour and drop its own.
        ux, uy = (x2 - x1) / length, (y2 - y1) / length
        half = (wall.get("thickness") or 0.0) / 2.0 + 1.0
        inside = []
        for prim in fills:
            points = prim.get("pts") or ()
            if not points:
                continue
            along = [(px - x1) * ux + (py - y1) * uy for px, py in points]
            across = [abs(-(px - x1) * uy + (py - y1) * ux) for px, py in points]
            if any(d > half for d in across):
                continue
            # The fill has to run along the wall, not merely touch its band: a line of the floor's
            # hatch crosses the band on its way past. A fill that reaches the wall's end and is
            # clipped there is the wall's, which is why this asks for an overlap with the wall's
            # length and not for every point to fall inside it.
            if max(along) < -1.0 or min(along) > length + 1.0:
                continue
            inside.append(prim.get("id"))
        if inside:
            found[wall["id"]] = [pid for pid in inside if pid]
    return found


def _rooms_bound_by(rooms, walls, tol=1.5):
    """Which walls' faces lie on each room's boundary.

    A room is closed out of the wall faces, so the faces that bound it are a fact about the
    drawing, not an inference: each boundary segment is matched to the faces that run along it.
    Without this the page can draw a room but cannot say which walls make it.
    """
    for room in rooms:
        boundary = room.get("boundary") or []
        found = []
        for (ax, ay), (bx, by) in zip(boundary, boundary[1:]):
            length = math.hypot(bx - ax, by - ay)
            if length <= 0.0:
                continue
            ux, uy = (bx - ax) / length, (by - ay) / length
            for wall in walls:
                for face in (wall.get("face_left"), wall.get("face_right")):
                    if not face or len(face) < 2:
                        continue
                    (fx1, fy1), (fx2, fy2) = face[0], face[-1]
                    d1 = abs(-(fx1 - ax) * uy + (fy1 - ay) * ux)
                    d2 = abs(-(fx2 - ax) * uy + (fy2 - ay) * ux)
                    if d1 > tol or d2 > tol:
                        continue
                    t1 = (fx1 - ax) * ux + (fy1 - ay) * uy
                    t2 = (fx2 - ax) * ux + (fy2 - ay) * uy
                    overlap = min(max(t1, t2), length) - max(min(t1, t2), 0.0)
                    if overlap >= 0.5 * length and wall["id"] not in found:
                        found.append(wall["id"])
        room["walls"] = found
    return rooms


def _axis_walls(segs):
    """Walls read from a single line each, when the drawing carries no second face.

    A plan drawn with one line per wall has no thickness anywhere in it. Reading that as zero
    walls hides a building; inventing a thickness would put a number on the sheet that the
    drawing never stated. So each line becomes a wall with its axis and no thickness, marked
    axis_only and given the reason, and it is counted apart from the measured walls.
    """
    # A line on a layer the file names for walls is a wall, whatever it is short of: a return
    # 300 mm long is still a wall. Only a tick shorter than a hand's width is dropped, and the
    # length that was kept is printed on the wall itself so nobody has to take it on trust.
    pieces = [{"layer": seg["layer"], "o": seg["o"], "off": seg["off"],
               "a": seg["a"], "b": seg["b"], "t": 0.0,
               "f1": seg["off"], "f2": seg["off"], "faces": [seg["prim"]]}
              for seg in segs if seg["b"] - seg["a"] >= 100.0]
    bodies = _merge_axis(pieces)
    walls = []
    for body in bodies:
        if body["o"] == "H":
            start, end = (body["a"], body["off"]), (body["b"], body["off"])
            axis = [[round(body["a"], 1), round(body["off"], 1)],
                    [round(body["b"], 1), round(body["off"], 1)]]
        else:
            start, end = (body["off"], body["a"]), (body["off"], body["b"])
            axis = [[round(body["off"], 1), round(body["a"], 1)],
                    [round(body["off"], 1), round(body["b"], 1)]]
        walls.append({
            "id": f"A{len(walls) + 1:03d}",
            "start": [round(start[0], 1), round(start[1], 1)],
            "end": [round(end[0], 1), round(end[1], 1)],
            "axis": axis, "face_left": None, "face_right": None,
            "thickness": None, "thickness_reason": "not_in_source",
            "length": round(body["b"] - body["a"], 1), "layer": body["layer"],
            # Which way the wall runs, as a number a reader can sort by: 0 is along x, 90 along
            # y. A wall read as one line has no thickness, but it always has a direction.
            "angle_deg": 0.0 if body["o"] == "H" else 90.0,
            "form": "axis_only", "kind": "wall",
            "prims": [p.get("id") for p in body["faces"] if p.get("id")],
        })
    return walls


PLOT_SCALES = (10, 20, 25, 50, 100, 200, 500, 1000)


class _Scaled:
    """The same drawing at a plot scale, so a 1:100 sheet is read at the size it represents.

    A drawing laid out for a sheet is drawn at 1:100: every wall in it is a hundredth of the
    building. Read as drawn, its walls are 2.5 mm thick, which is below anything a wall can be,
    and the file reads as having no walls at all. Scaling is applied to the geometry only, once,
    and the factor is reported with the evidence that chose it.

    Paper space is not scaled. A sheet laid out at 1:100 is drawn at the size it is printed: its
    title block is 851 mm wide because the paper is 851 mm wide, not because the building is
    85,100 mm wide. Multiplying the sheet by the plot scale turns an 851 mm title into an 85 m
    one, and every number measured off the sheet - a room area read from a printed plan among
    them - comes out wrong by the factor squared. Model space is the only thing the factor is
    about.
    """

    def __init__(self, drawing, factor: float):
        self._drawing = drawing
        self.factor = factor
        prims = []
        self.paper_prims_left_alone = 0
        for prim in drawing.prims:
            if prim.get("space") == "paper":
                # The sheet is at print size already. It travels unchanged, and it is counted so
                # a page can say how much of this drawing the scale did not touch.
                self.paper_prims_left_alone += 1
                prims.append(dict(prim))
                continue
            big = dict(prim)
            big["pts"] = [[p[0] * factor, p[1] * factor] + list(p[2:]) for p in (prim.get("pts") or ())]
            for key in ("center", "insertion_pt", "align_pt", "dim_line"):
                if prim.get(key):
                    big[key] = [prim[key][0] * factor, prim[key][1] * factor]
            for key in ("r", "width", "depth", "height"):
                if isinstance(prim.get(key), (int, float)):
                    big[key] = prim[key] * factor
            prims.append(big)
        self.prims = prims

    def __getattr__(self, name):
        return getattr(self._drawing, name)


def _span(prim):
    pts = prim.get("pts") or []
    if len(pts) < 2:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return max(max(xs) - min(xs), max(ys) - min(ys))


def _plot_scale(drawing) -> dict:
    """The scale this drawing is laid out at, from two signals that have to agree.

    One signal is not evidence. A thin pair of parallel lines can be a wall at 1:100 or a
    symbol at 1:1, and the only way to tell is a second, independent measurement: the door
    symbols, whose leaf is a metre wide on site whatever the sheet says. When the two signals
    do not agree the drawing is not rescaled - a wrong factor multiplies every number on the
    sheet - and the disagreement is written out with every number that took part in it.
    """
    # The unit is decided once, in the drawing, and applied there. This function reads that
    # decision; it does not take a second one. When the two disagreed the plan's factor was
    # used for recognition and the drawing's for everything drawn, and a 36 m plan came out on
    # a sheet 0.25 m wide.
    units_detail = drawing.meta.get("units_detail") or {}
    units_bit = {"units_source": units_detail.get("source") or "file_header",
                 "units_derived_from_walls": bool(units_detail.get("derived_from_walls")),
                 "units_unresolved": bool(units_detail.get("unresolved")),
                 "units_applied_mm": units_detail.get("applied_mm"),
                 "units_declared_mm": units_detail.get("declared_mm")}
    roles = {name: state.get("role") for name, state in drawing.layers.items()}
    wall_layers = {name for name, role in roles.items() if role == "wall"}
    door_layers = {name for name, role in roles.items() if role == "door"}
    window_layers = {name for name, role in roles.items() if role == "window"}
    if not wall_layers:
        return {"factor": 1.0, "source": "no_layer_is_named_for_walls", "signals": {},
                "assumed_unit": None, **units_bit}
    building = _BuildingOnly(drawing)
    cut = {name for name in wall_layers if _is_cut(name)} or wall_layers
    segs = _segments(building, cut)
    if len(segs) < 8:
        return {"factor": 1.0, "source": "too_little_wall_linework", "signals": {},
                "assumed_unit": None, **units_bit}
    walls, _plates, _bodies = _walls(segs)
    if walls:
        thickness = sorted(w["thickness"] for w in walls if w.get("thickness"))
        return {"factor": 1.0, "source": "walls_already_paired_at_file_scale",
                "assumed_unit": None, **units_bit,
                "signals": {"thickness_median": (round(thickness[len(thickness) // 2], 1)
                                                 if thickness else None),
                            "walls": len(walls)}}

    def at(factor):
        scaled = [dict(seg, a=seg["a"] * factor, b=seg["b"] * factor,
                       off=seg["off"] * factor) for seg in segs]
        found, _p, _b = _walls(scaled)
        thickness = sorted(w["thickness"] for w in found if w.get("thickness"))
        return found, (thickness[len(thickness) // 2] if thickness else None)

    units = _units_from_geometry(drawing, at)
    signals = {}
    thickness_ok, door_ok, window_ok, storey_ok = [], [], [], []
    for factor in PLOT_SCALES:
        found, median = at(factor)
        entry = {"walls": len(found), "thickness_median_mm": round(median, 1) if median else None}
        signals[f"x{factor}"] = entry
        if len(found) >= 4 and median and T_MIN <= median <= T_MAX:
            thickness_ok.append(factor)
        # The door is measured where it is cut into a wall, not from the symbols on its layer:
        # a door layer carries swing marks, jambs and tiny ticks whose median wanders with the
        # factor instead of with the door, and a signal that wanders will agree with anything.
        scaled = _Scaled(building, factor)
        hosted = _attach_hosts(found, _doors(scaled, door_layers))
        door_widths = sorted(o["width"] for o in hosted
                             if o.get("kind") == "door" and o.get("host") and o.get("width"))
        if door_widths:
            door_median = door_widths[len(door_widths) // 2]
            entry["door_opening_median_mm"] = round(door_median, 1)
            entry["door_openings_hosted"] = len(door_widths)
            if 750.0 <= door_median <= 1300.0:
                door_ok.append(factor)
        else:
            entry["door_opening_median_mm"] = None
            entry["door_openings_hosted"] = 0
        window_widths = sorted(_span(prim) * factor for prim in building.prims
                               if prim["layer"] in window_layers
                               and prim["type"] in ("poly", "line", "insert")
                               and _span(prim))
        if window_widths:
            window_median = window_widths[len(window_widths) // 2]
            entry["window_median_mm"] = round(window_median, 1)
            if 600.0 <= window_median <= 3000.0:
                window_ok.append(factor)
        # A level marker is a height the drawing states; the gap between two of them is a
        # storey, and a storey is 2.4 to 6 m whatever the sheet says.
        gaps = _level_gaps(building)
        if gaps:
            storey = gaps[len(gaps) // 2] * factor
            entry["storey_mm"] = round(storey, 1)
            if 2400.0 <= storey <= 6000.0:
                storey_ok.append(factor)

    # At least three measurements that know nothing about each other have to land on one
    # factor, and none of them may point elsewhere: two out of three is not a decision, and a
    # wrong factor multiplies every number on the sheet.
    bands = {"thickness": thickness_ok, "door": door_ok, "window": window_ok, "storey": storey_ok}
    available = {name: band for name, band in bands.items() if band}
    agreed = [f for f in PLOT_SCALES if all(f in band for band in available.values())]
    base = {"signals": signals, "thickness_band": thickness_ok, "door_band": door_ok,
            "window_band": window_ok, "storey_band": storey_ok,
            "signals_available": sorted(available), **units}
    if units_bit["units_unresolved"]:
        # A file whose header and walls disagree about the unit is not rescaled and not
        # measured: a wrong factor multiplies every number on the sheet.
        return dict(base, factor=1.0, plot_scale_value=1.0, ambiguous=True,
                    source="units_unresolved", **units_bit)
    if len(available) >= 3 and len(agreed) == 1:
        adopted = float(agreed[0])
        declared = float(drawing.meta.get("scale_mm") or 1.0)
        assumed = units.get("assumed_unit")
        if assumed and declared and abs(assumed / declared - adopted) < 1e-6:
            # The same factor, two names: when it is exactly the unit the geometry chose, it is
            # a unit correction and not a sheet scale, and calling it 1:1000 would be a wrong
            # name on a right number.
            return dict(base, factor=adopted, plot_scale_value=1.0,
                        source="unit_from_geometry", ambiguous=False)
        return dict(base, factor=adopted, plot_scale_value=adopted,
                    source="three_signals_agree", ambiguous=False)
    if not available:
        return dict(base, factor=1.0, plot_scale_value=1.0, ambiguous=True,
                    source="no_signal_lands", **units_bit)
    return dict(base, factor=1.0, plot_scale_value=1.0, ambiguous=True,
                source="signals_do_not_agree", **units_bit)


UNITS_MM = (1.0, 10.0, 25.4, 304.8, 1000.0)


def _units_from_geometry(drawing, at) -> dict:
    """Which unit the geometry is drawn in, measured rather than believed.

    The header's $INSUNITS is a claim: the same museum model arrived twice, once declaring
    inches and once metres, and the two copies read differently. A unit is confirmed when the
    drawing's own wall faces land in the thickness band at that unit and nowhere else. The
    table is reported whether or not the header wins, so a caller can see what was tried.
    """
    declared = float(drawing.meta.get("scale_mm") or 1.0)
    table = {}
    for unit in UNITS_MM:
        factor = unit / declared if declared else 1.0
        found, median = at(factor)
        table[f"{unit:g}"] = {"walls": len(found),
                              "thickness_median_mm": round(median, 1) if median else None,
                              "qualifies": bool(len(found) >= 4 and median and T_MIN <= median <= T_MAX)}
    qualifying = [float(k) for k, row in table.items() if row["qualifies"]]
    if not qualifying or declared in qualifying:
        return {"units_source": "file_header", "assumed_unit": None,
                "declared_unit_mm": declared, "units_evidence": table}
    if len(qualifying) == 1:
        return {"units_source": "geometry", "assumed_unit": qualifying[0],
                "declared_unit_mm": declared, "units_evidence": table}
    return {"units_source": "ambiguous", "assumed_unit": None,
            "declared_unit_mm": declared, "units_evidence": table}


def _level_gaps(drawing) -> list:
    """Storey heights from the level markers a drawing states, in the drawing's own numbers."""
    import re as _re
    values = set()
    for prim in drawing.prims:
        text = prim.get("text") or prim.get("value") or prim.get("name") or ""
        if not isinstance(text, str):
            continue
        for match in _re.finditer(r"[+-]\s?(\d{1,2})[.,](\d{1,2})\b", text):
            values.add(float(f"{match.group(1)}.{match.group(2)}"))
    ordered = sorted(values)
    return [round(b - a, 3) for a, b in zip(ordered, ordered[1:]) if b - a > 0.05]


def _level_annotations(drawing) -> list:
    """Every text on the drawing that states an elevation, with the value it states.

    A drawing says its storeys in its own words - +18.00, ±0.000, +9.00 above sea level - and
    the reader had one hard-coded "Level 1" while the file carried dozens of elevations. Each
    one is named here with the number it states, where it stands and which space it is in, so
    a page can draw them and a count can say how many the file carries.
    """
    import re as _re
    marks = []
    pattern = _re.compile(r"([\u00b1+\-])\s?(\d{1,3})[.,](\d{1,3})")
    # A contact line carries a signed number too - "Tel: +84.4.7667475" read as an elevation of
    # 84.4 m and a telephone number became a storey. A line that names a telephone, a fax or a
    # mail address states no level, whatever numbers are in it.
    contact = _re.compile(r"(\b(tel|fax|phone|email|e-mail|mobile|www)\b|@)", _re.I)
    _level_named = _re.compile(r"\bLevel\s*([0-9]+)", _re.I)
    for prim in drawing.prims:
        if prim.get("type") != "text":
            continue
        text = (prim.get("text") or "").strip()
        if not text or contact.search(text):
            continue
        _named = _level_named.search(text)
        found = list(pattern.finditer(text))
        if not found or len(found) > 3:
            continue
        pts = prim.get("pts") or [(0.0, 0.0)]
        for index, match in enumerate(found):
            sign = -1.0 if match.group(1) == "-" else 1.0
            value = sign * float(f"{match.group(2)}.{match.group(3)}")
            # One line can state two elevations - "+-0.000 = +9.00 above sea level" - and
            # taking the first and dropping the second loses the level the line is about.
            # A level annotation states its elevation in metres ("+7.660") and every other
            # length in this reader is in millimetres. A field called `elevation` holding
            # 7.66 where the drawing meant 7660 is the field that put a 7.66 m building on the
            # page: the name now says the unit and the number is the unit it says.
            marks.append({"text": text[:80], "elevation_mm": round(value * 1000.0, 1),
                          "at": [round(pts[0][0], 1), round(pts[0][1], 1)],
                          "layer": prim.get("layer"), "space": prim.get("space") or "model",
                          "id": prim.get("id"), "of": len(found), "index": index + 1,
                          # A level states its own name when the text names one; when it does
                          # not, it is called what it is - an unnamed level with this elevation -
                          # and never given a name the reader made up.
                          "name": (f"Level {_named.group(1)}" if _named else "unnamed_level"),
                          "name_source": "stated" if _named else "none"})
    return marks


def _merge_axis(pieces):
    """Collinear wall lines that meet are one wall, with no length floor applied.

    _merge drops anything shorter than a wall body, which is right for a face pair - a 200 mm
    pair is a symbol - and wrong for a wall line: a single-line drawing's walls are as long as
    they are, and the length is reported rather than used as a filter.
    """
    bodies = [dict(b) for b in pieces]
    changed = True
    while changed:
        changed = False
        kept = []
        for body in sorted(bodies, key=lambda b: (b["layer"], b["o"], b["off"], b["a"])):
            target = None
            for other in kept:
                if other["layer"] != body["layer"] or other["o"] != body["o"]:
                    continue
                if abs(other["off"] - body["off"]) > 15.0:
                    continue
                if (abs(other["b"] - body["a"]) <= 25.0) or (abs(other["a"] - body["b"]) <= 25.0):
                    target = other
                    break
            if target is None:
                kept.append(body)
                continue
            target["a"] = min(target["a"], body["a"])
            target["b"] = max(target["b"], body["b"])
            changed = True
        bodies = kept
    unique = []
    for body in bodies:
        if not any(kept["layer"] == body["layer"] and kept["o"] == body["o"]
                   and abs(kept["off"] - body["off"]) <= 5.0
                   and abs(kept["a"] - body["a"]) <= 5.0
                   and abs(kept["b"] - body["b"]) <= 5.0 for kept in unique):
            unique.append(body)
    return unique


def _wall_length(wall: dict) -> float | None:
    """A wall's length, from the geometry the wall was read as; None when it cannot be measured.

    Three kinds of wall reach the pier test and only one of them arrives carrying `length`: a
    straight wall read from two faces carries `start` and `end`, a wall read out of a model
    carries the `path` its centreline runs along, and a curved wall carries a radius and the
    arcs it was measured over and neither of the other two. Reading `wall["length"]` here
    stopped every IFC read on 24 December with `KeyError: 'length'` (ifc43-infra-bridge), and a
    curved wall would have done the same on any DXF that has one. So the length is derived from
    the wall itself, and a wall it cannot be derived for is not called a pier - it is counted.
    """
    length = wall.get("length")
    if length:
        return float(length)
    start, end = wall.get("start"), wall.get("end")
    if start and end:
        return math.hypot(end[0] - start[0], end[1] - start[1])
    path = wall.get("path") or ()
    if len(path) >= 2:
        return sum(math.hypot(path[i + 1][0] - path[i][0], path[i + 1][1] - path[i][1])
                   for i in range(len(path) - 1))
    return None


def _split_piers(walls: list) -> tuple:
    """Walls, the piers taken out of them, and the walls the test could not run on.

    A body whose length is not twice its thickness is a pier, not a wall: 700 mm long and
    600 mm thick is a column in every structural drawing, and counting it as a wall puts a
    concrete pier into a masonry take-off. The threshold is a named parameter with its reason,
    the accepted band in design is 2 to 3, and 2 is the one that catches the near-square
    element; what it takes out is listed by name rather than dropped.

    The third list is the part that has to exist: a wall whose length cannot be measured is
    not a pier and is not silently kept either - it is returned so the caller can print it.
    """
    piers, unmeasured = [], []
    for wall in walls:
        if not wall.get("thickness"):
            continue
        length = _wall_length(wall)
        if length is None:
            unmeasured.append(wall)
        elif length / wall["thickness"] < WALL_ASPECT:
            piers.append(wall)
    if not piers:
        return walls, piers, unmeasured
    taken = {id(wall) for wall in piers}
    return [wall for wall in walls if id(wall) not in taken], piers, unmeasured


def openings_with_no_wall(openings):
    """The openings no wall holds, counted and named by the handles they were read from.

    Both entry points answer this through one function: the model named the eleven by their ids
    and the plan counted them without names, and two payloads of the same fact are a disagreement
    the test that compares the doors cannot tell from a wrong number.
    """
    loose = [o for o in openings if not o.get("host")]
    return {"count": len(loose),
            "width_mm": round(sum(o.get("width") or 0.0 for o in loose), 1),
            "named": [{"kind": o.get("kind"), "width_mm": o.get("width"),
                       "center": o.get("center"),
                       "handles": o.get("prim_handles") or []} for o in loose]}


def _debt_line(unclassified: int) -> str:
    """The sentence left in the tree for whoever reads this code in a week.

    It is built from the count, not written beside it: a sentence that says 235 while the counter
    says 240 is worse than no sentence, because it reads like a decision somebody took.
    """
    return (f"coverage {unclassified} unclassified short segments, on wall layers, length == wall "
            "thickness - classification pending; they stay in the denominator")


def _reference_check(drawing, walls):
    """The walls against the drawing's own linework, both directions, with the tolerance named.

    Two questions, because they fail differently: coverage asks how much drawn line has a wall
    beside it (ink with no wall), and precision asks how many wall faces have a drawn line beside
    them (a wall with no ink). One number alone tells half the story, so both are printed with the
    tolerance they were measured at - and the tolerance moves, so a number without its tolerance is
    not a number.

    The reference is the drawing's own linework on the wall layers, not the wall-building rule:
    what is under test is the pairing, so the lines it pairs are the yardstick.
    """
    import os

    tolerance = float(os.environ.get("CONTINUUM_REFERENCE_TOLERANCE_MM", 50.0))
    layers = {wall.get("layer") for wall in walls if wall.get("layer")}
    segments = []
    direct = []
    block_ink = {"segments": [], "layers": {}, "blocks": set()}
    for prim in getattr(drawing, "prims", ()):
        if (prim.get("layer") or "") not in layers:
            continue
        # Model space only: the sheet carries the same layers as a legend, and a legend's line has
        # no wall beside it on purpose. Counting it made coverage a fraction of a set that was a
        # third sheet.
        # Paper space is the sheet, and a legend's line has no wall beside it on purpose. Anything
        # else is the drawing: a file that never states a space leaves it unset, and reading
        # "unset" as "not model space" emptied the reference for every drawing that does - 32 of 49
        # came back with no coverage at all, on files whose wall layers held 138 lines.
        if (prim.get("space") or "") == "paper":
            continue
        pts = prim.get("pts") or []
        if prim.get("type") in ("line", "poly") and len(pts) >= 2:
            pieces = list(zip(pts, pts[1:]))
            segments.extend(pieces)
            # A block's own geometry is its own drawing, not wall ink the reading left out, so
            # the classification below is over the drawing's direct linework only.
            if "/" not in str(prim.get("handle") or ""):
                direct.extend(pieces)
            else:
                # Kept, not dropped: some drawings draw each wall once inside a block and insert
                # it, so their only wall ink is block-expanded and excluding it left the
                # denominator at zero - ten drawings with walls and no coverage. It is used as a
                # fallback only when there is no direct ink at all, and it is marked when used.
                _block_handle = str(prim.get("handle") or "")
                block_ink["segments"].extend((a, b, prim.get("layer") or "") for a, b in pieces)
                block_ink["layers"][prim.get("layer") or ""] = (
                    block_ink["layers"].get(prim.get("layer") or "", 0) + len(pieces))
                block_ink["blocks"].add(_block_handle.split("/", 1)[0])

    # The file's own ink, on any layer: without it "no linework on the wall layers" reads as an
    # empty file, and 23 of the 45 local drawings came back that way with 51,945 lines in one of
    # them. The number says which of the two it is.
    ink_in_the_file = sum(len(p.get("pts") or ()) - 1
                          for p in getattr(drawing, "prims", ())
                          if p.get("type") in ("line", "poly") and len(p.get("pts") or ()) >= 2
                          and (p.get("space") or "") != "paper")

    def point_to_segment(point, a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = dx * dx + dy * dy
        t = 0.0 if length == 0 else max(0.0, min(1.0, ((point[0] - a[0]) * dx
                                                      + (point[1] - a[1]) * dy) / length))
        return math.hypot(point[0] - (a[0] + dx * t), point[1] - (a[1] + dy * t))

    faces = []
    for wall in walls:
        (x1, y1), (x2, y2) = wall["start"], wall["end"]
        half = (wall.get("thickness") or 0.0) / 2.0
        length = math.hypot(x2 - x1, y2 - y1) or 1.0
        nx, ny = -(y2 - y1) / length, (x2 - x1) / length
        faces.append(((x1 + nx * half, y1 + ny * half), (x2 + nx * half, y2 + ny * half)))
        faces.append(((x1 - nx * half, y1 - ny * half), (x2 - nx * half, y2 - ny * half)))

    direct_set = set(direct)
    covered = 0
    for a, b in segments:
        middle = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
        if any(point_to_segment(middle, f0, f1) <= tolerance for f0, f1 in faces):
            covered += 1

    precise = 0
    hausdorff = 0.0
    hausdorff_face = None
    for index, (a, b) in enumerate(faces):
        worst = 0.0
        for step in range(11):
            point = (a[0] + (b[0] - a[0]) * step / 10.0, a[1] + (b[1] - a[1]) * step / 10.0)
            worst = max(worst, min(point_to_segment(point, s0, s1) for s0, s1 in segments))
        if worst > hausdorff:
            # The one face furthest from any drawn line: the Hausdorff distance from the model's
            # faces to the ink, which is a per-file number and not only a per-column one.
            hausdorff = worst
            hausdorff_face = index
        if worst <= tolerance:
            precise += 1

    # The short segments nobody has classified yet, counted and named rather than dropped. Their
    # lengths are the wall thicknesses (50, 100, 120, 150, 200, 240, 250, 290 on 26-3) and they sit
    # only on wall layers, so they are wall ink rather than debris - but tying them to a wall or an
    # opening is a piece of work this build has not done. They stay in the denominator.
    cap_length_mm, cap_position_mm = 20.0, 50.0
    short = end_caps = fragments = unclassified = 0
    excluded_direct = set()
    for a_seg, b_seg in direct:
        length = math.hypot(b_seg[0] - a_seg[0], b_seg[1] - a_seg[1])
        if length >= 300.0:
            continue
        short += 1
        if length <= 1.0:
            fragments += 1
            excluded_direct.add((a_seg, b_seg))
            continue
        is_cap = False
        for wall in walls:
            thickness = wall.get("thickness") or 0.0
            if not thickness or abs(length - thickness) > cap_length_mm:
                continue
            (x1, y1), (x2, y2) = wall["start"], wall["end"]
            half = thickness / 2.0
            axis = math.hypot(x2 - x1, y2 - y1) or 1.0
            nx, ny = -(y2 - y1) / axis, (x2 - x1) / axis
            f1 = ((x1 + nx * half, y1 + ny * half), (x2 + nx * half, y2 + ny * half))
            f2 = ((x1 - nx * half, y1 - ny * half), (x2 - nx * half, y2 - ny * half))
            if (min(point_to_segment(a_seg, *f1), point_to_segment(a_seg, *f2)) <= cap_position_mm
                    and min(point_to_segment(b_seg, *f1), point_to_segment(b_seg, *f2))
                    <= cap_position_mm):
                is_cap = True
                break
        if is_cap:
            end_caps += 1
            excluded_direct.add((a_seg, b_seg))
        else:
            unclassified += 1

    return {
        "tolerance_mm": tolerance,
        "pending": {
            "unclassified_short_segments": unclassified,
            "of_short_segments": short,
            "end_caps": end_caps,
            "zero_length_fragments": fragments,
            "rule": ("an end cap is a segment whose length is a wall's thickness within "
                     f"{cap_length_mm:g} mm and whose ends both lie within {cap_position_mm:g} mm "
                     "of that wall's two faces; the rest are unclassified"),
            "debt": _debt_line(unclassified),
        },
        "tolerance_source": ("CONTINUUM_REFERENCE_TOLERANCE_MM"
                             if os.environ.get("CONTINUUM_REFERENCE_TOLERANCE_MM") else "default"),
        "report": _report_coverage(segments, direct_set, excluded_direct, faces, tolerance,
                                   end_caps, fragments, block_ink=block_ink,
                                   walls_count=len(walls), ink_in_the_file=ink_in_the_file),
        "coverage": {"raw": True, "for_reporting": False,
                     "drawn_segments": len(segments), "with_a_wall_face": covered,
                     "percent": round(100.0 * covered / len(segments), 1) if segments else None,
                     "question": "how much drawn line has a wall beside it"},
        "hausdorff": {"mm": round(hausdorff, 1), "face": hausdorff_face, "faces": len(faces),
                      "tolerance_mm": tolerance,
                      "question": ("the furthest any point of a wall face is from the nearest "
                                   "drawn line - a per-file number, not a per-column one")},
        "precision": {"walls": len(walls), "within_tolerance": precise,
                      "faces_within_tolerance": precise, "faces": len(faces),
                      "question": "how many wall faces have a drawn line beside them"},
        "note": ("both numbers are quoted with tolerance_mm; a number without its tolerance is "
                 "not a number"),
    }


def _report_coverage(segments, direct_set, excluded_direct, faces, tolerance,
                     end_caps, fragments, block_ink=None, walls_count=None,
                     ink_in_the_file=None):
    """The one number a report quotes, and the raw count it is derived from.

    Two numbers describe coverage on 26-3 and they are not interchangeable: 401/1,285 is every
    segment the drawing draws, 371/906 is the same drawing with the segments nobody has classified
    taken out of the denominator (end caps, zero-length fragments, and a facade stand's own block
    geometry). Quoting the raw count beside the derived one is how one gets read as the other, so
    the derived one is named here as the report's, with its subtraction written out, and the raw
    count carries `for_reporting: False`.
    """
    def on_a_face(a, b):
        middle = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
        return any(_point_to_segment(middle, f0, f1) <= tolerance for f0, f1 in faces)

    excluded = [(a, b) for a, b in segments
                if (a, b) not in direct_set or (a, b) in excluded_direct]
    block_parts = sum(1 for seg in segments if seg not in direct_set)
    covered_all = sum(1 for a, b in segments if on_a_face(a, b))
    covered_excluded = sum(1 for a, b in excluded if on_a_face(a, b))
    denominator = len(segments) - len(excluded)
    covered = covered_all - covered_excluded
    ink_from_blocks = False
    ink_from_blocks_layers = None
    ink_from_blocks_count = None
    not_measured_pattern = False
    import re as _re
    _pattern = _re.compile(r"PATT|PATTERN|HATCH", _re.I)
    if not denominator and block_ink and block_ink.get("segments"):
        # Every drawn line on a wall layer came out of a block, so the direct ink is empty and the
        # subtraction above took the whole set out. The block geometry is the ink in that case -
        # the drawing draws each wall once inside a block and inserts it - and it is used only
        # here, when there is nothing direct to use, so a drawing with direct ink is untouched.
        all_block = list(block_ink["segments"])
        # A pattern layer's lines are the drawing's hatching, not its walls: measuring coverage
        # against them gave sample-electrical 1.7% on 872 segments, which reads as "this file is
        # bad" when it means "this file draws no wall on the layer we called a wall layer".
        pattern_segments = [seg for seg in all_block if _pattern.search(seg[2] or "")]
        wall_segments = [seg for seg in all_block if not _pattern.search(seg[2] or "")]
        ink_from_blocks_layers = dict(block_ink.get("layers") or {})
        ink_from_blocks_count = len(block_ink.get("blocks") or ())
        pattern_only = bool(pattern_segments) and not wall_segments
        if pattern_only:
            # Not a number: the ink the fallback found is hatching. Said by name, so a reader can
            # tell it from "nobody measured this".
            block_ink = None
            denominator = 0
            not_measured_pattern = True
        else:
            not_measured_pattern = False
            block_segments = wall_segments if pattern_segments else all_block
            denominator = len(block_segments)
            covered = sum(1 for a, b, _l in block_segments if on_a_face(a, b))
            ink_from_blocks = True
            ink_from_blocks_count = ink_from_blocks_count
            if pattern_segments:
                ink_from_blocks_layers = {"wall": ink_from_blocks_layers,
                                          "pattern_segments_ignored": len(pattern_segments)}
    percent = round(100.0 * covered / denominator, 1) if denominator else None
    not_measured = None
    if not denominator:
        # A named reason, not a blank: "no line on a wall layer" is a fact about the file, and a
        # reader can tell it from "nobody measured this".
        if not_measured_pattern:
            not_measured = ("block_ink_is_pattern_only: every line the fallback found on the wall "
                            "layers comes from a pattern layer, so there is no wall ink to measure")
        elif walls_count == 0:
            # Two different facts, and the old sentence merged them: the file may be full of ink
            # and the reading found no walls in it, which is a reading result to name, not an
            # empty file to excuse.
            not_measured = (f"no_walls_read: the reading found no walls, so there is no wall layer "
                            f"to measure ink against; the file itself draws "
                            f"{ink_in_the_file if ink_in_the_file is not None else 'an unmeasured number of'} "
                            f"line segments")
        else:
            not_measured = ("no_linework_on_the_wall_layers: the walls were paired from geometry "
                            "that carries no line to compare against")
    return {
        "headline": (f"coverage {percent}% on {denominator} segments (tolerance {tolerance:g} mm)"
                     if not_measured is None else f"coverage not measured: {not_measured}"),
        "not_measured": not_measured,
        "covered": covered,
        "denominator": denominator,
        "percent": percent,
        "tolerance_mm": tolerance,
        # A number measured off block ink is not the same number as one measured off direct
        # lines, and a reader has to be able to tell them apart in the same column.
        "coverage_source": ("blocks_mixed" if (ink_from_blocks and not_measured_pattern is False
                                               and isinstance(ink_from_blocks_layers, dict)
                                               and "pattern_segments_ignored" in ink_from_blocks_layers)
                            else ("blocks" if ink_from_blocks else "direct")),
        "ink_from_blocks": ink_from_blocks,
        "ink_from_blocks_layers": ink_from_blocks_layers,
        "ink_from_blocks_blocks": ink_from_blocks_count,
        "excluded": {"end_caps": end_caps,
                     "zero_length_fragments": fragments,
                     "block_parts": block_parts,
                     "total": len(excluded)},
        "derivation": (f"{covered_all} - {covered_excluded} covered among the excluded = {covered}; "
                       f"{len(segments)} - {len(excluded)} excluded = {denominator}"),
        "question": "the number a report quotes; the raw count under `coverage` is not for reporting",
    }


def recognise(drawing, wall_height: float | None = None) -> dict:
    """A plan Drawing -> the model the page draws and the numbers it prints.

    A drawing turned against the world is read in its own axes and reported in the file's: the
    rules below read horizontal and vertical faces, so the angle is measured first and the
    whole pipeline runs on the turned geometry.
    """
    # The sheet is not the building. A printed sheet carries its own copies of the plan, the
    # grid and the elevations, and a reader that classifies them with the model's linework
    # counts a slab printed on the sheet as a slab in the building, a sheet's grid as the
    # building's grid, and a sheet's elevations as storeys. Model space is recognised; the
    # sheet's primitives are kept on `sheet_prims` and counted, by name, in their own fields,
    # and no primitive from paper space enters a geometric classification however it looks.
    sheet = [p for p in drawing.prims if p.get("space") == "paper"]
    if sheet and not getattr(drawing, "sheet_prims", None):
        from .drawing import Drawing

        model_space = Drawing(drawing.path,
                              [p for p in drawing.prims if p.get("space") != "paper"],
                              drawing.layers, drawing.meta, drawing.notes)
        model_space.sheet_prims = sheet
        drawing = model_space
    # A drawing laid out for a sheet is read at the size it represents, not at the size it is
    # drawn: the scale is found from the geometry first, because every number after it depends
    # on it, and the factor travels with the answer.
    plot_scale = _plot_scale(drawing)
    if plot_scale["factor"] != 1.0:
        drawing = _Scaled(drawing, plot_scale["factor"])
    angle = _dominant_rotation([p for p in drawing.prims if p.get("space") != "paper"],
                               drawing.layers)
    # The skip was a whole degree, and a whole degree is not noise: it is 1,570 mm across a 90 m
    # plan, and the axis test that pairs faces allows 1 mm. So a plan turned by half a degree -
    # half a degree, the sort of tilt a survey arrives with - was read unrotated, every face fell
    # outside the axis test, and the drawing reported zero walls with no reason attached. The
    # floor is now the angle whose displacement a face cannot feel: 0.05 degrees moves a
    # one-metre face by 0.87 mm, just under the tolerance the reader already grants.
    if abs(angle) <= NOISE_DEG:
        out = _recognise(drawing, wall_height)
        out["rotation"] = {"deg": round(angle, 3), "source": "segment_angle_histogram",
                           "applied": False}
        out["plot_scale"] = plot_scale
        return out
    out = _recognise(_Rotated(drawing, -angle), wall_height)
    _turn_back(out, angle)
    out["rotation"] = {"deg": round(angle, 3), "source": "segment_angle_histogram",
                       "applied": True}
    out["plot_scale"] = plot_scale
    return out


def _recognise(drawing, wall_height: float | None = None) -> dict:
    """The pipeline itself, on geometry already aligned to the drawing's own axes."""
    roles = {name: state.get("role") for name, state in drawing.layers.items()}
    wall_layers = {n for n, r in roles.items() if r == "wall"}
    cut_wall_layers = {n for n in wall_layers if _is_cut(n)}
    door_layers = {n for n, r in roles.items() if r == "door"}
    window_layers = {n for n, r in roles.items() if r == "window"}
    column_layers = {n for n, r in roles.items() if r == "column"}
    stair_layers = {n for n, r in roles.items() if r == "stair"}
    axis_layers = {n for n, r in roles.items() if r == "axis"}
    text_layers = {n for n, r in roles.items() if r in ("text", "other")}

    building = _BuildingOnly(drawing)
    # A wall is two faces, and the drawing's own layer names are a hint about where to look, not
    # proof of what is there. The names are read first, and they are trusted while they produce
    # a plan: a drawing whose named wall layers give walls is read exactly as it was before. It
    # is when they do not - a layer named for walls that carries none, or a drawing with almost
    # no walls at all - that the geometry is asked, because then the names have already failed
    # and a zero with no reason is the worst answer available.
    by_geometry = {}
    geometry_refused = {}
    geometry_faces = {}
    _segments_report = {}
    segs = _segments(building, cut_wall_layers, report=_segments_report)
    named_walls, _named_plates, _named_bodies = _walls(segs)
    named_layers_with_walls = {wall["layer"] for wall in named_walls}
    # A hatch layer called A-WALL-PATT is named for walls and is a fill: it carries no wall by
    # design, and warning about it would bury the layer that really is misnamed. Only layers
    # with real linework on them are asked to produce a wall.
    def _linework(name):
        return sum(1 for prim in building.prims
                   if prim["layer"] == name and prim["type"] in ("line", "poly")
                   and not prim.get("fill") and prim.get("pattern") is None)
    empty_named = {name for name in cut_wall_layers if name not in named_layers_with_walls
                   and _linework(name) >= 20}
    # The geometry runs on every drawing, always. It used to run only when the named layers
    # produced fewer than four walls: a drawing with four walls on A-WALL and a room on layer 0
    # was read as the four walls and nothing else, because the names had already "answered".
    # The names are a candidate, not a verdict - the geometry is asked what the remaining
    # linework is, and a layer it claims is added to the wall layers rather than replacing them.
    geometry_rules = {}
    # Layers the file puts to a use other than structure. The geometry is asked about every
    # layer that is not already a wall layer and not one of these; these are recorded by name.
    not_structure = {n for n, r in roles.items()
                     if r in ("floor", "furniture", "text", "annotation", "dimension",
                              "hatch", "axis", "grid", "fill", "title")}
    by_geometry = _walls_by_geometry(building, cut_wall_layers, skip=not_structure)
    geometry_rules = by_geometry.pop("_rules", {})
    geometry_refused = by_geometry.pop("_refused", {})
    geometry_faces = by_geometry.pop("_faces", {})
    if by_geometry:
        cut_wall_layers = set(cut_wall_layers) | set(by_geometry)
        segs = _segments(building, cut_wall_layers)
    thickness_bands = _bands_for(segs)
    # The fallback band may only guess where the file itself says it is a building: a dimension
    # is drawn on a plan and not on a table.
    # A threshold, not "any": example_r13 carries 9 dimension primitives on a table of slats and
    # 26-3 carries 5,316 on a building. Twenty separates the two measured cases; a real plan with
    # fewer than twenty dimension primitives is refused, and a named refusal is better than a
    # hundred invented walls.
    has_dimensions = _has_a_buildings_evidence(drawing)
    refused_face_pairs = {}
    duplicate_walls = []
    merge_counts = {}
    walls, plates, bodies = _walls(segs, thickness_bands, refused=refused_face_pairs,
                                   duplicates=duplicate_walls, merge=merge_counts)
    # A layer the geometry claimed carries one network of walls; anything else drawn on that
    # layer is furniture, and a bed's double border joins at its corners exactly as a room's
    # walls do. The network that earned the claim is the only thing on that layer that is a
    # wall; the rest is counted by name, not built.
    if geometry_faces:
        kept, dropped_networks = [], []
        for wall in walls:
            accepted = geometry_faces.get(wall.get("layer"))
            if accepted is None:
                kept.append(wall)
                continue
            if set(str(prim) for prim in (wall.get("prims") or ())) & set(accepted):
                kept.append(wall)
                continue
            dropped_networks.append(wall.get("layer"))
        if dropped_networks:
            counted = {}
            for name in dropped_networks:
                counted[name] = counted.get(name, 0) + 1
            geometry_refused.setdefault("_not_in_the_wall_network", {}).update(counted)
            geometry_refused["_not_in_the_wall_network_reason"] = (
                "pairs on a layer the geometry claimed that are not in the network that "
                "earned the claim: furniture drawn with a double border")
        walls = kept
    # A facade's second face is not on a wall layer. On 26-3 the outer face of the curtain wall
    # sits on `a_bu_drywall_s` and its partner 200 mm inside on `a_bu_steel_e` (and the glass 280
    # mm inside on `a_bu_glass_s`). The pairing above only joins faces on wall layers, so the
    # facade is not a wall there and the building's perimeter has nothing on it.
    #
    # The rule, in one direction and one only: the PRIMARY face is on a wall layer, the PARTNER
    # is on a layer that is not a wall. A steel line may not be a primary and two steel lines may
    # not pair - steel carries columns and beams everywhere, and pairing it with itself would
    # make walls out of a frame's ink. One wall per primary face: the nearest partner is the
    # wall's other face, and every other partner is counted, not built, because 136 faces with
    # two partners each would otherwise arrive as 272 walls.
    partner_layers = {n for n, r in roles.items()
                      if r in ("steel", "glass", "aluminium", "facing", "stone")}
    partner_segs = _segments(building, partner_layers) if partner_layers else []
    facade_walls, facade_counts = _facade_walls(segs, walls, roles, partner_segs)
    walls = walls + facade_walls
    # The walls the layer-values rule removed, from this one reading. The same pairing runs again
    # with each layer's thicknesses as the range the reader used before `ed79538` (a band around
    # them), and the bodies that are not in this reading are the ones the rule took away. One
    # extra pass over the same segments - the read already makes eleven - and it is a subtraction
    # of two readings taken here, not of two runs on two commits.
    #
    # Two lists, because they answer two questions. A pair within twice its layer's thickest
    # value can be a thickness the layer should have named and did not, and a person with the
    # drawing decides that. Past that it is two parallel lines with a room between them, and
    # nobody is asked anything. THICKNESS_DECISION_RATIO is a judgement, not a measurement.
    # The band the reader used before a layer named its own thicknesses: the fixed one. Not a
    # band built from the layer's values - that was measured and it answers a different question,
    # because a layer whose thickest value is 400 never had 500 or 600 in its range either. The
    # fixed 80-610 mm range is what read these walls, so it is what is subtracted.
    legacy_bands = {}
    for layer in sorted({seg["layer"] for seg in segs}):
        band = _thickness_band_as_a_range([seg for seg in segs if seg["layer"] == layer])
        if band:
            legacy_bands[layer] = band
    _legacy_walls, _legacy_plates, legacy_bodies = _walls(segs, legacy_bands,
                                                          allow_fallback=has_dimensions)

    def _body_key(body):
        return (body["layer"], body["o"], round(body["off"], 1), round(body["a"], 1),
                round(body["b"], 1), round(body["t"], 1))

    _kept = {_body_key(body) for body in bodies}
    thickness_excluded = []
    for body in legacy_bodies:
        if _body_key(body) in _kept:
            continue
        values = (thickness_bands.get(body["layer"]) or {}).get("values") or []
        thickest = max(values) if values else None
        entry = {"layer": body["layer"], "axis": body["o"],
                 "offset_mm": round(body["off"], 1),
                 "from_mm": round(body["a"], 1), "to_mm": round(body["b"], 1),
                 "length_mm": round(body["b"] - body["a"], 1),
                 "thickness_mm": round(body["t"], 1),
                 "layer_thicknesses_mm": values,
                 "reason": (f"{round(body['t'], 1):g} mm is not one of the thicknesses "
                            f"{body['layer']} repeats ("
                            + ", ".join(f"{v:g}" for v in values) + ")")}
        # Whether this body was a wall in the reading that is shipping, or only a second way of
        # pairing faces that still pair into a wall: the count moved by 7 and 16 bodies are
        # subtracted, so which of the 16 were walls is measured, not assumed.
        if body["o"] == "H":
            _start, _end = [round(body["a"], 1), round(body["off"], 1)], [round(body["b"], 1), round(body["off"], 1)]
        else:
            _start, _end = [round(body["off"], 1), round(body["a"], 1)], [round(body["off"], 1), round(body["b"], 1)]
        # A wall in this reading, by the same test `_merge` uses for a twin: same layer, a
        # thickness within 5 mm, an axis within 5 mm, and nine tenths of the shorter span in
        # common. An exact-geometry test called all sixteen lost, and only seven were.
        def _still_a_wall(wall):
            if wall["layer"] != body["layer"] or abs(wall["thickness"] - body["t"]) > 5.0:
                return False
            if body["o"] == "H":
                wall_off = (wall["start"][1] + wall["end"][1]) / 2.0
                wall_a, wall_b = sorted((wall["start"][0], wall["end"][0]))
            else:
                wall_off = (wall["start"][0] + wall["end"][0]) / 2.0
                wall_a, wall_b = sorted((wall["start"][1], wall["end"][1]))
            if abs(wall_off - body["off"]) > 5.0:
                return False
            # Same span, not merely a covered one: a 700 mm body sits inside an 8 m wall and passes
            # a nine-tenths-overlap test, which called all sixteen bodies lost walls. A body was a
            # wall of its own only if the wall is the body's own length.
            return abs((wall_b - wall_a) - (body["b"] - body["a"])) <= 5.0

        # Two sides, not one: a body the rule removed was a wall only if it stood as a wall in the
        # reading before the rule and does not stand as one now. The first version asked only the
        # second question and called all sixteen lost, and the count had moved by seven.
        # Named for what it measures: this body answers no wall in this reading, and it answered a
        # wall in the reading the fixed band gives. It is not the drop in the wall count. On 26-3
        # sixteen bodies answer this and the count fell by seven, and the seven are named by
        # comparing the two wall lists, not by this flag.
        entry["absent_from_this_reading"] = (any(_still_a_wall(wall) for wall in _legacy_walls)
                                            and not any(_still_a_wall(wall) for wall in walls))
        if thickest and body["t"] <= thickest * THICKNESS_DECISION_RATIO:
            entry["question"] = (f"{body['layer']} repeats thicknesses up to {thickest:g} mm and "
                                 f"this wall is {round(body['t'], 1):g} mm over "
                                 f"{entry['length_mm']:g} mm: is the drawing wrong, or is a "
                                 "thickness missing from the layer?")
            thickness_excluded.append(entry)
        else:
            thickness_excluded.append(dict(entry, not_a_wall=True))
    # Every wall that exists at this point came from a face pair in the drawing; anything that
    # appears later appears because an opening pointed at it, and it is counted under its own
    # name rather than folded into the number of drawn walls.
    walls_from_face_pairs = {wall["id"] for wall in walls}
    # A drawing whose walls pair into bodies whose thicknesses disagree reads as no walls at
    # all, and a wall of uncertain thickness is still a wall: it is built with the thickness it
    # shows, marked assumed, and counted apart from the measured ones. The condition is the
    # counted walls - the face pairs - not the list: on eval-28 the list already held walls that
    # an opening had extended, so `not walls` was false while the count was zero, and the rule
    # never fired. A drawing that does read its walls is not touched: adding assumed walls
    # beside measured ones moved 26-3 from 220 to 258 and museum 3-1 from 249 to 303.
    assumed_walls = []
    if not walls_from_face_pairs and geometry_refused:
        for _name, _why in sorted(geometry_refused.items()):
            if not isinstance(_why, dict) or _why.get("reason") != "thicknesses_disagree":
                continue
            # The layer was refused by the geometry, so it is not among the wall layers `segs`
            # was built from: its segments are read from the layer itself.
            _layer_segs = _segments(building, {_name})
            if not _layer_segs:
                continue
            for _wall in _walls(_layer_segs, {})[0]:
                _wall["certainty"] = "assumed"
                _wall["thickness_source"] = "thicknesses_disagree"
                _wall["id"] = f"AS{len(assumed_walls) + 1:03d}"
                assumed_walls.append(_wall)
        if assumed_walls:
            walls = walls + assumed_walls
    axis_walls = []
    if not walls:
        # No face pair anywhere: this drawing writes each wall as one line. The lines are taken
        # from every layer the file names for walls, not only the cut ones, because a drawing
        # that never pairs its faces is also a drawing whose cut layers may be empty.
        axis_segs = segs or _segments(building, wall_layers)
        if axis_segs:
            axis_walls = _axis_walls(axis_segs)
    # The form is decided once per file, from what the file carries, and written where every
    # reader of the model can see it: two faces paired, one line per wall, or no wall at all.
    # A zero with no reason next to it is the worst answer available.
    if walls:
        wall_form = "two_faces"
        wall_form_reason = (f"{len(walls)} walls, each paired from two faces on "
                            f"{len({w['layer'] for w in walls})} layer(s)")
    elif axis_walls:
        wall_form = "axis_only"
        wall_form_reason = (f"{len(axis_walls)} wall lines on the layers the file names for "
                            "walls and no second face anywhere in the file: each wall is its "
                            "axis, and its thickness is not in the source")
    else:
        wall_form = "none"
        named = ", ".join(f"{name} ({_linework(name)} linework primitives)"
                           for name in sorted(wall_layers)) or "no layer is named for walls"
        wall_form_reason = (f"no layer in the file pairs into closed faces; layers named for "
                            f"walls: {named}")
    # A layer called Paredes that carries no wall is a fact, not a detail: say which layer is
    # named for walls and empty, and which layers do carry wall-like face pairs, so a zero has
    # a reason written next to it instead of a shrug.
    wall_layer_warnings = []
    # A wall layer outside the cut plane is left out of the plan on purpose - a wall above the
    # cut is not drawn on the floor plan - and the exclusion was silent: on 26-3 three layers
    # named for walls carry 168 walls between them by the same rules, and nothing said so. The
    # count is what makes the exclusion a decision rather than a disappearance.
    excluded_wall_layers = []
    for name in sorted(set(wall_layers) - cut_wall_layers):
        if _linework(name) < 20:
            continue
        their = _segments(building, {name})
        if not their:
            continue
        their_walls, _their_plates, _their_bodies = _walls(their)
        if not their_walls:
            continue
        excluded_wall_layers.append({
            "layer": name,
            "primitives": _linework(name),
            "segments": len(their),
            "walls": len(their_walls),
            "why": "outside the cut plane: a wall above or below the storey's cut is not drawn "
                   "on the plan, and it is counted here rather than dropped in silence",
        })
    if empty_named:
        elsewhere = {}
        for name in building.layers:
            if name in cut_wall_layers:
                continue
            candidate = _segments(building, {name})
            if len(candidate) < 4:
                continue
            pairs = len(_bodies(candidate))
            if pairs:
                elsewhere[name] = pairs
        ranked = sorted(elsewhere.items(), key=lambda kv: -kv[1])[:3]
        for name in sorted(empty_named):
            wall_layer_warnings.append({
                "layer": name,
                "primitives": _linework(name),
                "walls": 0,
                "carried_by": [layer for layer, _ in ranked],
                "note": (f"layer {name} is named for walls and carries none; the drawing's "
                         f"wall-like face pairs are on {', '.join(layer for layer, _ in ranked) or 'no layer'}"),
            })
    # A layer with a lot of linework and no segment at all is the shape of a silent zero: the
    # reader asked the drawing for walls, the drawing answered nothing, and nothing said why.
    # Every primitive on a layer either enters the wall analysis or is counted here by name.
    for name in sorted({prim["layer"] for prim in building.prims}):
        if roles.get(name) != "wall":
            continue
        if _linework(name) < 20:
            continue
        if any(seg["layer"] == name for seg in segs):
            continue
        if any(warning["layer"] == name for warning in wall_layer_warnings):
            continue
        wall_layer_warnings.append({
            "layer": name,
            "primitives": _linework(name),
            "walls": 0,
            "segments": 0,
            "note": (f"layer {name}: {_linework(name)} primitives, zero segments entered the "
                     f"wall analysis"),
        })
    used = {}
    # A dimension record is read: it is the measurement, and its block is the drawing of it.
    # Without this the ledger called 560 dimensions unread while the model carried all 560.
    for body in bodies:
        for face in body.get("faces") or ():
            used[id(face)] = "wall face"
    for seg in segs:
        used.setdefault(id(seg["prim"]), "wall-layer linework")
    for prim in drawing.prims:
        role = drawing.layers.get(prim["layer"], {}).get("role")
        if role == "door":
            used.setdefault(id(prim), "door symbol")
        elif role == "window":
            used.setdefault(id(prim), "window symbol")
        elif role == "column" or (prim["type"] == "insert" and _COLUMN_BLOCK.search(prim.get("name") or "")):
            used.setdefault(id(prim), "column block")
        elif role == "space":
            used.setdefault(id(prim), "room boundary")
        elif role == "stair":
            used.setdefault(id(prim), "stair linework")
        elif role == "axis":
            used.setdefault(id(prim), "grid line")
        elif role == "fill":
            used.setdefault(id(prim), "floor covering")
        # A curtain primitive is marked used further down, once the surfaces have been read:
        # the layer's role says where a line sits, not that anything was measured from it.
        elif role == "stone":
            used.setdefault(id(prim), "stone facing")
        elif role == "insulation":
            used.setdefault(id(prim), "insulation")
        elif role == "facing":
            used.setdefault(id(prim), "facing")
        elif role == "detail":
            used.setdefault(id(prim), "detail linework")
        elif role == "legend":
            used.setdefault(id(prim), "legend")
        elif role == "reference":
            used.setdefault(id(prim), "reference linework")
        elif role == "frame":
            used.setdefault(id(prim), "sheet frame")
    # A BIM model does not draw its walls as two faces: it hands over the element itself.
    # Where those outlines are present they are the elements, and the rules that read a
    # drawing's symbols are not run over them - a door read twice is a wall with two holes
    # where the drawing has one.
    suspects = []
    legend_items = []
    bim = _bim_elements(drawing)
    # A model names its own openings; a drawing leaves you to find them. Only the drawing
    # branch below fills these two, and the counts further down read them - so on the model
    # path they are empty lists rather than unbound names. The IFC read stopped with
    # `UnboundLocalError: named` on 24 December, on the line after the pier test was fixed,
    # because the KeyError in front of it had hidden this one.
    named, arcs = [], []
    doubled_walls = []
    if bim["walls"] or bim["columns"] or bim["openings"]:
        # The drawing rules have already run, and an IFC element's own closed outline is
        # linework like any other: the same four walls were paired into walls by the face rule
        # and handed over as elements, and the model counted six. A wall counted twice is worse
        # than a wall missed, because the take-off is wrong in a direction nothing shows - so
        # the walls the drawing rules made out of the model's own outlines are named and set
        # aside, and the elements are counted once.
        model_layers = {wall.get("layer") for wall in bim["walls"]}
        doubled_walls = [wall for wall in walls if (wall.get("layer") or "") in model_layers]
        if doubled_walls:
            gone = {id(wall) for wall in doubled_walls}
            walls = [wall for wall in walls if id(wall) not in gone]
        walls = walls + bim["walls"]
        columns = bim["columns"]
        stairs = bim["stairs"]
        # A slab's bounding outline is the whole floor plate, not a wall line: drawn as a
        # plate it covers the plan it is the floor of. The slabs are counted, not drawn as
        # slab edges, and the floor plate the page draws comes from the walls' own extent.
        openings = _attach_hosts(walls + plates, bim["openings"])
        legend_items = _legend_items(openings)
        if legend_items:
            gone = {id(o) for o in legend_items}
            openings = [o for o in openings if id(o) not in gone]
    else:
        # A window is a symbol that cuts a wall, and a drawing with no wall body has nothing
        # for a window to be cut into. The museum's VENTANARIOS carries one object of 35
        # primitives, 1,290 mm square in a file that declares inches: a window drawn as a
        # detail, on a sheet with no walls at all. Reading it as a window symbol put a window
        # on a drawing that has none - and the count of a symbol's primitives is not the test,
        # because a window drawn with six lines (frame, glass, sill) is an ordinary window.
        # What makes a window a window is the wall it cuts.
        named = _doors(drawing, door_layers)
        if walls:
            named += _windows(drawing, window_layers)
        # The swing arcs the layer names did not reach: a door is a door at 900 mm on any
        # layer, and a drawing whose layers the table has never met is still a drawing.
        arcs = _doors_from_arcs(building, door_layers | window_layers | cut_wall_layers
                                | column_layers | stair_layers | axis_layers,
                                walls)
        for swing in arcs:
            prim = swing.pop("_prim", None)
            if prim is not None:
                used.setdefault(id(prim), "door swing arc")
        gap_openings, leaves, used_symbols = _openings_from_gaps(walls, named + arcs)
        # The gap is the opening; the symbols inside it are the leaves it is filled with. What
        # the symbols said about the kind is kept on the opening, and a symbol with no gap is
        # reported as a leaf rather than counted as an opening.
        if gap_openings:
            # A gap between two wall bodies with no symbol in it is a void: a doorway the drawing
            # left empty, a shaft, a hole the walls were drawn around. It stays in the model and
            # it is counted, and it is not an opening. Counting it as one made the opening count
            # larger than the drawing's own while every door drawn as a symbol went uncounted.
            voids = [o for o in gap_openings if (o.get("kind") or "opening") == "opening"]
            openings = _clear_widths([o for o in gap_openings
                                      if (o.get("kind") or "opening") != "opening"])
        elif walls or axis_walls:
            # A wall drawn as one line still hosts its doors: the wall is there, only its
            # thickness is not. The symbol is an opening in that wall line.
            openings = _attach_hosts(walls + plates + axis_walls, named + arcs)
        else:
            # No wall body in the file at all: a door or window symbol there is a symbol, not
            # an opening in something that is not there. The ASCII museum drew 36 door symbols
            # over a plan with no wall face pair, and calling them 36 openings put a number on
            # the page that the drawing cannot support. They stay leaves, and the frame says
            # how many and why.
            openings = []
        opening_leaves = leaves
        if legend_items:
            gone = {id(o) for o in legend_items}
            openings = [o for o in openings if id(o) not in gone]
        columns = _columns(drawing, column_layers)
        stairs = _stairs(drawing, stair_layers)
    opening_leaves = locals().get("opening_leaves") or []
    # Where a window stands when no wall body holds it. A window in a masonry wall is a gap in
    # that wall; a window in a curtain wall has no body to be cut into, because the facade is
    # mullions, glazing and frame lines and those are not wall layers. Calling that nothing is
    # how 32 windows read as zero. Each one is measured against the nearest facade line, and
    # the distance travels with it.
    # A station is a distance along the wall from its own start, and it had two writers saying
    # two things: the gap path wrote `station_mm` as an absolute coordinate (D001 read -20,175
    # on a wall 8,400 mm long) while `_attach_hosts` wrote a real station. Every opening's
    # station is now measured once, here, from the wall it is hosted on - so `0 <= station <=
    # length` is a statement anyone can check.
    wall_by_id = {wall["id"]: wall for wall in walls}
    for opening in openings:
        wall = wall_by_id.get(opening.get("host"))
        if wall is None or not wall.get("start") or not wall.get("end"):
            continue
        (wx1, wy1), (wx2, wy2) = wall["start"], wall["end"]
        span = math.hypot(wx2 - wx1, wy2 - wy1) or 1.0
        ux, uy = (wx2 - wx1) / span, (wy2 - wy1) / span
        ax, ay = opening.get("axis_point") or (0.0, 0.0)
        opening["station_mm"] = round((ax - wx1) * ux + (ay - wy1) * uy, 1)
    # An opening drawn past the end of its wall is named, not absorbed by stretching the wall.
    # The body was extended to cover its own openings until 25 December, and on 26-3 that put
    # 2,250 mm on W001: the drawn wall is one closed rectangle, 600 x 8,400 mm (P04958, from
    # -29,700 to -21,300), and the number a person read was 10,650 mm. A length is the element's
    # drawn geometry; whatever a rule adds to it is a different number with its own name.
    walls_with_openings_beyond_their_end = []
    for opening in openings:
        wall = wall_by_id.get(opening.get("host"))
        if wall is None or not wall.get("start") or not wall.get("end"):
            continue
        (wx1, wy1), (wx2, wy2) = wall["start"], wall["end"]
        span = math.hypot(wx2 - wx1, wy2 - wy1) or 1.0
        ux, uy = (wx2 - wx1) / span, (wy2 - wy1) / span
        station = opening.get("station_mm")
        if station is None:
            continue
        half = (opening.get("width") or 0.0) / 2.0
        low, high = station - half, station + half
        if low >= -0.5 and high <= span + 0.5:
            continue
        # How far past its own end the opening reaches. The wall keeps the length it was drawn
        # with, and this number says what the opening asked of it.
        over = round(max(high - span, -low), 1)
        if over <= 0.5:
            continue
        opening["beyond_wall_end_mm"] = over
        wall["opening_overhang_mm"] = max(wall.get("opening_overhang_mm") or 0.0, over)
        if wall["id"] not in walls_with_openings_beyond_their_end:
            walls_with_openings_beyond_their_end.append(wall["id"])
    # The body moved, so every station is measured again on the body as it now stands: a station
    # taken before the extension is a distance on a wall that no longer exists, and three
    # openings read as outside a wall that had just been extended to cover them.
    for opening in openings:
        wall = wall_by_id.get(opening.get("host"))
        if wall is None or not wall.get("start") or not wall.get("end"):
            continue
        (wx1, wy1), (wx2, wy2) = wall["start"], wall["end"]
        span = math.hypot(wx2 - wx1, wy2 - wy1) or 1.0
        ux, uy = (wx2 - wx1) / span, (wy2 - wy1) / span
        ax, ay = opening.get("axis_point") or (0.0, 0.0)
        opening["station_mm"] = round((ax - wx1) * ux + (ay - wy1) * uy, 1)
    # Why an opening has no wall, said in the payload and not only in a report. Eight doors in
    # 26-3 carry no host, and a reader of the model can see the empty field and not the reason:
    # four are drawn where the file has no wall line at all, and four stand 602-1,540 mm from a
    # wall too short to hold them. Each one now carries the nearest wall, the distance to it, and
    # which of the two situations it is in, so the count of 8 explains itself.
    # An opening can carry the name of a wall from a stage before the final list: on 26-3 three
    # openings name W017, W046 and W006, and no wall by those names is in the answer. The name is
    # a leftover, not a fact. The wall that holds an opening is the one on the opening's own line
    # that contains its centre, and it is found here instead of the opening being reported as
    # unhosted with the reason "the name is not in the list" - which names the failure and not
    # the wall. Only when no wall lies on that line is the opening unhosted, and the reason says
    # so.
    # An opening in this reader is the gap between two walls, so its host is not one wall: it is
    # the two walls its edges meet. `host` answers a question this representation does not ask -
    # "which wall contains it" - and an opening is never inside a wall's span by construction.
    # The sides are the walls on the opening's own line whose ends meet its edges.
    _side_counts = {"two": 0, "one": 0, "none": 0}
    for opening in openings:
        centre = opening.get("center") or opening.get("axis_point") or (0.0, 0.0)
        width = opening.get("width") or 0.0
        sides = []
        for wall in walls:
            start, end = wall.get("start"), wall.get("end")
            if not start or not end:
                continue
            (x1, y1), (x2, y2) = start, end
            slack = (wall.get("thickness") or 0.0) / 2.0 + 25.0
            if abs(y1 - y2) < 1.0:
                if abs(centre[1] - y1) > slack:
                    continue
                a, b = min(x1, x2), max(x1, x2)
                if a - width - 1.0 <= centre[0] <= b + width + 1.0:
                    sides.append(wall["id"])
            elif abs(x1 - x2) < 1.0:
                if abs(centre[0] - x1) > slack:
                    continue
                a, b = min(y1, y2), max(y1, y2)
                if a - width - 1.0 <= centre[1] <= b + width + 1.0:
                    sides.append(wall["id"])
        opening["opening_sides"] = sides
        _side_counts["two" if len(sides) >= 2 else ("one" if sides else "none")] += 1
    _opening_sides = _side_counts
    _by_id = {wall["id"]: wall for wall in walls}
    _rebound = []
    for opening in openings:
        host = opening.get("host")
        if host and host in _by_id:
            continue
        centre = opening.get("center") or opening.get("axis_point") or (0.0, 0.0)
        found = None
        for wall in walls:
            start, end = wall.get("start"), wall.get("end")
            if not start or not end:
                continue
            (x1, y1), (x2, y2) = start, end
            slack = (wall.get("thickness") or 0.0) / 2.0 + 25.0
            # An opening is the gap between two walls, so its centre is inside no wall's span by
            # construction: requiring the span to contain the centre finds nothing, ever. The
            # host is the wall on the same line whose end meets the opening's edge - within the
            # opening's own width of its centre.
            reach = (opening.get("width") or 0.0) + 1.0
            if abs(y1 - y2) < 1.0:
                if abs(centre[1] - y1) > slack:
                    continue
                a, b = min(x1, x2), max(x1, x2)
                if a - reach <= centre[0] <= b + reach:
                    found = wall
                    break
            elif abs(x1 - x2) < 1.0:
                if abs(centre[0] - x1) > slack:
                    continue
                a, b = min(y1, y2), max(y1, y2)
                if a - reach <= centre[1] <= b + reach:
                    found = wall
                    break
        if found is not None:
            _rebound.append({"opening": opening.get("id"), "named": host, "wall": found["id"]})
            opening["host"] = found["id"]
            opening["host_type"] = "wall"
            opening["host_rebound_from"] = host
            opening.pop("host_absent_reason", None)
    _opening_rebounds = {"count": len(_rebound), "named": _rebound}
    # The handle the file writes on the opening's own symbol, so an opening can point at the
    # drawing the way a wall does. `symbol` is this reading's sequence number and it moves
    # between readings; the handle does not.
    _handle_of = {prim.get("id"): prim.get("handle") for prim in drawing.prims}
    _with_handle = 0
    for opening in openings:
        symbol = opening.get("symbol")
        if isinstance(symbol, (list, tuple)):
            symbol = symbol[0] if symbol else None
        handle = _handle_of.get(symbol) if symbol else None
        if not handle:
            for prim_id in opening.get("prims") or ():
                handle = _handle_of.get(prim_id)
                if handle:
                    break
        if handle:
            opening["prim_handles"] = [handle]
            _with_handle += 1
        opening["sequence"] = opening.pop("symbol", None)
    _opening_handles = {"count": _with_handle, "of": len(openings)}
    wall_segments = [(wall["start"], wall["end"], wall["id"]) for wall in walls
                     if wall.get("start") and wall.get("end")]
    wall_linework = [prim for prim in drawing.prims
                     if (drawing.layers.get(prim.get("layer")) or {}).get("role") == "wall"]
    for opening in openings:
        if opening.get("host"):
            continue
        centre = opening.get("center") or opening.get("axis_point") or (0.0, 0.0)
        distance, nearest = _nearest_segment(centre, wall_segments)
        near = sum(1 for prim in wall_linework
                   if any(math.hypot(q[0] - centre[0], q[1] - centre[1]) <= UNHOSTED_LINEWORK_MM
                          for q in (prim.get("pts") or ()) if len(q) >= 2))
        opening["nearest_wall"] = nearest
        opening["nearest_wall_distance_mm"] = None if distance is None else round(distance, 1)
        opening["wall_linework_within_mm"] = UNHOSTED_LINEWORK_MM
        opening["wall_linework_nearby"] = near
        if nearest is None:
            opening["host_absent_reason"] = "the drawing has no wall to host it"
        elif not wall_linework:
            # Not one line in this drawing sits on a layer the reader took as a wall - eval2-13
            # draws all 13 of its walls on layer 0 - so counting linework near an opening answers
            # 0 for every opening in the file. Written as 0 it read as a measurement, and the
            # sentence said "no wall linework within 2500 mm" beside a wall 206 mm away.
            opening["wall_linework_nearby"] = None
            opening["host_absent_reason"] = (
                f"the nearest wall ({nearest}) is {distance:.0f} mm away and this opening is not "
                "drawn in it; no line in this drawing is on a layer the reader took as a wall, so "
                "the linework count is not measured")
        elif near == 0:
            opening["host_absent_reason"] = (
                f"no line on a wall layer is within {UNHOSTED_LINEWORK_MM:g} mm of it: the nearest "
                f"wall ({nearest}) is {distance:.0f} mm away")
        else:
            opening["host_absent_reason"] = (
                f"the nearest wall ({nearest}) is {distance:.0f} mm away and this opening is not "
                "drawn in it")
    curtain = _curtain_segments(building)
    for leaf in opening_leaves:
        if (leaf.get("kind") or "").lower() != "window":
            continue
        centre = leaf.get("center") or (0.0, 0.0)
        dist, layer = _nearest_segment(centre, curtain)
        leaf["host"] = "curtain_wall" if dist is not None and dist <= 300.0 else "none"
        leaf["host_distance_mm"] = None if dist is None else round(dist, 1)
        leaf["host_layer"] = layer
    # A window whose frame stands on a curtain wall is a window, and the facade is its wall: the
    # glazing, mullions and frame lines are what the opening is cut through. The opening already
    # exists - it was read from the symbol - so this only says where it stands; creating a second
    # opening here counted the same 32 windows twice.
    curtain = _curtain_segments(building)
    for opening in openings:
        if opening.get("host"):
            continue
        centre = opening.get("center") or (0.0, 0.0)
        dist, layer = _nearest_segment(centre, curtain)
        if dist is not None and dist <= 300.0:
            opening["host"] = "curtain_wall"
            opening["host_type"] = "facade"
            opening["lateral_mm"] = round(dist, 1)
            opening["host_layer"] = layer
    # A leaf belongs to the opening it fills. Counted apart, the two leaves of one double door
    # read as "1 opening, 0 leaves" beside "2 loose symbols" - the same drawing, two answers.
    # The leaf is attached to the opening whose span it stands in, and what is left over is
    # counted as unattached rather than folded in.
    for opening in openings:
        opening.setdefault("leaves", [])
    for leaf in opening_leaves:
        centre = leaf.get("center") or (0.0, 0.0)
        best, best_d = None, None
        for position, opening in enumerate(openings, start=1):
            mid = opening.get("center") or (0.0, 0.0)
            reach = (opening.get("width") or 0.0) / 2.0 + 700.0
            d = math.hypot(centre[0] - mid[0], centre[1] - mid[1])
            if d <= reach and (best_d is None or d < best_d):
                best, best_d = position, d
        if best is not None:
            # The opening is named by its position here; the model gives it its id, and the
            # leaf carries the same index so the two cannot drift apart.
            leaf["opening_index"] = best
            leaf["opening_distance_mm"] = round(best_d, 1)
            openings[best - 1]["leaves"].append(leaf.get("id"))
    curved = _curved(building, cut_wall_layers)
    # The envelope. A curtain wall is not a wall body, so a building whose outside is one has no
    # walls where its outside is: 26-3 read 200 walls, every one of them inside the four corner
    # room blocks, and the frame showed a floor the size of the plan with a quarter of a building
    # standing on it. The facade is read as its own element, one surface per stack of lines.
    curtain_layers = {n for n, r in roles.items() if r in FACADE_ROLES}
    facades = _facades(building, curtain_layers)
    # A curtain primitive counts as used only when a surface was measured from it. Marking every
    # primitive on a steel or glass layer as used made the ledger unable to tell a used line from
    # an unused one, which is exactly what the leftover count is about.
    facade_prim_ids = {prim_id for facade in facades for prim_id in facade.get("prims") or ()}
    for prim in building.prims:
        if prim.get("id") in facade_prim_ids:
            used.setdefault(id(prim), "facade surface")
    _rooms.error = None
    rooms = _rooms(segs, bodies=bodies)
    floor_rooms = _floor_rooms(building, {n for n, r in roles.items() if r == "floor"})
    if floor_rooms:
        # A floor is a space the drawing states; a room closed out of walls is one it implies.
        # Both are reported, and the stated one is not displaced by the implied one.
        # The rooms of both kinds carry their area in `area_m2`; this line still read `area`
        # from the days before the unit went into the name, so any drawing with a floor space
        # raised KeyError and no plan came back at all.
        def _space_key(room):
            return (round(room.get("area_m2") or 0.0, 2), tuple(room.get("bbox") or ()))

        seen = {_space_key(room) for room in floor_rooms}
        rooms = floor_rooms + [room for room in rooms if _space_key(room) not in seen]
    # One numbering across both kinds of space: two rooms called R001 is two rooms nothing can
    # point at.
    for index, room in enumerate(rooms, start=1):
        room["id"] = f"R{index:03d}"
    slabs = []
    if bim["walls"] or bim["columns"] or bim["openings"]:
        slabs = bim["slabs"]
        # A model names its rooms; a drawing leaves them to be closed from the walls.
        rooms = bim["rooms"]
        suspects = _implausible(walls)
    rooms = _rooms_bound_by(rooms, walls)
    # A hatch that closes a region and sits in no element is a plate: concrete that carries load
    # has to be an element before its fill can belong to anything, and a building with no slabs
    # is not a building. The fills are given homes here, after the walls and columns exist.
    fills = _fills(drawing, walls, plates, columns, slabs)
    grid = _grid(drawing, axis_layers)
    level_annotations = _level_annotations(drawing)
    storeys = sorted({m["elevation_mm"] for m in level_annotations})
    # The sheet keeps its own copy of the elevations, as it keeps its own copy of the grid: a
    # storey written on the printed sheet is the sheet's, and counting it as a storey of the
    # building would count the same level twice.
    sheet_prims = getattr(drawing, "sheet_prims", ()) or ()
    paper_marks = _level_annotations(type("S", (), {"prims": sheet_prims})())
    level_annotations_on_paper = len(paper_marks)
    storeys_on_paper = sorted({m["elevation_mm"] for m in paper_marks})
    dimensions, dimension_chains = _dimensions(drawing)
    dimension_ids = {prim_id for dimension in dimensions for prim_id in dimension["prims"]}
    for prim in drawing.prims:
        if prim.get("id") in dimension_ids:
            used[id(prim)] = "dimension"
    hatches = _wall_hatches(drawing, walls)
    for wall in walls:
        wall["hatch_prims"] = hatches.get(wall["id"], [])
        wall["hatched"] = bool(wall["hatch_prims"])
    # The filled regions the drawing closes. The fill inside them belongs to something, and that
    # something was not in the model: 5,001 lines on 26-3 sat on no body for it.
    concrete_areas = _concrete_areas(drawing)
    # The records themselves, counted: a HATCH that states no boundary is a fill with nothing to
    # be the fill of, and a fill with no lines is a boundary and no fill. One of either is a fact
    # and a hundred are a number; neither may go quiet.
    _regions = ((getattr(drawing, "hatch", None)
                 or (getattr(drawing, "meta", None) or {}).get("hatch") or {}).get("regions") or [])
    hatch_records = {"records": len(_regions),
                     "areas_repeated_by_handle": getattr(_concrete_areas, "repeated", 0),
                     "with_lines": sum(1 for r in _regions if r.get("line_handles")),
                     "with_a_boundary": sum(1 for r in _regions if r.get("loops")),
                     "without_a_boundary": sum(1 for r in _regions if not r.get("loops")),
                     "areas_read": len(concrete_areas)}
    axis_labels = _axis_labels(drawing, axis_layers, grid)

    # Coverage: how much of the file has a shape in the model. `unread` counts record types
    # the decoder does not support; it never said whether a primitive that was read became
    # anything. This does: every primitive has an id, every element names the primitives it
    # was measured from, and the difference is the number that is printed.
    referenced = set()
    for group in (walls, plates, openings, columns, stairs, curved, legend_items, dimensions):
        for element in group:
            for prim_id in element.get("prims") or ():
                if prim_id:
                    referenced.add(prim_id)
    total_prims = len(drawing.prims)
    loose = defaultdict(int)
    for prim in drawing.prims:
        if prim.get("id") in referenced:
            continue
        loose[f"{prim['type']} on {prim['layer'] or '(no layer)'}"] += 1
    coverage = {
        "primitives": total_prims,
        "modelled": len(referenced),
        "unmodelled": total_prims - len(referenced),
        # What the rest of the file is: a count with no names is as unhelpful as "unread". Every
        # bucket is published. This was cut at twelve, and the buckets past the twelfth were
        # dropped by a slice that reported nothing - the same defect as a cap in the decoder.
        "unmodelled_by": dict(sorted(loose.items(), key=lambda kv: -kv[1])),
        "unmodelled_by_buckets": len(loose),
    }
    # A body whose length is not twice its thickness is a pier, not a wall: 700 mm long and
    # 600 mm thick is a column in every structural drawing, and counting it as a wall puts a
    # concrete pier into a masonry take-off. The threshold is a named parameter with its
    # reason, the accepted band in design is 2 to 3, and 2 is the one that catches the
    # near-square element; what it takes out is listed by name rather than dropped.
    walls, piers, unmeasured = _split_piers(walls)
    # The form was decided before this split, so its sentence counted the walls as they stood
    # then: on 08-.dwg it said "118 walls, each paired from two faces" beside a list of 109, and
    # the sentence was false about the nine that left. Two numbers for one thing, in one output.
    # The sentence is written from the list it describes, and what left is named with its number.
    if wall_form == "two_faces":
        wall_form_reason = (f"{len(walls)} walls, each paired from two faces on "
                            f"{len({w['layer'] for w in walls})} layer(s)")
        if piers:
            wall_form_reason += (f"; {len(piers)} more bodies were taken out as piers, each "
                                 f"shorter than {WALL_ASPECT:g} times its thickness, and every "
                                 f"one is listed by id in `piers`")
    # Every door and window symbol on its own layer is counted by name, placed or not: a symbol
    # the rules could not place is a number in the answer, never a silence. A door and the
    # opening it fills are two different counts on purpose - a double door is one opening with
    # two leaves - and the model says both so neither has to be guessed from the other.
    _door_symbols = [s for s in (named or []) if (s.get("kind") or "").lower() == "door"]
    _window_symbols = [s for s in (named or []) if (s.get("kind") or "").lower() == "window"]
    # A symbol is placed when an opening names it, and an opening names it in `leaves` - the
    # leaves ARE the symbols the opening was read from. Reading only `symbol` counted 0 placed
    # symbols beside 119 symbols that are placed in openings: the field exists and is empty, and
    # the link was in the field beside it.
    _placed_ids = {sid for opening in openings
                   for sid in list(opening.get("symbol") or []) + list(opening.get("leaves") or [])
                   if sid}
    _door_placed = sum(1 for s in _door_symbols if s.get("id") in _placed_ids)
    _window_placed = sum(1 for s in _window_symbols if s.get("id") in _placed_ids)
    counts = {
        "door_symbols": len(_door_symbols),        "window_symbols_read": len(_window_symbols),
        "door_symbols_placed": _door_placed,
        "window_symbols_placed": _window_placed,
        "doors_unmatched": sum(1 for s in _door_symbols if s.get("id") not in _placed_ids),
        "windows_unmatched": sum(1 for s in _window_symbols if s.get("id") not in _placed_ids),
        # Two names for two things, because one name for both was a number nobody could check:
        #   symbols_placed  - door and window symbols that were placed, and nothing else. It is
        #                     the definition, so it equals door_symbols_placed +
        #                     window_symbols_placed in every drawing.
        #   ids_on_openings - every id any opening carries in its `symbol` list. An opening can
        #                     carry an id that is not a door or window symbol at all, so this is
        #                     greater than the symbols whenever that happens. Measured on a
        #                     generated plan with one door and one window: 4 ids, 0 symbols.
        # On 26-3 the two agree at 119 (87 + 32) - which is why one name looked sufficient.
        "symbols_placed": _door_placed + _window_placed,
        "ids_on_openings": len(_placed_ids),
        # Placements, not symbols: a leaf claimed by two openings is one symbol counted twice,
        # and the two numbers have to be visible side by side for that to be findable.
        # The leaves are the symbols the opening was read from, and `symbol` is empty: counting
        # it read 0 door leaves placed beside 87 door symbols placed, and the two are the same
        # thing seen twice.
        "door_leaves_placed": sum(1 for opening in openings if (opening.get("kind") or "") == "door"
                                  for _sid in (list(opening.get("symbol") or [])
                                               + list(opening.get("leaves") or []))),
        "suspects": len(suspects),
        "slabs": len(slabs),
        # The pier test needs a length and a thickness. A wall that arrives without a
        # measurable length - a curved wall carries a radius and a sweep, not a length - is
        # not a pier and is not dropped: it is counted here, so a test that could not run is
        # a number in the answer instead of a silence.
        "pier_test_unmeasured": len(unmeasured),
        # `walls` counts the walls the drawing drew. A wall that exists only because an opening
        # pointed at it is counted under its own name - 26-3 has two, W015 and W040, and they
        # were dead references before the bodies were extended to cover their own openings.
        # Which layers derived a thickness from their own faces, and which fell back to the
        # fixed band. The band is where walls come from: a layer that derived none and a layer
        # that derived a wide one are two different readings of the same drawing.
        "thickness_bands": {layer: {"values_mm": band.get("values"),
                                    "lo_mm": min(band["values"]) if band.get("values") else None,
                                    "hi_mm": max(band["values"]) if band.get("values") else None,
                                    "gaps": band["gaps"], "supported": band["supported"],
                                    "source": band["source"],
                                    "expanded_from_caps": band.get("expanded_from_caps") or [],
                                    "dropped_outside_the_wall_bounds":
                                        band.get("dropped_outside_the_wall_bounds") or [],
                                    "thickness_out_of_band": band.get("thickness_out_of_band") or []}
                            for layer, band in sorted(thickness_bands.items())},
        # A fill's lines are not primitives. The drawing's own count must not be inflated by a
        # representation of a fill, and a click on a hatch must hit the fill and not one of its
        # lines. So the lines stay inside the fill's record, counted and referenced, and this
        # block is where that is said in the payload rather than in a comment nobody reads.
        "hatch_fills": fills,
        "hatch_fills_note": (
            "the fill's lines are not primitives: %s lines sit inside %s fills, every one of them "
            "in the fill's own record and none of them in the drawing's primitives; a click on a "
            "hatch is the fill itself, never a line"
            % (fills.get("lines"), fills.get("slabs"))),
        # The fixed list is the prior; these are the distances the drawing closed on that the
        # list did not have. Each one names its layer, its thickness, how many times the layer
        # closed on it and handles to look at, so no thickness in a reading is a number that
        # came from nowhere. A distance outside the band a wall can have is not silently dropped:
        # it is counted apart as `thickness_out_of_band`.
        "thickness_expansions": [
            dict(entry, layer=layer)
            for layer, band in sorted(thickness_bands.items())
            for entry in (band.get("expanded_from_caps") or [])],
        "thickness_out_of_band": [
            dict(entry, layer=layer)
            for layer, band in sorted(thickness_bands.items())
            for entry in (band.get("thickness_out_of_band") or [])],
        # The same distances, added up: what the drawing closes on that the fixed list does not
        # accept as a wall. This is a record of what the drawing says, and it is never trimmed to
        # the ones that were used.
        "thickness_out_of_band_by_thickness": [
            {"layer": layer, "thickness_mm": thickness, "times_closed": times,
             "sample_handles": handles}
            for layer, thickness, times, handles in sorted({
                (entry["layer"], entry["thickness_mm"], entry["times_closed"],
                 tuple(entry["sample_handles"]))
                for entry in [
                    dict(e, layer=layer)
                    for layer, band in thickness_bands.items()
                    for e in (band.get("thickness_out_of_band") or [])]})],
        "layers_without_a_band": sorted({seg["layer"] for seg in segs} - set(thickness_bands)),
        # A wall is counted when it came from a face pair - or when it is a model's own
        # element, which never came from a pair of faces and is a wall all the same. Without
        # the second half a one-wall IFC fixture reported `walls: 0` with one wall in the list.
        "walls_measured": len(walls) - len([wall for wall in walls
                                           if wall["id"] not in walls_from_face_pairs
                                           and (wall.get("form") or "") != "bim outline"]),
        # A wall whose thickness the drawing does not settle is counted under its own name, and
        # the number that says how many walls the reading stands behind is the sum of the two.
        "walls_assumed": sum(1 for wall in walls if wall.get("certainty") == "assumed"),
        "walls": (len(walls) - len([wall for wall in walls
                                    if wall["id"] not in walls_from_face_pairs
                                    and (wall.get("form") or "") != "bim outline"]))
                  + sum(1 for wall in walls if wall.get("certainty") == "assumed"),
        # The walls that exist because a body was extended to cover its own openings: the
        # drawing has them, and before the extension their openings pointed at nothing.
        "walls_added_by_opening_extension": sorted(wall["id"] for wall in walls
                                                   if wall["id"] not in walls_from_face_pairs),
        # Counted on the walls this payload publishes, not on the list the rule kept while it ran:
        # one of the walls an opening reached past is a pier in the final reading, and a count of
        # 57 with 56 walls carrying the number is two answers to one question.
        "walls_with_openings_beyond_their_end": sum(1 for w in walls if w.get("opening_overhang_mm")),
        # Every wall that carries the number is named. This list was cut at twenty while
        # fifty-four walls carried it, so thirty-four names were dropped by a slice nobody
        # counted - the same defect as a cap in the decoder, one layer up.
        "walls_with_openings_beyond_their_end_named": [w["id"] for w in walls
                                                       if w.get("opening_overhang_mm")],
        # A curved wall is a wall. It is counted apart because its geometry is a ring with two
        # radii, not a pair of straight faces, and folding it in silently would change what every
        # wall count in the project means. The total travels beside it so nobody adds them up in
        # their head: 26-3 is 185 straight + 1 curved = 186.
        "walls_total": len(walls) + len(curved),
        # A drawing whose unit could not be chosen is counted in its own units, and the walls
        # are named here rather than presented as millimetres: a wall measured in units nobody
        # can name is not a wall of that many millimetres.
        "walls_unscaled": len(bodies) if drawing.meta.get("scale_mm") is None else 0,
        "unit_unresolved": drawing.meta.get("scale_mm") is None,
        "unit_unresolved_reason": (drawing.meta.get("units_detail") or {}).get("unit_unresolved_reason"),
        "piers": len(piers),
        # An opening is a gap the wall's own lines leave. An opening with no gap is named here
        # by count, and each one says `cut_by: no_gap`: not a cut, not a zero.
        "openings_without_a_gap": sum(1 for opening in openings
                                      if not opening.get("gap_between")),
        # A model's elements are also linework, and the drawing rules pair linework. Those
        # walls are the elements counted a second time: named here, not counted there.
        "walls_from_model_outlines_not_counted": len(doubled_walls),
        "walls_axis_only": len(axis_walls),
        "plates": len(plates),
        "openings": len(openings),
        "opening_leaves": len(opening_leaves),
        "legend_items": len(legend_items),
        "doors": sum(1 for o in openings if o["kind"] == "door"),
        # A gap in a wall with no door or window symbol in it is still an opening: the wall is
        # cut. It is counted here rather than folded into doors or windows, because the drawing
        # did not say which it is.
        "openings_unclassified": sum(1 for o in openings if o["kind"] == "opening"),
        # Two numbers, two meanings. `windows` counts windows that are openings in a wall
        # body; `window_symbols` counts every window symbol the drawing carries, wherever it
        # stands. A definition that only sees gaps drops the second to zero in silence, so the
        # difference is counted and named: in a curtain wall, or in no wall at all.
        "windows": sum(1 for o in openings if o["kind"] == "window"),
        "window_symbols": (sum(1 for o in openings if o["kind"] == "window")
                           + sum(1 for l in opening_leaves if (l.get("kind") or "").lower() == "window")),
        "windows_on_curtain_wall": sum(1 for l in opening_leaves if l.get("host") == "curtain_wall"),
        "windows_unhosted": sum(1 for l in opening_leaves
                                if (l.get("kind") or "").lower() == "window" and l.get("host") == "none"),
        "columns": len(columns),
        "stairs": len(stairs),
        "curved_walls": len(curved),
        # The envelope: one surface per stack of parallel facade lines, and how many of the
        # file's curtain primitives those surfaces were measured from. Two numbers, two
        # meanings - a primitive the panels did not use is a mullion tick or a symbol, not a
        # surface, and the difference is printed rather than assumed to be zero.
        "facades": sum(1 for f in facades if f.get("form") == "curtain_wall"),
        "facade_details": sum(1 for f in facades if f.get("form") == "facade_detail"),
        "facade_prims": len({p for f in facades for p in f["prims"]}),
        "curtain_prims": sum(1 for prim in building.prims
                             if prim["layer"] in curtain_layers),
        # Every room the plan holds. The count used to be the measured ones only, under the
        # name "rooms", so 26-3 reported 0 rooms while it carried 3 - a number whose name says
        # more than it counted. The certainty is the split beside it, not a filter inside it.
        "rooms": len(rooms),
        "rooms_measured": sum(1 for room in rooms if room.get("certainty") == "measured"),
        # A room closed out of the walls around it is derived, not measured: the drawing never
        # states the space, the reader infers it. Counted apart so a number that stands on the
        # file is never mixed with a number that stands on an inference.
        "rooms_derived": sum(1 for room in rooms if room.get("certainty") != "measured"),
        "rooms_suspect": sum(1 for room in rooms if room.get("certainty") == "suspect"),
        # The model's straight axes, under the name the page has drawn since it could draw a
        # grid, and beside it the two numbers that make it readable: what sits on the sheet
        # and what turns. A total alone was the number that misled.
        "grid_lines": len(grid),
        # Two counts, two names: a line of the grid, and an axis primitive on the page. They
        # are not the same number and calling both "grid lines" is how 16 axes went missing.
        "grid_lines_model": sum(1 for line in grid if line.get("space") != "paper"),
        # An axis is a direction and an offset: the same axis drawn on two layers is one axis
        # drawn twice. 50 lines, 33 axes, because 13 offsets are drawn on both axis layers.
        "grid_axes_distinct": len({(line.get("o"), round(float(line.get("off") or 0.0), 1))
                                   for line in grid if line.get("space") != "paper"}),
        # The sheet's own copy of the grid: the model is recognised from model space, so no
        # line of `grid` is ever on paper and the field read zero. Counted from the sheet's
        # primitives directly, which is where the 200 axes on the printed sheet live.
        "grid_axes_on_paper": _axis_on_paper(drawing, axis_layers),
        "grid_axes_bent": len(getattr(_grid, "bent", []) or []),
        # The axis layer adds up: a line of the grid, an axis with a bent tail, a bubble leader
        # drawn at an angle, and a bubble block. Four things, four names, and their sum is what
        # the layer holds.
        "grid_axes_leads": sum(1 for item in (getattr(_grid, "skipped", []) or [])
                               if item.get("reason") == "no_axis_aligned_run"),
        "grid_axes_blocks": sum(1 for item in (getattr(_grid, "skipped", []) or [])
                                if item.get("reason") == "not_linework"),
        "grid_axes_skipped": len(getattr(_grid, "skipped", []) or []),
        # The building's elevations and the sheet's, apart: the drawing states its storeys in
        # its own words and the printed sheet keeps its own copy of them.
        "level_annotations": len(level_annotations),
        # What the sheet carries, by name, so nothing on it is silently counted as the
        # building and nothing on it is silently lost.
        "sheet_only_primitives": len(sheet_prims),
        "level_annotations_on_paper": level_annotations_on_paper,
        "storeys": len(storeys),
        "storeys_on_paper": len(storeys_on_paper),
        "dimensions": len(dimensions),
        "dimension_chains": len(dimension_chains),
        "axis_labels": len(axis_labels),
        "hatched_walls": sum(1 for wall in walls if wall.get("hatched")),
        # The name says what it measures: this counts openings whose perpendicular distance to
        # the wall's axis is inside its thickness. It says nothing about the station, and calling
        # it "inside the wall" is how a door at station 9,525 on an 8,400 mm wall read as inside.
        "openings_within_wall_thickness": sum(1 for opening in openings
                                              if opening.get("inside_wall")),
        # The leaf count that belongs to the opening, and the one that belongs to no opening:
        # a door leaf inside its gap is a leaf of that door, not a loose symbol on the page.
        "leaves_in_openings": sum(len(opening.get("leaves") or []) for opening in openings),
        "leaves_unattached": sum(1 for leaf in opening_leaves if not leaf.get("opening_index")),
        "openings_with_leaves": sum(1 for opening in openings if opening.get("leaves")),
        "openings_on_plate": sum(1 for opening in openings if opening.get("host_type") == "plate"),
        "slabs_from_fills": fills["slabs"],
        "slab_area_from_loops_in_file_units": fills.get("slab_area_from_loops_in_file_units"),
        "slab_area_from_loops_in_mm": fills.get("slab_area_from_loops_in_mm"),
        "unit_scale_applied": fills.get("unit_scale_applied"),
        "hatch_fill_lines": fills["lines"],
        "hatch_fill_lines_in_element": fills["lines_in_element"],
        "hatch_fill_ambiguous_regions": fills["ambiguous_regions"],
        "hatch_fill_ambiguous_lines": fills["ambiguous_lines"],
        # A line on a wall layer that became no wall is named here with the reason it did not:
        # silence is how a rule that leaves real ink out of the count looks like a clean reading.
        "wall_end_caps": _end_caps_summary(_wall_end_caps(segs, walls)),
        "unpaired_ink": _unpaired_ink(segs, bodies, thickness_bands, walls,
                                      claimed={cap["prim"] for cap in
                                               _wall_end_caps(segs, walls)}),
        **coverage,
    }
    # The pairing's own counters, which `_facade_walls` computed and the payload never carried:
    # how many walls the pairing formed, how many duplicates it merged, how many interior pairs it
    # refused, and how many alternatives it dropped. A wall built by a rule with no count of what
    # the rule did is a number nobody can check.
    counts.update(facade_counts)
    # A host that is not a wall is not a host, and an opening's gap pair is the walls that stand
    # now rather than the ids read before the merge. The rule lives in one function that the model
    # calls too: the plan counted 8 openings with no wall and the model 11, and the three were the
    # openings whose named wall is not in the final list - a disagreement between two doors onto
    # the same drawing, not a wrong number on either side.
    from .model import hosts_on_the_final_walls

    hosts_on_the_final_walls(openings, walls)
    counts["opening_sides"] = _opening_sides
    counts["openings_rebound"] = _opening_rebounds
    counts["openings_with_a_handle"] = _opening_handles
    # What the collinear merge took: pieces absorbed into a longer wall, the faces carried over
    # with them, and the twins marked on the wall they repeat. `pieces_absorbed` is the number of
    # bodies that stopped being walls of their own; it is not a wall count, and it does not move
    # `walls`. Without it the merge reports only its result, and a reader that drops a piece it
    # absorbed reads exactly like one that never saw it.
    counts["merge"] = dict(merge_counts)
    # A wall count that does not say which walls it counted is one number answering two
    # questions: 26-3's 220 walls are 180 inside the building and 40 on its envelope, and one of
    # the envelope walls is 43,050 mm. A person reading "220 walls" cannot tell that from a plan
    # whose 220 walls are all inside it.
    _interior = [w for w in walls if w.get("form") != "facade"]
    _facade = [w for w in walls if w.get("form") == "facade"]
    counts["interior_walls"] = {"count": len(_interior),
                                "length_mm": round(sum(w.get("length") or 0.0
                                                       for w in _interior), 1)}
    counts["facade_walls"] = {"count": len(_facade),
                              "length_mm": round(sum(w.get("length") or 0.0
                                                     for w in _facade), 1)}
    # `walls_total` was a number before this split and stays one: a field that changes its type
    # under the same name breaks every reader of it, and the count is what it always answered.
    # The length is its own name beside it.
    # `walls_total` counted the curved wall before this split and still does: the interior and
    # facade parts are the straight walls, and a curved wall is a wall of its own with its own
    # length. Taking it out of the total would have made the number move by one for a reason
    # nobody reading it could see.
    counts["walls_total"] = len(_interior) + len(_facade) + len(curved or ())
    counts["walls_total_length_mm"] = round(counts["interior_walls"]["length_mm"]
                                            + counts["facade_walls"]["length_mm"], 1)
    # A wall's length is two numbers, and one number cannot answer both questions: the ink that
    # is solid, and the run through the openings the drawing puts in it. 26-3's 32 facade windows
    # are 2,740 mm each and its 66 interior doors 94,400 mm together, and a wall that stops at
    # every one of them is not the same wall as one that runs through them. The shell reads the
    # run; this reader read the solid part; both were called "the wall length".
    _opening_width_on = {}
    for opening in openings:
        host = opening.get("host")
        if opening.get("host_type") != "wall" or not host:
            continue
        _opening_width_on[host] = _opening_width_on.get(host, 0.0) + (opening.get("width") or 0.0)
    _through = sum(_opening_width_on.get(w["id"], 0.0) for w in walls)
    counts["wall_length_solid_mm"] = counts["walls_total_length_mm"]
    counts["wall_length_through_openings_mm"] = round(counts["walls_total_length_mm"] + _through, 1)
    counts["openings_on_walls"] = {"count": sum(1 for o in openings
                                                if o.get("host_type") == "wall" and o.get("host")),
                                   "width_mm": round(_through, 1)}
    # A clear width outside what a door is says so: four of 26-3's gap openings read 200 mm and
    # two read 3,060 mm, and a total that swallowed them would be a passage nobody can walk
    # through counted as a door. They stay in the count and are named here, with their handles.
    _narrow, _wide = [], []
    for o in openings:
        width = o.get("clear_width_mm")
        if width is None:
            continue
        if width < 600.0:
            _narrow.append({"gap_between": o.get("gap_between"), "host": o.get("host"),
                            "source": o.get("source"), "clear_width_mm": width,
                            "handles": o.get("prim_handles") or []})
        elif width > 3100.0:
            _wide.append({"gap_between": o.get("gap_between"), "host": o.get("host"),
                          "source": o.get("source"), "clear_width_mm": width,
                          "handles": o.get("prim_handles") or []})
    # A double door is a door: 3,060 mm is two leaves of 1,530, and a rule that called it
    # impossible would have deleted two real doors from the drawing. The bound is 3,100 and the
    # leaves say whether a wide opening is two doors or one hole.
    _double = [{"opening": o.get("id"), "clear_width_mm": o.get("clear_width_mm"),
                "leaves": o.get("leaves") or []} for o in openings
               if (o.get("clear_width_mm") or 0.0) > 3000.0 and len(o.get("leaves") or []) >= 2]
    counts["clear_width_outside_a_door"] = {
        "narrower_than_600_mm": _narrow, "wider_than_3100_mm": _wide,
        "double_leaf_doors": _double,
        "count": len(_narrow) + len(_wide),
        "rule": "a clear width under 600 mm is not a door a person walks through, and over "
                "3,100 mm it is not one door; a double door is two leaves, and it is named as "
                "one rather than called impossible. Every one of these stays in the count and "
                "is named by its handles"}
    # Every quantity names where it was measured from and in what unit. A number whose source is
    # only on the file, not on the number, is a number a reader has to take on trust: the unit was
    # declared by the header and written by the converter, and each of these was measured off the
    # drawing's own geometry in millimetres.
    counts["reference_check"] = _reference_check(drawing, walls)
    # What the axis filter took, by reason: a face snapped to an axis is not the same as one
    # dropped, and neither is the same as a fill.
    counts["segments_report"] = _segments_report
    counts["measurement"] = {
        "unit": "mm",
        "unit_source": ("the file's declared $INSUNITS, applied once in the DXF walk; see "
                        "meta.unit for what was declared and what was applied"),
        "quantities": {
            "walls": "the face pairs in the drawing's own linework",
            "facade_walls": "the paired faces along the envelope, one strip per pair",
            "plates": "the closed loop of each plate",
            "columns": "each column block's own extent at its insertion point",
            "openings": ("the gap between two wall bodies, or the symbol's own extent inside a "
                         "wall; each opening carries its own measured_from"),
            "fill_area": "the shoelace of the hatch's own loops, in the file's units squared",
            "dimension_value": "group 42 of the DIMENSION record, which is the drawing's own number",
        }}
    # One field, one question. `certainty` answers "is this element there", and `measure_certainty`
    # answers "how much of its size does the drawing state". A symbol drawn inside a wall is
    # observed - it was seen on the sheet - while the width taken from that symbol is derived,
    # because the symbol does not state a width; and no opening's height is drawn anywhere in the
    # plan, so that measure is named unknown rather than left as a number nobody read.
    for _o in openings:
        _existence = _o.get("certainty") or ""
        _o["measure_certainty"] = {
            "width": "measured" if _existence == "measured" else "derived",
            "height": "unknown",
            "height_reason": "the plan reads the opening's footprint; no height is drawn for it",
        }
    for _w in walls:
        _w["measure_certainty"] = {
            "thickness": "assumed" if _w.get("certainty") == "assumed" else "measured",
            "thickness_basis": (_w.get("thickness_source")
                                or "two faces paired, thickness is the distance between them"),
        }

    # The ladder, with each rung set where the reading happened and nothing promoted on its own.
    # A wall is derived: it exists because two faces were paired, not because the file says
    # "wall". An opening read from a gap is derived the same way; one read from a symbol is
    # observed, because the symbol is drawn. A level named from the sheet's title is inferred:
    # the sheet says "Level 4" and the building was not consulted. Nothing here is approved -
    # approval is a person's act and no reading can reach it.
    _LADDER = ("observed", "derived", "inferred", "assumed", "approved")
    _opening_rungs = {}
    for _o in openings:
        _rung = opening_rung(_o)
        _opening_rungs[_rung] = _opening_rungs.get(_rung, 0) + 1
    # The rung is set where the reading happened. A unit the file declares is read off the file,
    # so it is observed; a unit the reader worked out is inferred. The lookup used to ask
    # `meta["unit"]["declared"]`, a key the Drawing does not carry - so the answer was always
    # "inferred", and 26-3, which declares metres in its header, was labelled a guess. A missing
    # key is not evidence of a guess any more than it is evidence of a reading.
    _declared_unit = (drawing.meta or {}).get("declared_unit") or {}
    _unit_rung = "observed" if _declared_unit.get("insunits") else "inferred"
    counts["certainty"] = {
        "ladder": list(_LADDER),
        "walls": _wall_rungs(walls),
        "openings": _opening_rungs,
        "unit": {_unit_rung: 1},
        "approved": 0,
        "rule": ("a rung is set where the reading happened; nothing is promoted automatically, "
                 "and approved is a person's act that no reading can reach")}
    counts["openings_on_no_wall"] = openings_with_no_wall(openings)
    # The facade, as the drawing draws it: panels with a pitch, an extent from the first panel to
    # the last, and the windows between them. A facade measured by its panels is 256,720 mm on
    # 26-3; measured from end to end it is 372,160 mm; through its windows it is 344,400 mm. One
    # number called "facade length" would be wrong for two of the three questions.
    _facade_by_line = {}
    for w in _facade:
        (fx1, fy1), (fx2, fy2) = w["start"], w["end"]
        if abs(fy1 - fy2) < 1.0:
            key, a, b = ("H", round(fy1, 1)), min(fx1, fx2), max(fx1, fx2)
        elif abs(fx1 - fx2) < 1.0:
            key, a, b = ("V", round(fx1, 1)), min(fy1, fy2), max(fy1, fy2)
        else:
            continue
        _facade_by_line.setdefault(key, []).append((a, b))
    _pitches = {}
    _extent = 0.0
    for key, spans in _facade_by_line.items():
        spans.sort()
        _extent += spans[-1][1] - spans[0][0]
        starts = [span[0] for span in spans]
        for i in range(len(starts) - 1):
            pitch = round(starts[i + 1] - starts[i], 1)
            _pitches[pitch] = _pitches.get(pitch, 0) + 1
    _panel_length = counts["facade_walls"]["length_mm"]
    counts["facade_panels"] = len(_facade)
    counts["facade_panel_length_mm"] = _panel_length
    counts["facade_extent_mm"] = round(_extent, 1)
    counts["facade_pitch_mm"] = sorted(_pitches, key=lambda v: -_pitches[v])[0] if _pitches else None
    counts["facade_pitches_mm"] = sorted(_pitches)
    counts["facade_solid_ratio"] = (round(_panel_length / _extent, 3) if _extent else None)
    counts["facade_lines"] = {f"{k[0]}@{k[1]:g}": len(v) for k, v in _facade_by_line.items()}
    # The gaps between the panels, and what is in each: a window, or nothing. The four 6,940 mm
    # gaps are the corners - the drawing puts nothing in them, and a corner is not a gap in a
    # wall. Named, because "facade_extent minus the panels minus the windows" is a subtraction
    # nobody can check against the drawing.
    _glazed = 0.0
    _corner_zones = []
    for key, spans in _facade_by_line.items():
        spans.sort()
        for index in range(len(spans) - 1):
            gap_from, gap_to = spans[index][1], spans[index + 1][0]
            if gap_to - gap_from <= 0.0:
                continue
            window = None
            for opening in openings:
                if opening.get("kind") != "window":
                    continue
                center = opening.get("center") or (0.0, 0.0)
                along, across = (center[0], center[1]) if key[0] == "H" else (center[1], center[0])
                if gap_from - 1.0 <= along <= gap_to + 1.0 and abs(across - key[1]) <= 600.0:
                    window = opening
                    break
            if window is not None:
                _glazed += gap_to - gap_from
            else:
                _corner_zones.append({"line": f"{key[0]}@{key[1]:g}",
                                      "from_mm": round(gap_from, 1), "to_mm": round(gap_to, 1),
                                      "length_mm": round(gap_to - gap_from, 1),
                                      "state": "nothing_drawn"})
    # A bay is one panel and the opening beside it, measured from one panel's start to the next:
    # the pitch is the drawing's, the panel and the opening are what it is made of, and the layers
    # inside the opening say whether it is glazed, framed or empty. Counted per line, because a
    # total over four lines hides a line whose bays are all different.
    _bays = []
    for key, spans in _facade_by_line.items():
        spans.sort()
        for index in range(len(spans) - 1):
            bay_from, bay_to = spans[index][0], spans[index + 1][0]
            gap_from, gap_to = spans[index][1], spans[index + 1][0]
            if bay_to - bay_from <= 0.0:
                continue
            layers = set()
            for prim in drawing.prims:
                if prim.get("space") == "paper":
                    continue
                pts = prim.get("pts") or ()
                if not pts:
                    continue
                xs = [p[0] for p in pts]
                ys = [p[1] for p in pts]
                if key[0] == "H":
                    if max(xs) < gap_from - 1.0 or min(xs) > gap_to + 1.0:
                        continue
                    if max(ys) < key[1] - 600.0 or min(ys) > key[1] + 600.0:
                        continue
                else:
                    if max(ys) < gap_from - 1.0 or min(ys) > gap_to + 1.0:
                        continue
                    if max(xs) < key[1] - 600.0 or min(xs) > key[1] + 600.0:
                        continue
                layers.add(prim.get("layer"))
            roles_here = sorted({(drawing.layers.get(name) or {}).get("role") or "other"
                                 for name in layers})
            # Whether the opening carries a window is the opening's own fact, not a guess from
            # whatever else shares the band: the four 6,940 mm openings sit in the middle of a
            # side and the geometry near them is the building, not glazing.
            has_window = False
            for candidate in openings:
                if candidate.get("kind") != "window":
                    continue
                centre = candidate.get("center") or (0.0, 0.0)
                along, across = ((centre[0], centre[1]) if key[0] == "H"
                                 else (centre[1], centre[0]))
                if gap_from - 1.0 <= along <= gap_to + 1.0 and abs(across - key[1]) <= 600.0:
                    has_window = True
                    break
            _bays.append({"line": f"{key[0]}@{key[1]:g}",
                          "bay_from_mm": round(bay_from, 1), "bay_to_mm": round(bay_to, 1),
                          "pitch_mm": round(bay_to - bay_from, 1),
                          "opening_mm": round(max(0.0, gap_to - gap_from), 1),
                          "opening_kind": ("glazed" if has_window else "nothing_drawn"),
                          # Why nothing is drawn in a bay: the four that are not glazed are the
                          # corner zones, where two facades meet and the 6,940 mm is the corner's
                          # own length. A bay saying "nothing_drawn" and nothing else reads like a
                          # gap in the reading; it is a corner in the building.
                          "opening_kind_reason": (
                              "a window sits in this opening" if has_window else
                              "no window in this opening: it is a corner zone, where two facades "
                              "meet, and its 6,940 mm is the corner's own length"),
                          "layers": sorted(name for name in layers if name),
                          "roles": roles_here})
    # The bays are the facade's own arithmetic: the panels between them plus the openings they
    # leave is the extent, end to end. A count of bays that does not add up to the facade it was
    # read from is a list of bays, not the facade.
    counts["facade_bays"] = {"count": len(_bays),
                             "by_kind": {kind: sum(1 for b in _bays if b["opening_kind"] == kind)
                                         for kind in sorted({b["opening_kind"] for b in _bays})},
                             "pitch_sum_mm": round(sum(b["pitch_mm"] for b in _bays), 1),
                             "opening_sum_mm": round(sum(b["opening_mm"] for b in _bays), 1),
                             "relation": ("facade_solid_mm + opening_sum_mm == "
                                          "facade_extent_mm"),
                             "named": _bays}
    counts["facade_glazed_mm"] = round(_glazed, 1)
    counts["facade_corner_zone"] = {"count": len(_corner_zones),
                                    "length_mm": round(sum(z["length_mm"]
                                                           for z in _corner_zones), 1),
                                    "named": _corner_zones}
    counts["facade_solid_mm"] = _panel_length
    # The run through the openings is the extent, corners and all: a facade that stops 6,940 mm
    # short at each corner is not the building's facade. 1,224,357.3 was the solid plus the
    # openings, and it left the four corner zones out - 27,760 mm a reader would have taken for
    # wall length.
    counts["wall_length_through_openings_mm"] = round(counts["walls_total_length_mm"]
                                                      + _through
                                                      + counts["facade_corner_zone"]["length_mm"], 1)
    # The reference check is recomputed here, against the walls this reading actually returns.
    # It was taken earlier, inside the linework pass, where a drawing whose walls come from a BIM
    # model has no linework walls yet: ten drawings came back with walls and no coverage at all,
    # because the check was run against an empty list and never run again.
    counts["reference_check"] = _reference_check(drawing, walls)
    out = {
        "walls": walls,
        "axis_walls": axis_walls,
        "wall_form": wall_form,
        "wall_form_reason": wall_form_reason,
        "plates": plates,
        "openings": openings,
        # A door or window symbol that is not a gap in a wall is a leaf, not an opening.
        "opening_leaves": opening_leaves,
        "legend_items": legend_items,
        "columns": columns,
        "stairs": stairs,
        "curved_walls": curved,
        "facades": facades,
        "rooms": rooms,
        "grid": grid,
        "level_annotations": level_annotations,
        "storeys": storeys,
        "storeys_on_paper": storeys_on_paper,
        "dimensions": dimensions,
        "dimension_chains": dimension_chains,
        "axis_labels": axis_labels,
        "counts": counts,
        "room_note": getattr(_rooms, "error", None),
        "suspects": suspects,
        "concrete_areas": concrete_areas,
        # The face pairs that were read and refused, by reason. A pair with no separation is a
        # wall the drawing drew and the reader could not stand up; it is counted here so the
        # refusal has a name instead of being a wall that never existed. Counted per pair of
        # faces, with the number of analyses that produced the count beside it and the pairs
        # themselves named by handle, because a total alone cannot be checked against the file.
        "refused_face_pairs": _refusals(refused_face_pairs),
        # The walls the file draws more than once, each pointing at the wall it repeats. Marked
        # rather than deleted, and not counted in `walls`: a drawing that repeats a wall has one
        # wall, and a reader that deletes the repeat silently cannot be told apart from one that
        # never saw it.
        "duplicate_walls": duplicate_walls,
        # The walls a layer's own thicknesses took away, named with their geometry and their
        # question, and split by whether a person has anything to decide about them.
        "thickness_excluded": thickness_excluded,
        "thickness_excluded_count": len(thickness_excluded),
        "thickness_needs_drawing_decision": [w for w in thickness_excluded
                                             if not w.get("not_a_wall")],
        "thickness_not_a_wall_count": sum(1 for w in thickness_excluded if w.get("not_a_wall")),
        "hatch_records": hatch_records,
        "slabs": slabs,
        "ledger": _ledger(drawing, used, segments_report=counts.get("segments_report"),
                           walls=walls, refused_layers=geometry_refused),
        "wall_height": wall_height,
        "walls_by_geometry": by_geometry,
        "walls_by_geometry_rule": geometry_rules,
        "wall_layer_warnings": wall_layer_warnings,
        "piers": piers,
        "excluded_wall_layers": excluded_wall_layers,
        "layers_used": {"wall": sorted(cut_wall_layers),
                        "wall_from_name": sorted(wall_layers - set(by_geometry)),
                        "wall_from_geometry": sorted(by_geometry), "door": sorted(door_layers),
                        "window": sorted(window_layers), "column": sorted(column_layers),
                        "stair": sorted(stair_layers), "axis": sorted(axis_layers)},
    }
    _name_by_handle(out, drawing)
    return out


def _name_by_handle(out, drawing):
    """Every element names its primitives by the file's own handle, beside this reading's id.

    `prims` holds ids this reading made up (`P00846`), and the number is a position in a list:
    two readings of the same drawing number the same primitive differently, so a wall can only be
    compared between them by the handle the file itself carries in group code 5. The handles are
    added here, once, for every element that has primitives - not invented, read from the file.
    """
    handle_of = {prim.get("id"): prim.get("handle") for prim in drawing.prims}
    for key in ("walls", "axis_walls", "plates", "openings", "opening_leaves", "columns",
                "stairs", "curved_walls", "piers", "slabs", "facades", "duplicate_walls",
                "thickness_excluded", "walls_by_geometry"):
        for element in out.get(key) or ():
            if not isinstance(element, dict) or "prim_handles" in element:
                continue
            ids = [p if isinstance(p, str) else (p[0] if isinstance(p, (tuple, list)) and p else None)
                   for p in (element.get("prims") or ())]
            handles = [h for h in (handle_of.get(i) for i in ids) if h]
            if handles:
                element["prim_handles"] = handles


def _is_cut(name: str) -> bool:
    from .drawing import is_cut_layer
    return is_cut_layer(name)

def _bim_elements(drawing):
    """Elements from a model's own outlines: a wall's solid, a column's section, an opening.

    A DXF draws a wall as two faces and the reader pairs them. A BIM model hands over the
    element itself, so there are no faces to pair and nothing for that rule to find: the
    walls were in the file and the count said zero. Here the outline is the element - a wall
    becomes its centreline and its thickness, a column its section, a slab its edge, and an
    opening is placed on the wall it sits in.
    """
    found = {"walls": [], "columns": [], "plates": [], "stairs": [], "openings": [], "rooms": [],
             "slabs": []}
    for prim in drawing.prims:
        if prim.get("type") != "poly" or not prim.get("closed"):
            continue
        # Only a model's own elements. A drawing also has closed outlines - a column drawn as
        # a square, a room boundary - and reading those as BIM elements would count every
        # column twice and every wall twice. The IFC read names its layers `IFC/<type>`, and
        # that name is the evidence this is a model, not a drawing.
        if not (prim.get("layer") or "").startswith("IFC/"):
            continue
        role = drawing.layers.get(prim["layer"], {}).get("role")
        if role not in ("wall", "column", "slab", "stair", "door", "window", "space"):
            continue
        pts = prim.get("pts") or []
        if len(pts) < 3:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        width, depth = x1 - x0, y1 - y0
        if width <= 0 or depth <= 0:
            continue
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        handle = prim.get("handle") or ""
        if role == "wall":
            path_points, thickness = _wall_path(pts)
            if len(path_points) < 2:
                continue
            if thickness <= 0:
                # An outline whose area does not divide into a thickness is still a wall; it
                # is drawn at the common wall thickness rather than dropped from the count.
                thickness = 200.0
            start, end = path_points[0], path_points[-1]
            found["walls"].append({"id": handle or f"ifc-wall-{len(found['walls'])}",
                                   "start": [round(start[0], 1), round(start[1], 1)],
                                   "end": [round(end[0], 1), round(end[1], 1)],
                                   "path": [[round(x, 1), round(y, 1)] for x, y in path_points],
                                   "thickness": round(thickness, 1), "layer": prim["layer"],
                                   "form": "bim outline", "source": "ifc"})
        elif role == "column":
            found["columns"].append({"center": [round(cx, 1), round(cy, 1)],
                                     "width": round(width, 1), "depth": round(depth, 1),
                                     "block": handle, "layer": prim["layer"]})
        elif role == "slab":
            # A slab is a floor plate, not a wall line: it is carried with its own outline and
            # its own area, and drawn as its outline rather than as an edge along a box.
            found["slabs"].append({"id": handle or f"ifc-slab-{len(found['slabs'])}",
                                   "bbox": [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)],
                                   "area_m2": round(_polygon_area(pts) / 1e6, 2),
                                   "outline": [[round(x, 1), round(y, 1)] for x, y in pts],
                                   "layer": prim["layer"], "source": "ifc"})
        elif role == "space":
            # A model names its rooms. A drawing leaves you to close them from the walls.
            found["rooms"].append({"bbox": [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)],
                                   "area": round(width * depth / 1e6, 2), "layer": prim["layer"]})
        elif role == "stair":
            found["stairs"].append({"bbox": [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)],
                                    "width": round(min(width, depth), 1),
                                    "length": round(max(width, depth), 1),
                                    "treads": 0, "layer": prim["layer"]})
        else:
            found["openings"].append({"id": handle or f"ifc-opening-{len(found['openings'])}",
                                      "kind": "door" if role == "door" else "window",
                                      "center": [round(cx, 1), round(cy, 1)],
                                      "width": round(width if role == "door" else width, 1),
                                      "layer": prim["layer"], "source": "ifc",
                                      "symbol": None, "host": None, "offset": None})
    return found

def _axis_of(points):
    """A wall's centreline and thickness from its own outline, not from a box around it.

    A wall that runs at an angle has a bounding box the size of the room it crosses. Taking
    that box as the wall drew two enormous walls across a building that has none: the plan
    said 146 walls and showed two. The longest edge of the outline is the wall's direction;
    the area over that length is its thickness; and the centreline is that edge moved in by
    half the thickness.
    """
    best = (0.0, None, None)
    for index, point in enumerate(points):
        following = points[(index + 1) % len(points)]
        length = math.hypot(following[0] - point[0], following[1] - point[1])
        if length > best[0]:
            best = (length, point, following)
    length, a, b = best
    if not a or length <= 0:
        return (0.0, 0.0), (0.0, 0.0), 0.0
    area = 0.0
    for index, point in enumerate(points):
        following = points[(index + 1) % len(points)]
        area += point[0] * following[1] - following[0] * point[1]
    area = abs(area) / 2.0
    thickness = area / length if length else 0.0
    cx = sum(p[0] for p in points) / len(points)
    cy = sum(p[1] for p in points) / len(points)
    midx, midy = (a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    nx, ny = -uy, ux
    sign = 1.0 if ((cx - midx) * nx + (cy - midy) * ny) >= 0 else -1.0
    shift = thickness / 2.0 * sign
    return ((midx + nx * shift, midy + ny * shift),
            (midx + nx * shift + ux * length, midy + ny * shift + uy * length),
            thickness)

def _ring_area(ring):
    """The area a closed ring encloses, from its own vertices."""
    total = 0.0
    for index, point in enumerate(ring):
        following = ring[(index + 1) % len(ring)]
        total += point[0] * following[1] - following[0] * point[1]
    return abs(total) / 2.0


def _quad_path(ring):
    """A four-cornered wall's centreline and thickness, from its two end caps.

    A wall read out of a model is most often a rectangle, and the rule that paired each vertex
    with the vertex half a ring away paired the diagonals: on a rectangle both diagonals meet
    at the centre, so the centreline collapsed to one point - 0 mm long and 440 m thick on
    ifc43-infra-bridge, which made every model wall a "pier" and left the file with no walls.

    The band's own rule holds for a rectangle, a parallelogram and a trapezoid alike: the
    centreline joins the midpoints of the two shorter edges - the caps - and the thickness is
    the area over that length. Area over length is the definition, and on a trapezoid it is
    the mean thickness, which is the only single number a tapered wall has.

    A square has four equal edges and no shorter pair; the tie goes to the first pair, so the
    thickness and the length are both the side and the direction comes from the caps. The
    check that the choice was a band at all is the one the caller can make: length x thickness
    has to equal the area the ring encloses.
    """
    edges = [math.hypot(ring[(i + 1) % 4][0] - ring[i][0], ring[(i + 1) % 4][1] - ring[i][1])
             for i in range(4)]
    # The caps are the opposite pair with the smaller total length. Opposite, not merely
    # shortest: two adjacent short edges are a corner, and the caps of a band never meet.
    pairs = sorted(((edges[0] + edges[2], 0, 2), (edges[1] + edges[3], 1, 3)))
    _span, first, second = pairs[0]
    middle = [((ring[k][0] + ring[(k + 1) % 4][0]) / 2.0,
               (ring[k][1] + ring[(k + 1) % 4][1]) / 2.0) for k in (first, second)]
    length = math.hypot(middle[1][0] - middle[0][0], middle[1][1] - middle[0][1])
    if length <= 0:
        return middle, 0.0
    return middle, _ring_area(ring) / length


def _wall_path(points):
    """A wall's centreline, following its outline round every corner it turns.

    A wall is not always one straight run: an L-shaped wall's outline has six corners, and a
    box around it is a rectangle the size of the corner it turns. The outline of a wall is
    two faces with end caps, so the vertex opposite each vertex across the outline is the
    other face: the midpoints between them are the wall's centreline, corner for corner.
    """
    ring = [tuple(p) for p in points]
    if len(ring) > 1 and math.hypot(ring[0][0] - ring[-1][0], ring[0][1] - ring[-1][1]) < 1e-6:
        ring = ring[:-1]
    if len(ring) < 4:
        return [ring[0], ring[-1]], 0.0
    if len(ring) == 4:
        # The common case, and the one the pairing rule below cannot do: a rectangular band's
        # diagonals share a midpoint. Its own rule is in _quad_path.
        return _quad_path(ring)
    if len(ring) % 2:
        # An odd outline is not two faces with caps; the longest edge is still the run of the
        # wall, so the centreline is that edge moved in by half its thickness.
        start, end, thickness = _axis_of(ring)
        return [start, end], thickness
    half = len(ring) // 2
    middle = [((ring[i][0] + ring[i + half][0]) / 2.0, (ring[i][1] + ring[i + half][1]) / 2.0)
              for i in range(half)]
    area = 0.0
    for index, point in enumerate(ring):
        following = ring[(index + 1) % len(ring)]
        area += point[0] * following[1] - following[0] * point[1]
    area = abs(area) / 2.0
    # Mean width, not area over the centreline: a wall outline that carries a large void is
    # not a band, and area over one run of it reported a 44 m thick wall. Twice the area over
    # the perimeter is the width of the band that has the same area and the same edge.
    perimeter = sum(math.hypot(ring[(i + 1) % len(ring)][0] - ring[i][0],
                               ring[(i + 1) % len(ring)][1] - ring[i][1])
                    for i in range(len(ring)))
    thickness = 2.0 * area / perimeter if perimeter > 0 else 0.0
    return middle, thickness

def _implausible(walls):
    """Walls that cannot be what they claim, named rather than drawn as if they could be.

    The measure is the drawing's own size: no wall in a building can be longer than the
    diagonal of that building, and no wall is 40 mm or 1.5 m thick. A wall that breaks either
    is not drawn quietly as if it were fine - it is recorded, with the number that broke it, so
    the person checking the drawing can see what the reader could not believe.
    """
    if len(walls) < 4:
        return []
    points = [p for w in walls for p in (w.get("path") or [w["start"], w["end"]])]
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    diagonal = math.hypot(max(xs) - min(xs), max(ys) - min(ys)) or 1.0
    out = []
    for wall in walls:
        length = _path_length(wall)
        thickness = wall["thickness"]
        if length > diagonal:
            out.append({"id": wall["id"],
                        "why": f"length {length / 1000:.1f} m is longer than the drawing's own "
                               f"diagonal {diagonal / 1000:.1f} m"})
        elif thickness > 1500 or thickness < 40:
            out.append({"id": wall["id"],
                        "why": f"thickness {thickness:.0f} mm is not a wall"})
    return out


def _polygon_area(points):
    """A closed outline's area, in the drawing's own units."""
    total = 0.0
    for index, point in enumerate(points):
        following = points[(index + 1) % len(points)]
        total += point[0] * following[1] - following[0] * point[1]
    return abs(total) / 2.0


def _path_length(wall):
    """The wall's own length, along every corner it turns - not the gap between its ends."""
    path = wall.get("path") or [wall["start"], wall["end"]]
    return sum(math.hypot(path[i + 1][0] - path[i][0], path[i + 1][1] - path[i][1])
               for i in range(len(path) - 1))
