# SPDX-License-Identifier: GPL-3.0-or-later
"""A .rvt read -> the same canonical-bim/1 model a DXF read produces.

Everything downstream - the Core page, the plan, the counts, the checks - reads this
shape and does not know which reader produced it. The typed lists (walls, openings,
columns, beams, stairs, foundations, rooms) are projections of one element list, the
same way `model.views` projects a drawing's elements, so a fact is never stored twice.

Two things this module refuses to do:

* Invent a wall, a column or a level the file does not carry. An element with no
  geometry is not dropped silently: it stays in `elements` and is counted in the
  manifest, and `assess()` decides whether the result may be drawn at all.
* Present a box as a shape. `geometry.source == "box"` is the element's bounding box,
  and the manifest counts those separately.

The coverage gate lives here, in `assess()`, because the decision "may this be drawn"
belongs beside the numbers it is made from.
"""
from __future__ import annotations

import math

SCHEMA = "canonical-bim/1"

#: Category -> the contract's discipline code (contract.DISCIPLINES).
DISCIPLINE = {
    "wall": "A", "door": "A", "window": "A", "stair": "A", "railing": "A", "space": "A",
    "column": "S", "beam": "S", "slab": "S", "foundation": "S", "rebar": "S",
    "duct": "H", "terminal": "H", "pipe": "P", "light": "E", "tray": "E",
    "furniture": "F", "site": "L", "other": "X",
}

#: Category -> the Arabic and English name the details panel shows.
NAMES = {
    "wall": ("حيطة", "Wall"), "door": ("باب", "Door"), "window": ("شباك", "Window"),
    "column": ("عمود", "Column"), "beam": ("كمرة", "Beam"), "slab": ("بلاطة", "Slab"),
    "foundation": ("أساس", "Foundation"), "stair": ("سلم", "Stair"), "railing": ("درابزين", "Railing"),
    "space": ("غرفة", "Room"), "furniture": ("فرش", "Furniture"), "rebar": ("حديد تسليح", "Rebar"),
    "pipe": ("ماسورة", "Pipe"), "duct": ("دكت", "Duct"), "tray": ("حامل كابلات", "Cable tray"),
    "light": ("وحدة إضاءة", "Light"), "terminal": ("مخرج تكييف", "Terminal"),
    "site": ("موقع", "Site"), "other": ("عنصر", "Element"),
}

#: How much of the solids must carry real geometry before the model is drawn.
#: One element in ten replaced by its bounding box still reads as the building; below
#: that the picture is a box model wearing the building's outline, which is the failure
#: this gate exists to prevent. The number is a judgement, and it is one number in one
#: place so it can be argued with.
GEOMETRY_THRESHOLD = 0.90


def _round(value, digits=1):
    return None if value is None else round(float(value), digits)


def levels_of(reading: dict, elements: list[dict]) -> list[dict]:
    """The file's levels, in millimetres, lowest first.

    A Revit file's levels arrive from the IFC storeys. A file whose storeys the export
    could not resolve still has elevations on its elements, so the second source is the
    elements' own level names and elevations; a file with neither gets one level at 0
    and the manifest says the levels were not read.
    """
    found: dict[str, float] = {}
    for level in reading.get("levels") or []:
        name = str(level.get("name") or "").strip()
        if name and level.get("elevation") is not None:
            found.setdefault(name, float(level["elevation"]))
    for element in elements:
        name = str(element.get("level") or "").strip()
        if name and name not in found and element.get("level_elevation") is not None:
            found[name] = float(element["level_elevation"])
    if not found:
        return [{"id": "L1", "name": "Level 1", "elevation": 0.0}]
    ordered = sorted(found.items(), key=lambda kv: kv[1])
    return [{"id": f"L{i + 1}", "name": name, "elevation": _round(elevation)}
            for i, (name, elevation) in enumerate(ordered)]


def _level_for(element: dict, levels: list[dict]) -> dict:
    """The level an element belongs to: its own by name, else the one under its base."""
    name = str(element.get("level") or "").strip()
    for level in levels:
        if level["name"] == name:
            return level
    z0 = (element.get("geometry") or {}).get("bbox", [None, None, None])[2]
    if z0 is not None:
        under = [level for level in levels if level["elevation"] <= z0 + 1.0]
        if under:
            return under[-1]
    return levels[0]


def _box(element: dict) -> dict:
    return (element.get("geometry") or {}).get("plan_box") or {}


def _start_end(element: dict):
    """A linear element's own axis -> (start, end) in plan millimetres."""
    box = _box(element)
    centre = box.get("center") or [0.0, 0.0]
    axis = box.get("axis") or [1.0, 0.0]
    length = float(box.get("length") or 0.0)
    half = length / 2.0
    return ([round(centre[0] - axis[0] * half, 1), round(centre[1] - axis[1] * half, 1)],
            [round(centre[0] + axis[0] * half, 1), round(centre[1] + axis[1] * half, 1)])


