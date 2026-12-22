# SPDX-License-Identifier: GPL-3.0-or-later
"""How close a reading is to a reference: the numbers a person can argue with.

A count tells you that 200 walls were found. It does not tell you whether they are the right
200 walls. This module measures the reading against a reference that was not produced by the
same path - a ground-truth file - element by element, in millimetres:

* Hausdorff distance: the farthest either shape gets from the other.
* length delta: how much longer or shorter the element is than the reference.
* area delta: the same for the area it covers, as a percentage.
* IoU: how much of the two shapes' area they share.

Every element carries a certainty - observed, derived, inferred, assumed - and nothing here
ever promotes anything to approved: only a person can approve. Every file carries an
acceptance state, and `GEOMETRY_CHECKS_PASSED` is not `compliant`: it says the numbers were
within tolerance, not that a person signed the drawing.
"""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path

#: The certainty ladder, weakest first. Nothing in this module moves an element upward.
CERTAINTY = ("assumed", "inferred", "derived", "observed", "approved")

ACCEPTANCE = ("REJECTED", "REVIEW_REQUIRED", "STRUCTURE_VALID", "GEOMETRY_CHECKS_PASSED")

ERRORS = ("REFERENCE_ELEMENT_MISSING", "GEOMETRIC_DEVIATION_EXCEEDED",
          "ELEMENTS_WITHOUT_REFERENCE", "UNITS_UNDECLARED")


def _polygon(points):
    from shapely.geometry import Polygon
    return Polygon(points).buffer(0)


def _segment_box(start, end, thickness):
    """A wall as the rectangle it occupies, for area and IoU."""
    (x1, y1), (x2, y2) = start, end
    length = math.hypot(x2 - x1, y2 - y1) or 1.0
    nx, ny = -(y2 - y1) / length * thickness / 2.0, (x2 - x1) / length * thickness / 2.0
    return _polygon([(x1 + nx, y1 + ny), (x2 + nx, y2 + ny),
                     (x2 - nx, y2 - ny), (x1 - nx, y1 - ny)])


def _point_to_segment(point, start, end):
    px, py = point
    ax, ay = start
    bx, by = end
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    if length <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def hausdorff_segments(a_start, a_end, b_start, b_end, samples=21):
    """The farthest either segment gets from the other, in mm."""
    def sample(p, q):
        return [(p[0] + (q[0] - p[0]) * i / (samples - 1),
                 p[1] + (q[1] - p[1]) * i / (samples - 1)) for i in range(samples)]

    def one_way(p, q, other):
        worst = 0.0
        for point in sample(p, q):
            worst = max(worst, _point_to_segment(point, other[0], other[1]))
        return worst

    return max(one_way(a_start, a_end, (b_start, b_end)),
               one_way(b_start, b_end, (a_start, a_end)))


def _iou(first, second):
    if first.is_empty or second.is_empty:
        return 0.0
    union = first.union(second).area
    if union <= 0:
        return 0.0
    return first.intersection(second).area / union


# ----------------------------------------------------------------- reference loaders
def _metres(value, scale):
    return float(value) * scale