def _z(element: dict):
    bbox = (element.get("geometry") or {}).get("bbox")
    if not bbox:
        return None, None
    return bbox[2], bbox[5]


def model_from_reading(reading: dict) -> dict:
    """One .rvt read -> canonical-bim/1, plus the coverage manifest beside it."""
    elements = reading.get("elements") or []
    levels = levels_of(reading, elements)
    by_id = {str(e.get("id")): e for e in elements}
    model = {"schema": SCHEMA, "units": "mm", "levels": levels,
             "walls": [], "openings": [], "columns": [], "beams": [], "stairs": [],
             "foundations": [], "rooms": [], "slabs": [], "elements": []}
    unhosted = []

    for element in elements:
        level = _level_for(element, levels)
        geometry = element.get("geometry") or {}
        z0, z1 = _z(element)
        box = _box(element)
        category = str(element.get("category") or "other")
        family, type_name = element.get("family") or "", element.get("type_name") or ""
        common = {"id": str(element.get("id")), "level": level["name"],
                  "source": {"file": reading.get("file"), "element_id": str(element.get("id")),
                             "ifc_type": element.get("ifc_type"), "family": family, "type": type_name,
                             "geometry": geometry.get("source"), "method": geometry.get("method")}}
        record = {"id": common["id"], "kind_ar": NAMES.get(category, NAMES["other"])[0],
                  "kind_en": NAMES.get(category, NAMES["other"])[1], "category": category,
                  "level": level["name"], "ifc_type": element.get("ifc_type"),
                  "family": family, "type_name": type_name, "material": element.get("material"),
                  "host": element.get("host"),
                  "z0": _round(z0), "z1": _round(z1),
                  "footprint": geometry.get("footprint") or [],
                  "geometry": {"source": geometry.get("source"), "method": geometry.get("method"),
                               "triangles": geometry.get("triangles")},
                  "discipline": DISCIPLINE.get(category, "X"),
                  # Every parameter row that has a name and a value in its own unit, keyed by the
                  # name (see rvt_worker._parameters for what is left out and why). Empty is a
                  # real answer: the file carried no parameter for this element that this build
                  # could name.
                  "parameters": element.get("parameters") or {}}

        if category == "wall" and box:
            start, end = _start_end(element)
            model["walls"].append({**common, "start": start, "end": end,
                                   "thickness": _round(box.get("thickness")),
                                   "height": _round((z1 or 0) - (z0 or 0)),
                                   "category": "wall"})
        elif category == "column" and box:
            model["columns"].append({**common, "center": [round(box["center"][0], 1), round(box["center"][1], 1)],
                                     "width": _round(box.get("length")), "depth": _round(box.get("thickness")),
                                     "height": _round((z1 or 0) - (z0 or 0)), "category": "column"})
        elif category == "beam" and box:
            start, end = _start_end(element)
            model["beams"].append({**common, "start": start, "end": end,
                                   "width": _round(box.get("thickness")),
                                   "depth": _round((z1 or 0) - (z0 or 0)),
                                   "top_offset": _round((z1 or 0) - level["elevation"]), "category": "beam"})
        elif category == "foundation" and geometry.get("footprint"):
            xs = [p[0] for p in geometry["footprint"]]
            ys = [p[1] for p in geometry["footprint"]]
            model["foundations"].append({**common, "kind": type_name or "foundation",
                                         "boundary": [round(min(xs), 1), round(min(ys), 1),
                                                      round(max(xs), 1), round(max(ys), 1)],
                                         "thickness": _round((z1 or 0) - (z0 or 0)),
                                         "top_elevation": _round(z1), "category": "foundation"})
        elif category == "stair" and geometry.get("footprint"):
            xs = [p[0] for p in geometry["footprint"]]
            ys = [p[1] for p in geometry["footprint"]]
            model["stairs"].append({**common, "kind": type_name or "stair",
                                    "boundary": [round(min(xs), 1), round(min(ys), 1),
                                                 round(max(xs), 1), round(max(ys), 1)],
                                    "width": _round(box.get("thickness")), "rise": _round((z1 or 0) - (z0 or 0)),
                                    "category": "stair"})
        elif category == "space":
            model["rooms"].append({**common, "name": element.get("name") or type_name,
                                   "number": "", "boundary": geometry.get("footprint") or [],
                                   "category": "space"})
        elif category == "slab" and geometry.get("footprint"):
            model["slabs"].append({**common, "footprint": geometry["footprint"],
                                   "thickness": _round((z1 or 0) - (z0 or 0)), "category": "slab"})
        model["elements"].append(record)

        if category in ("door", "window"):
            host_id = str(element.get("host") or "")
            host = by_id.get(host_id)
            host_wall = next((w for w in model["walls"] if w["id"] == host_id), None)
            if host_wall is None or not box or not host:
                unhosted.append({"id": common["id"], "kind": category, "host": host_id or None,
                                 "why": ("the file names no host wall for it" if not host_id else
                                         "its host wall carries no plan box, so its offset cannot be measured")})
                continue
            start, end = host_wall["start"], host_wall["end"]
            length = math.dist(start, end)
            if length < 1e-6:
                unhosted.append({"id": common["id"], "kind": category, "host": host_id,
                                 "why": "its host wall has no length"})
                continue
            u = ((end[0] - start[0]) / length, (end[1] - start[1]) / length)
            centre = box.get("center") or [0.0, 0.0]
            offset = (centre[0] - start[0]) * u[0] + (centre[1] - start[1]) * u[1]
            model["openings"].append({**common, "kind": category, "host": host_id,
                                      "offset": _round(offset), "width": _round(box.get("length")),
                                      "height": _round((z1 or 0) - (z0 or 0)),
                                      "sill": _round((z0 or 0) - level["elevation"]), "category": category})

    # The remainder for "doors and windows are bound to their wall" is the model's own unhosted
    # list: the reader can say a door names no host, but only the model knows a host whose plan
    # box is missing makes the offset unmeasurable. Counting it twice by two rules gave two
    # numbers, so the number that is quoted is the one the model produced.
    manifest = reading.get("manifest") or {}
    coverage = manifest.get("coverage") or {}
    for entry in coverage.get("covered_features") or []:
        if entry.get("feature") in ("typed_door_window_discrimination_and_host_binding",
                                    "door_window_host_wall_binding"):
            entry["remainder"] = f"{len(unhosted)} doors and windows without a usable host"
            entry["remainder_source"] = "the model's own unhosted list, which is what the plan skips"
        elif entry.get("feature") == "schema_field_wall_instances":
            no_axis = [w for w in model["walls"] if not w.get("start") or not w.get("end")]
            entry["remainder"] = f"{len(no_axis)} walls without a plan axis"
            entry["remainder_source"] = "the model's own wall list"

    # The number a reader of the record sees for "doors and windows that cannot be placed" is the
    # model's own list, because the model is the only side that can see both causes: no host named,
    # and a host wall whose plan box is missing. The reader's narrower count stays next to it under
    # a name that matches what it counts, so the two are read as two numbers rather than one.
    openings = coverage.get("openings")
    if isinstance(openings, dict):
        reasons = {}
        for item in unhosted:
            reasons[item["why"]] = reasons.get(item["why"], 0) + 1
        openings["doors_and_windows_without_a_usable_host"] = len(unhosted)
        openings["doors_and_windows_without_a_usable_host_reasons"] = dict(sorted(reasons.items()))
        openings["doors_and_windows_without_a_usable_host_source"] = (
            "the model's unhosted list, which is what the plan skips: a door or window that names no "
            "host wall, or one whose host wall carries no plan box, so its offset along the wall "
            "cannot be measured. The reader's doors_and_windows_with_no_host_named is the first "
            "cause alone, and is not added to this number twice")

    model["counts"] = {key: len(model[key]) for key in
                       ("levels", "walls", "openings", "columns", "beams", "stairs", "foundations", "rooms", "slabs")}
    model["counts"]["elements"] = len(model["elements"])
    model["unhosted_openings"] = unhosted
    return model


def verify(model: dict) -> dict:
    """Checks that a *read* is sound. Not a design check, and it says so.

    Only what a reader can be wrong about: an element with no length, an opening on no
    wall, a duplicate id, a level an element names that does not exist.
    """
    issues = []

    def add(severity, code, ids, message, fix):
        issues.append({"severity": severity, "code": code, "elements": ids, "message": message, "fix": fix})

    names = {level["name"] for level in model["levels"]}
    seen = set()
    for key in ("walls", "openings", "columns", "beams", "stairs", "foundations", "rooms", "slabs"):
        for element in model[key]:
            if element["id"] in seen:
                add("error", "DUP_ID", [element["id"]], "the same element id appears twice", "renumber")
            seen.add(element["id"])
            if element.get("level") not in names:
                add("warning", "LEVEL", [element["id"]], f"level {element.get('level')!r} is not in levels",
                    "add the level or assign the element")
    for wall in model["walls"]:
        if math.dist(wall["start"], wall["end"]) < 1.0:
            add("warning", "WALL_SHORT", [wall["id"]], "a wall with no length", "check the element's geometry")
        if not (wall.get("thickness") or 0) > 0:
            add("warning", "WALL_THICKNESS", [wall["id"]], "a wall with no thickness", "check its body")
    for opening in model["openings"]:
        if not any(wall["id"] == opening["host"] for wall in model["walls"]):
            add("error", "OPENING_NO_HOST", [opening["id"]], "opening not on a wall", "check its host")
    errors = sum(1 for i in issues if i["severity"] == "error")
    return {"ok": errors == 0, "errors": errors,
            "warnings": sum(1 for i in issues if i["severity"] == "warning"),
            "issues": issues,
            "disclaimer": ("a reading check, not a structural design check: it says whether the file "
                           "was read coherently, not whether the building is right")}