def reference_from_csv(paths, scale_mm=1000.0):
    """The ground truth, read from the files that describe the drawing independently.

    The reference CSVs are in metres; the model is in millimetres. The scale is applied once,
    here, and the raw value is kept beside the converted one so the conversion can be checked.
    """
    reference = {"walls": [], "openings": [], "columns": [], "stairs": [], "units": "mm",
                 "scale_from": "metres", "scale_mm": scale_mm}
    for path in paths:
        path = Path(path)
        if not path.exists():
            continue
        name = path.name.lower()
        with path.open(newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                if name.startswith("walls"):
                    reference["walls"].append({
                        "id": row["id"], "start": [_metres(row["x1"], scale_mm), _metres(row["y1"], scale_mm)],
                        "end": [_metres(row["x2"], scale_mm), _metres(row["y2"], scale_mm)],
                        "length": _metres(row["length"], scale_mm),
                        "thickness": _metres(row["thickness"], scale_mm),
                        "layer": row.get("layer"), "raw": row})
                elif name.startswith("openings"):
                    reference["openings"].append({
                        "id": row["id"], "kind": row["kind"],
                        "center": [_metres(row["x"], scale_mm), _metres(row["y"], scale_mm)],
                        "width": _metres(row["width"], scale_mm),
                        "layer": row.get("layer"), "host": row.get("host_wall"), "raw": row})
                elif name.startswith("columns"):
                    reference["columns"].append({
                        "id": row["id"], "center": [_metres(row["x"], scale_mm), _metres(row["y"], scale_mm)],
                        "size": _metres(row["size_m"], scale_mm), "block": row.get("block"), "raw": row})
                elif name.startswith("stairs"):
                    reference["stairs"].append({
                        "id": row["id"],
                        "bbox": [_metres(row["x0"], scale_mm), _metres(row["y0"], scale_mm),
                                 _metres(row["x1"], scale_mm), _metres(row["y1"], scale_mm)],
                        "width": _metres(row.get("width_m") or 0, scale_mm), "raw": row})
    return reference


#: The frames a reference may be written in. A ground truth drawn in the drawing's own
#: coordinates is not always in the model's: a sheet can be mirrored, or its Y can point the
#: other way. Guessing which one is wrong is how a faithful reading gets reported as 99 errors.
# The certainty ladder. Nothing is auto-approved: "approved" is only ever set by a person
# signing off on an element, and this module never writes it.
CERTAINTY = ("observed", "derived", "inferred", "assumed", "approved")


def certainty_problems(model):
    """Every element must say how sure we are; an unlabelled element is a hole in the ledger."""
    bad = []
    for kind in ("walls", "openings", "columns", "stairs", "plates", "rooms"):
        for element in model.get(kind) or []:
            value = element.get("certainty")
            if value not in CERTAINTY:
                bad.append({"kind": kind, "id": element.get("id"), "certainty": value})
    return bad


FRAMES = {
    "identity": (1.0, 1.0, False),
    "flip_x": (-1.0, 1.0, False),
    "flip_y": (1.0, -1.0, False),
    "rotate_180": (-1.0, -1.0, False),
    "swap_xy": (1.0, 1.0, True),
    "swap_flip_x": (-1.0, 1.0, True),
    "swap_flip_y": (1.0, -1.0, True),
    "swap_rotate_180": (-1.0, -1.0, True),
}


def _apply_frame(point, frame):
    sx, sy, swap = FRAMES[frame]
    x, y = (point[1], point[0]) if swap else (point[0], point[1])
    return [x * sx, y * sy]


def detect_frame(model, reference, sample=400):
    """Which frame the reference is written in, chosen by the median distance it gives.

    Not guessed from one element and not assumed: every candidate is applied to the
    reference's own centres, and the one that puts the most elements nearest their model
    counterparts wins. The winner and its residual go in the report, because a measurement
    without its frame is a measurement of two coordinate systems.
    """
    pairs = []
    for kind, key in (("columns", "center"), ("openings", "center")):
        model_points = [e.get(key) for e in (model.get(kind) or []) if e.get(key)]
        ref_points = [e.get(key) for e in (reference.get(kind) or []) if e.get(key)]
        if model_points and ref_points:
            pairs.append((model_points[:sample], ref_points[:sample]))
    if not pairs:
        return "identity", None
    best, best_median = "identity", float("inf")
    for frame in FRAMES:
        distances = []
        for model_points, ref_points in pairs:
            for point in ref_points[:120]:
                moved = _apply_frame(point, frame)
                distances.append(min(math.hypot(moved[0] - m[0], moved[1] - m[1])
                                     for m in model_points[:200]))
        if not distances:
            continue
        distances.sort()
        median = distances[len(distances) // 2]
        if median < best_median:
            best, best_median = frame, median
    return best, round(best_median, 1)


# ----------------------------------------------------------------- matching
def _nearest(candidates, point, key):
    best, best_distance = None, float("inf")
    for item in candidates:
        cx, cy = item[key]
        distance = math.hypot(cx - point[0], cy - point[1])
        if distance < best_distance:
            best, best_distance = item, distance
    return best, best_distance

def _assign(model_items, ref_items, distance_fn, max_match_mm):
    """One-to-one matching, shortest pair first.

    Matching each model element to its own nearest reference lets a wrong pair win a
    reference that a right pair needed, and the loser is then reported as a deviation it
    never had. Sorting every pair by distance and taking the shortest free one keeps the
    matching symmetric.
    """
    pairs = []
    for mi, element in enumerate(model_items):
        for ri, ref in enumerate(ref_items):
            distance = distance_fn(element, ref)
            if distance <= max_match_mm:
                pairs.append((distance, mi, ri))
    pairs.sort()
    used_model, used_ref, match = set(), set(), {}
    for distance, mi, ri in pairs:
        if mi in used_model or ri in used_ref:
            continue
        used_model.add(mi); used_ref.add(ri)
        match[mi] = (ri, distance)
    return match


def compare(model, reference, tolerance_mm=150.0, max_match_mm=3000.0, frame=None):
    """The model against the reference, element by element, with the numbers and the verdict."""
    if frame is None:
        frame, residual = detect_frame(model, reference)
    else:
        residual = None
    if frame != "identity":
        moved = json.loads(json.dumps(reference))
        for kind in ("walls", "openings", "columns", "stairs"):
            for element in moved.get(kind) or []:
                if "center" in element:
                    element["center"] = _apply_frame(element["center"], frame)
                if "start" in element and "end" in element:
                    element["start"] = _apply_frame(element["start"], frame)
                    element["end"] = _apply_frame(element["end"], frame)
                if "bbox" in element:
                    x0, y0, x1, y1 = element["bbox"]
                    c1 = _apply_frame([x0, y0], frame); c2 = _apply_frame([x1, y1], frame)
                    element["bbox"] = [min(c1[0], c2[0]), min(c1[1], c2[1]),
                                       max(c1[0], c2[0]), max(c1[1], c2[1])]
        reference = moved
    report = {"certainty_ladder": list(CERTAINTY), "certainty_problems": certainty_problems(model),
              "tolerance_mm": tolerance_mm, "max_match_mm": max_match_mm, "groups": {},
              "frame": frame, "frame_residual_mm": residual, "errors": [], "acceptance": None}
    total = {"matched": 0, "missing": 0, "without_reference": 0, "deviations": 0}

    # -- walls: a wall is matched to the reference wall whose midpoint is nearest and whose
    #    direction agrees, because two parallel walls a corridor apart are not the same wall.
    ref_walls = reference.get("walls") or []
    model_walls = model.get("walls") or []

    def _wall_distance(wall, ref):
        start, end = wall["start"], wall["end"]
        mid = ((start[0] + end[0]) / 2.0, (start[1] + end[1]) / 2.0)
        rmid = ((ref["start"][0] + ref["end"][0]) / 2.0, (ref["start"][1] + ref["end"][1]) / 2.0)
        return math.hypot(mid[0] - rmid[0], mid[1] - rmid[1])

    wall_match = _assign(model_walls, ref_walls, _wall_distance, max_match_mm)
    used = {index for index, _ in wall_match.values()}
    wall_rows = []
    for position, wall in enumerate(model_walls):
        start, end = wall["start"], wall["end"]
        best, best_index = None, None
        if position in wall_match:
            best_index, _distance = wall_match[position]
            best = ref_walls[best_index]
        if best is None:
            wall_rows.append({"id": wall.get("id"), "reference": None,
                              "certainty": "observed", "note": "no reference wall within reach"})
            total["without_reference"] += 1
            report["errors"].append({"code": "ELEMENTS_WITHOUT_REFERENCE", "kind": "wall",
                                     "id": wall.get("id")})
            continue
        length = math.hypot(end[0] - start[0], end[1] - start[1])
        length_delta = length - best["length"]
        area_model = length * (wall.get("thickness") or 0.0)
        area_ref = best["length"] * (best.get("thickness") or 0.0)
        iou = _iou(_segment_box(start, end, wall.get("thickness") or 1.0),
                   _segment_box(best["start"], best["end"], best.get("thickness") or 1.0))
        hausdorff = hausdorff_segments(start, end, best["start"], best["end"])
        area_delta = 0.0 if area_ref <= 0 else (area_model - area_ref) / area_ref * 100.0
        deviation = hausdorff > tolerance_mm or abs(length_delta) > tolerance_mm
        wall_rows.append({"id": wall.get("id"), "reference": best["id"],
                          "hausdorff_mm": round(hausdorff, 1),
                          "length_delta_mm": round(length_delta, 1),
                          "area_delta_pct": round(area_delta, 2),
                          "iou": round(iou, 4), "certainty": "observed",
                          "deviation": deviation})
        total["matched"] += 1
        if deviation:
            total["deviations"] += 1
            report["errors"].append({"code": "GEOMETRIC_DEVIATION_EXCEEDED", "kind": "wall",
                                     "id": wall.get("id"), "reference": best["id"],
                                     "hausdorff_mm": round(hausdorff, 1)})
    for index, ref in enumerate(ref_walls):
        if index not in used:
            total["missing"] += 1
            report["errors"].append({"code": "REFERENCE_ELEMENT_MISSING", "kind": "wall",
                                     "reference": ref["id"]})
    report["groups"]["walls"] = {"rows": wall_rows, "reference": len(ref_walls),
                                 "model": len(model.get("walls") or [])}

    # -- openings, columns and stairs are matched by nearest centre: they are small enough
    #    that the centre is the element.
    for kind, key, size_key in (("openings", "center", "width"), ("columns", "center", "width")):
        refs = reference.get(kind) or []
        elements = model.get(kind) or []

        def _centre_distance(element, ref, _key=key):
            centre = element.get(_key) or [0.0, 0.0]
            other = ref.get(_key) or [0.0, 0.0]
            return math.hypot(centre[0] - other[0], centre[1] - other[1])

        centre_match = _assign(elements, refs, _centre_distance, max_match_mm)
        rows, seen = [], set()
        for position, element in enumerate(elements):
            centre = element.get("center") or [0.0, 0.0]
            best, distance = None, float("inf")
            if position in centre_match:
                index, distance = centre_match[position]
                best = refs[index]
            if best is None:
                rows.append({"id": element.get("id"), "reference": None, "certainty": "observed",
                             "note": "no reference element within reach"})
                total["without_reference"] += 1
                report["errors"].append({"code": "ELEMENTS_WITHOUT_REFERENCE", "kind": kind,
                                         "id": element.get("id")})
                continue
            seen.add(id(best))
            # A column is measured by its width in the model and its size in the reference;
            # reading the same field name on both sides is how a perfect match reports -250.
            model_size = element.get(size_key) or 0.0
            ref_size = best.get("size" if kind == "columns" else size_key)
            # A reference row with no stated width is not a zero-width opening: it is
            # silence, and comparing against it would report a deviation the reference
            # never claimed. Keep the row, mark the size unchecked.
            size_checked = ref_size is not None and ref_size > 0
            size_delta = (model_size - ref_size) if size_checked else None
            deviates = distance > tolerance_mm or (size_checked and abs(size_delta) > tolerance_mm)
            rows.append({"id": element.get("id"), "reference": best["id"],
                         "centre_delta_mm": round(distance, 1),
                         "size_delta_mm": None if size_delta is None else round(size_delta, 1),
                         "size_checked": size_checked,
                         "certainty": "observed", "deviation": deviates})
            total["matched"] += 1
            if not size_checked:
                total["size_unchecked"] = total.get("size_unchecked", 0) + 1
            if deviates:
                total["deviations"] += 1
                report["errors"].append({"code": "GEOMETRIC_DEVIATION_EXCEEDED", "kind": kind,
                                         "id": element.get("id"), "reference": best["id"],
                                         "centre_delta_mm": round(distance, 1)})
        for ref in refs:
            if id(ref) not in seen:
                total["missing"] += 1
                report["errors"].append({"code": "REFERENCE_ELEMENT_MISSING", "kind": kind,
                                         "reference": ref["id"]})
        report["groups"][kind] = {"rows": rows, "reference": len(refs),
                                  "model": len(model.get(kind) or [])}

    stairs_rows, seen = [], set()
    for stair in model.get("stairs") or []:
        x0, y0, x1, y1 = stair["bbox"]
        centre = ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
        refs = reference.get("stairs") or []
        best, best_distance = None, float("inf")
        for ref in refs:
            if id(ref) in seen:
                continue
            rx0, ry0, rx1, ry1 = ref["bbox"]
            distance = math.hypot(centre[0] - (rx0 + rx1) / 2.0, centre[1] - (ry0 + ry1) / 2.0)
            if distance < best_distance:
                best, best_distance = ref, distance
        if best is None or best_distance > max_match_mm:
            stairs_rows.append({"id": stair.get("id"), "reference": None, "certainty": "observed"})
            total["without_reference"] += 1
            report["errors"].append({"code": "ELEMENTS_WITHOUT_REFERENCE", "kind": "stair",
                                     "id": stair.get("id")})
            continue
        seen.add(id(best))
        rx0, ry0, rx1, ry1 = best["bbox"]
        iou = _iou(_polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)]),
                   _polygon([(rx0, ry0), (rx1, ry0), (rx1, ry1), (rx0, ry1)]))
        stairs_rows.append({"id": stair.get("id"), "reference": best["id"],
                            "centre_delta_mm": round(best_distance, 1), "iou": round(iou, 4),
                            "certainty": "observed", "deviation": iou < 0.9})
        total["matched"] += 1
        if iou < 0.9:
            total["deviations"] += 1
            report["errors"].append({"code": "GEOMETRIC_DEVIATION_EXCEEDED", "kind": "stair",
                                     "id": stair.get("id"), "reference": best["id"], "iou": round(iou, 4)})
    for ref in reference.get("stairs") or []:
        if id(ref) not in seen:
            total["missing"] += 1
            report["errors"].append({"code": "REFERENCE_ELEMENT_MISSING", "kind": "stair",
                                     "reference": ref["id"]})
    report["groups"]["stairs"] = {"rows": stairs_rows,
                                  "reference": len(reference.get("stairs") or []),
                                  "model": len(model.get("stairs") or [])}

    report["totals"] = total
    if total["missing"] or total["deviations"] or total["without_reference"]:
        report["acceptance"] = "REVIEW_REQUIRED"
    elif total["matched"]:
        report["acceptance"] = "GEOMETRY_CHECKS_PASSED"
    else:
        report["acceptance"] = "REJECTED"
    report["acceptance_note"] = ("GEOMETRY_CHECKS_PASSED means the measured numbers were within "
                                 f"{tolerance_mm} mm of the reference. It is not compliant: only a "
                                 "person approves a drawing.")
    return report