def assess(manifest: dict) -> dict:
    """May this read be drawn? The gate, and the sentence the panel shows.

    `state` is "drawn" or "element-data-only". The threshold is
    GEOMETRY_THRESHOLD; the message names the counts it was decided from, so a person
    can see why, and what would change it.
    """
    coverage = (manifest or {}).get("coverage") or {}
    name = (manifest or {}).get("file") or "the file"
    version = (manifest or {}).get("version")
    label = f"{name} (Revit {version})" if version else name
    bound = ((manifest or {}).get("memory") or {}).get("bound") or {}
    if bound.get("name") == "memory_bound_reached":
        # The read stopped at its own memory bound: part of the file was parsed and part was
        # not. A share of the part that fit is a number about this machine, not about the
        # file, so there is no share - there is a state and the counts it stopped at.
        return {"state": "memory_bound_reached", "threshold": GEOMETRY_THRESHOLD,
                "elements": None, "with_geometry": None, "boxes": None, "without_geometry": None,
                "cap_mb": bound.get("cap_mb"),
                "elements_parsed": bound.get("elements_parsed"),
                "elements_in_index": bound.get("elements_in_index"),
                "headline": (f"{label}: the geometry parse reached its {bound.get('cap_mb')} MB memory "
                             f"bound after {bound.get('elements_parsed')} of "
                             f"{bound.get('elements_in_index')} IFC product entities of the types this build "
                             f"maps, so nothing is drawn. The part that fit is not the building, and a plan "
                             f"drawn from it would look right and be wrong.")}
    solid = coverage.get("elements_solid") or 0
    real = coverage.get("elements_with_real_geometry") or 0
    boxes = coverage.get("elements_with_bounding_box_only") or 0
    without = coverage.get("elements_without_geometry") or 0
    in_parts = coverage.get("elements_with_geometry_in_their_parts") or 0
    fraction = (real / solid) if solid else 0.0
    if not solid:
        return {"state": "element-data-only", "geometry_fraction": 0.0, "threshold": GEOMETRY_THRESHOLD,
                "elements": 0, "with_geometry": 0, "boxes": boxes, "without_geometry": without,
                "headline": (f"{label}: no building element could be read, so there is nothing to draw.")}
    counted = (manifest or {}).get("counted") or {}
    suffix = (" Counted: building elements only - element types, views, sheets, levels, grids, "
              "dimensions, annotations, tags and materials are not in this number."
              if counted.get("what") else "")
    if fraction < GEOMETRY_THRESHOLD:
        return {"state": "element-data-only", "geometry_fraction": round(fraction, 4),
                "threshold": GEOMETRY_THRESHOLD, "elements": solid, "with_geometry": real,
                "boxes": boxes, "without_geometry": without, "in_their_parts": in_parts,
                "headline": (f"{label}: {solid} elements read, but only {real} of them carry geometry "
                             f"that can be drawn ({fraction:.0%}, below the {GEOMETRY_THRESHOLD:.0%} this "
                             f"build draws at); {boxes} are bounding boxes and {without} have no shape at "
                             f"all."
                             + (f" {in_parts} more are hosts whose geometry is in the parts they aggregate."
                                if in_parts else "")
                             + " The elements are here; the drawing is not, because a building drawn "
                               "from boxes looks right and is not.") + suffix}
    parts_note = (f" {in_parts} more are hosts whose geometry is in the parts they aggregate."
                  if in_parts else "")
    return {"state": "drawn", "geometry_fraction": round(fraction, 4), "threshold": GEOMETRY_THRESHOLD,
            "elements": solid, "with_geometry": real, "boxes": boxes, "without_geometry": without,
            "in_their_parts": in_parts,
            "headline": (f"{label}: {solid} elements, {real} with their own geometry ({fraction:.0%}); "
                         f"{boxes} drawn from their bounding box"
                         + (f", {without} with no shape" if without else "") + "." + parts_note + suffix)}
