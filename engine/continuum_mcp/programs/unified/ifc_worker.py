# SPDX-License-Identifier: GPL-3.0-or-later
"""IfcOpenShell in its own process: the LGPL reader is called, never linked.

    python -m unified_bim.ifc_worker --file model.ifc --out record.json

One JSON record and one exit code, the contract's six: 0 read, 2 refused or unreadable,
3 read but partial, 4 the reader is not installed, 5 the reader failed, 6 it timed out.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

MAPPING = {  # IFC entity -> the package's category
    "IFCWALL": "wall", "IFCWALLSTANDARDCASE": "wall", "IFCCOLUMN": "column", "IFCBEAM": "beam",
    "IFCDOOR": "door", "IFCWINDOW": "window", "IFCSLAB": "slab", "IFCSPACE": "space",
    "IFCDUCTSEGMENT": "duct", "IFCPIPESEGMENT": "pipe", "IFCCABLECARRIERSEGMENT": "tray",
    "IFCFOOTING": "foundation", "IFCSTAIR": "stair", "IFCMEMBER": "beam", "IFCPLATE": "slab",
}


def _points_of(curve):
    kind = curve.is_a().upper()
    if kind == "IFCPOLYLINE":
        return [tuple(float(c) for c in p.Coordinates) for p in curve.Points]
    if kind == "IFCINDEXEDPOLYCURVE":
        return [tuple(float(c) for c in p) for p in curve.Points.CoordList]
    return []


# -- coordinate systems: every solid is taken to 3D before it is flattened to a plan ----------
def _vector(value, default):
    ratios = getattr(value, "DirectionRatios", None) if value is not None else None
    if ratios is None:
        return default
    v = [float(c) for c in ratios] + [0.0, 0.0, 0.0]
    return (v[0], v[1], v[2])


def _unit3(v, default=(1.0, 0.0, 0.0)):
    n = math.sqrt(sum(c * c for c in v))
    return tuple(c / n for c in v) if n > 1e-12 else default


def _cross3(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _frame(position):
    """(origin, x, y, z) of an IfcAxis2Placement2D/3D in its parent's coordinates."""
    if position is None:
        return (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)
    location = [float(c) for c in position.Location.Coordinates] + [0.0, 0.0, 0.0]
    z = _unit3(_vector(getattr(position, "Axis", None), (0.0, 0.0, 1.0)), (0.0, 0.0, 1.0))
    ref = _vector(getattr(position, "RefDirection", None), (1.0, 0.0, 0.0))
    along = sum(a * b for a, b in zip(ref, z))
    x = _unit3(tuple(a - along * b for a, b in zip(ref, z)), (0.0, 1.0, 0.0))
    return (location[0], location[1], location[2]), x, _cross3(z, x), z


def _apply(frame, point):
    origin, x, y, z = frame
    px, py, pz = (list(point) + [0.0, 0.0, 0.0])[:3]
    return tuple(origin[i] + x[i] * px + y[i] * py + z[i] * pz for i in range(3))


def _hull(points):
    """Convex hull (monotone chain) of 2D points, closed."""
    pts = sorted(set((round(x, 6), round(y, 6)) for x, y in points))
    if len(pts) < 3:
        return [list(q) for q in pts]

    def half(seq):
        out = []
        for q in seq:
            while len(out) >= 2 and ((out[-1][0] - out[-2][0]) * (q[1] - out[-2][1])
                                     - (out[-1][1] - out[-2][1]) * (q[0] - out[-2][0])) <= 1e-9:
                out.pop()
            out.append(q)
        return out[:-1]
    ring = half(pts) + half(reversed(pts))
    return [list(q) for q in ring + ring[:1]]


def _flatten(points3d, profile_count):
    """3D corners -> plan outline and elevations. A vertical extrusion keeps its own (possibly
    concave) profile; anything lying on its side is outlined by the hull of all its corners."""
    zs = [q[2] for q in points3d]
    base = points3d[:profile_count]
    top = points3d[profile_count:2 * profile_count]
    vertical = bool(profile_count) and len(top) == len(base) and all(
        abs(a[0] - b[0]) < 1e-6 and abs(a[1] - b[1]) < 1e-6 for a, b in zip(base, top))
    if vertical:
        outline = [[q[0], q[1]] for q in base]
        if outline[0] != outline[-1]:
            outline.append(list(outline[0]))
    else:
        outline = _hull([(q[0], q[1]) for q in points3d])
    return {"footprint": outline, "z0": round(min(zs), 6), "z1": round(max(zs), 6)}


def _solid(points3d, method, profile_count=0):
    return {**_flatten(points3d, profile_count), "points3d": points3d,
            "profile_count": profile_count, "method": method}


def _circle(radius, steps=16):
    return [(radius * math.cos(2 * math.pi * i / steps), radius * math.sin(2 * math.pi * i / steps))
            for i in range(steps)]


def _item_geometry(item, depth=0):
    """One representation item -> a plan footprint, or (None, the kind that defeated us)."""
    if depth > 4:
        return None, "nested deeper than 4 levels"
    kind = item.is_a().upper()
    if kind in ("IFCBOOLEANRESULT", "IFCBOOLEANCLIPPINGRESULT"):
        return _item_geometry(item.FirstOperand, depth + 1)  # the void only subtracts
    if kind == "IFCMAPPEDITEM":
        source, target = item.MappingSource, item.MappingTarget
        inner, why = _item_geometry(source.MappedRepresentation.Items[0], depth + 1)
        if not inner:
            return None, why
        origin = _frame(getattr(source, "MappingOrigin", None))
        shift = getattr(getattr(target, "LocalOrigin", None), "Coordinates", None) or (0.0, 0.0, 0.0)
        shift = (list(float(c) for c in shift) + [0.0, 0.0, 0.0])[:3]
        scale = float(getattr(target, "Scale", None) or 1.0)
        ax = _unit3(_vector(getattr(target, "Axis1", None), (1.0, 0.0, 0.0)))
        ay = _unit3(_vector(getattr(target, "Axis2", None), (0.0, 1.0, 0.0)), (0.0, 1.0, 0.0))
        az = _unit3(_vector(getattr(target, "Axis3", None), _cross3(ax, ay)), (0.0, 0.0, 1.0))
        frame = (tuple(shift), tuple(c * scale for c in ax), tuple(c * scale for c in ay),
                 tuple(c * scale for c in az))
        moved = [_apply(frame, _apply(origin, q)) for q in inner["points3d"]]
        return _solid(moved, "mapped item: " + inner["method"], inner["profile_count"]), None
    if kind == "IFCEXTRUDEDAREASOLID":
        profile = item.SweptArea
        profile_kind = profile.is_a().upper()
        if profile_kind in ("IFCARBITRARYCLOSEDPROFILEDEF", "IFCARBITRARYPROFILEDEFWITHVOIDS"):
            points = [q[:2] for q in _points_of(profile.OuterCurve)]
        elif profile_kind == "IFCRECTANGLEPROFILEDEF":
            x, y = profile.XDim / 2.0, profile.YDim / 2.0
            points = [(-x, -y), (x, -y), (x, y), (-x, y)]
        elif profile_kind == "IFCCIRCLEPROFILEDEF":
            points = _circle(float(profile.Radius))
        elif getattr(profile, "OverallWidth", None) and getattr(profile, "OverallDepth", None):
            # Every I, L, T, U, C and Z profile carries its overall size. The plan wants the
            # column's footprint, and the bounding rectangle of the section is that footprint.
            x, y = float(profile.OverallWidth) / 2.0, float(profile.OverallDepth) / 2.0
            points = [(-x, -y), (x, -y), (x, y), (-x, y)]
        else:
            return None, f"profile {profile.is_a()}"
        if len(points) > 1 and points[0] == points[-1]:
            points = points[:-1]
        if len(points) < 3:
            return None, f"profile {profile.is_a()} with {len(points)} points"
        # profile placement (where the section sits), then the solid's own placement, then the
        # extrusion along ITS direction: a beam is extruded sideways, not upwards.
        section = _frame(getattr(profile, "Position", None))
        placed = _frame(getattr(item, "Position", None))
        base = [_apply(placed, _apply(section, q)) for q in points]
        d = _unit3(_vector(getattr(item, "ExtrudedDirection", None), (0.0, 0.0, 1.0)), (0.0, 0.0, 1.0))
        _o, x_, y_, z_ = placed
        step = tuple((x_[i] * d[0] + y_[i] * d[1] + z_[i] * d[2]) * float(item.Depth) for i in range(3))
        top = [tuple(q[i] + step[i] for i in range(3)) for q in base]
        return _solid(base + top, "extruded profile", len(base)), None
    if kind in ("IFCTRIANGULATEDFACESET", "IFCTRIANGULATEDFACESETWITHNORMALS", "IFCPOLYGONALFACESET"):
        # A mesh: the vertices are the geometry, and their hull is the plan outline.
        coordinates = getattr(item, "Coordinates", None)
        rows = getattr(coordinates, "CoordList", None) or []
        points = [(float(r[0]), float(r[1]), float(r[2]) if len(r) > 2 else 0.0) for r in rows]
        if not points:
            return None, f"{item.is_a()} with no coordinates"
        return _solid(points, "bounding box of the solid (convex outline)"), None
    if kind in ("IFCFACETEDBREP", "IFCADVANCEDBREP", "IFCMANIFOLDSOLIDBREP",
                "IFCSHELLBASEDSURFACEMODEL", "IFCFACETEDBREPWITHVOIDS"):
        points = []
        shell = getattr(item, "Outer", None)
        for face in getattr(shell, "CfsFaces", None) or []:
            for bound in getattr(face, "Bounds", None) or []:
                for vertex in getattr(getattr(bound, "Bound", None), "Polygon", None) or []:
                    points.append(tuple(float(c) for c in vertex.Coordinates))
        for face in getattr(item, "Faces", None) or []:
            for loop in getattr(face, "Bounds", None) or []:
                for vertex in getattr(loop, "Bound", None).Polygon if getattr(loop, "Bound", None) else []:
                    points.append(tuple(float(c) for c in vertex.Coordinates))
        if not points:
            return None, f"{item.is_a()} with no readable vertices"
        return _solid(points, "bounding box of the solid (convex outline)"), None
    if kind == "IFCSWEPTDISKSOLID":
        line = [(list(q) + [0.0, 0.0, 0.0])[:3] for q in _points_of(item.Directrix)]
        if not line:
            return None, f"{item.is_a()} with no readable centreline"
        radius = float(getattr(item, "Radius", 0) or 0)
        points = [(x + dx, y + dy, z + dz) for x, y, z in line for dx, dy in _circle(radius, 8)
                  for dz in (-radius, radius)]
        return _solid(points, "swept disk"), None
    return None, item.is_a()


def _placement_matrix(product):
    """Where the product stands in the building: its own placement, and every one above it.

    A solid's profile is written in its own coordinates. Reading those as the drawing's
    coordinates put every wall of a school on top of the origin: 146 walls, and the plan showed
    a small dense knot. The placement chain is what puts them where they belong.
    """
    placement = getattr(product, "ObjectPlacement", None)
    if placement is None:
        return None
    try:
        import ifcopenshell.util.placement as placement_util

        return placement_util.get_local_placement(placement)
    except Exception:
        return None


def _place(built, matrix):
    """The solid's 3D corners moved by the product's placement, then flattened to plan."""
    if matrix is None:
        return built
    try:
        m = matrix
        moved = [tuple(float(m[i][0] * x + m[i][1] * y + m[i][2] * z + m[i][3]) for i in range(3))
                 for x, y, z in built["points3d"]]
        built.update(_flatten(moved, built.get("profile_count", 0)))
        built["points3d"] = moved
        built["placed"] = True
    except Exception as exc:  # noqa: BLE001 - say so rather than leave it at the origin silently
        built["placement_failed"] = f"{type(exc).__name__}: {exc}"
    return built


def _footprint(product):
    """The product's plan outline and its two elevations, wherever it stands in the building."""
    representation = getattr(product, "Representation", None)
    if not representation:
        return None
    defeated = []
    reps = sorted(representation.Representations,
                  key=lambda rep: getattr(rep, "RepresentationIdentifier", "") != "Body")
    for rep in reps:
        for item in rep.Items:
            built, why = _item_geometry(item)
            if built:
                built["representation"] = item.is_a()
                built = _place(built, _placement_matrix(product))
                built.pop("points3d", None)
                built.pop("profile_count", None)
                return built
            defeated.append(why)
    if defeated:
        return {"defeated": sorted(set(defeated))}
    return None


def _host_of(product):
    """The element a door or window sits in: it fills an opening that voids that element."""
    for filling in getattr(product, "FillsVoids", None) or []:
        opening = getattr(filling, "RelatingOpeningElement", None)
        for void in getattr(opening, "VoidsElements", None) or []:
            return getattr(void.RelatingBuildingElement, "GlobalId", "") or ""
    return ""


#: What one of the file's own length units is worth in millimetres, by SI prefix.
_PREFIX_MM = {"EXA": 1e21, "PETA": 1e18, "TERA": 1e15, "GIGA": 1e12, "MEGA": 1e9,
              "KILO": 1e6, "HECTO": 1e5, "DECA": 1e4, None: 1e3, "DECI": 1e2,
              "CENTI": 1e1, "MILLI": 1.0, "MICRO": 1e-3, "NANO": 1e-6, "PICO": 1e-9}


def _length_unit(model):
    """The length unit the file declares, in millimetres, and the line it was read from.

    This is the whole difference between a 20 m bridge segment and a 20 km one. The reader used
    to multiply every footprint by 1000 on the assumption that a model is in metres;
    ifc43-infra-bridge declares `IFCSIUNIT(*,.LENGTHUNIT.,.MILLI.,.METRE.)`, so every length in
    it came out 1000 times too big. The unit is in the file, so it is read rather than assumed.

    A unit this build cannot convert - feet, inches, or a conversion-based unit - comes back
    with `mm_per_unit: None` and the reason named, never as a guess: the counts survive an
    unknown unit, the measurements do not.
    """
    for project in model.by_type("IfcProject"):
        units = getattr(project, "UnitsInContext", None)
        for unit in getattr(units, "Units", []) or []:
            if not (getattr(unit, "UnitType", "") or "").endswith("LENGTHUNIT"):
                continue
            if unit.is_a("IfcConversionBasedUnit"):
                # A foot or an inch is not an SI unit: IFC writes it as a conversion-based unit
                # whose factor is a value in an SI unit, so the value times that unit's own
                # millimetres is what one of them is worth. 0.0254 m is 25.4 mm and 0.3048 m is
                # 304.8 mm, and neither is a number this build should be guessing at.
                factor = getattr(unit, "ConversionFactor", None)
                value = getattr(getattr(factor, "ValueComponent", None), "wrappedValue", None)
                si = getattr(factor, "UnitComponent", None)
                si_prefix = getattr(si, "Prefix", None)
                si_mm = _PREFIX_MM.get(si_prefix) if getattr(si, "Name", "") == "METRE" else None
                name = getattr(unit, "Name", "") or unit.is_a()
                if value is None or si_mm is None:
                    return {"name": name, "prefix": None, "mm_per_unit": None,
                            "source": unit.is_a(),
                            "reason": f"the file declares its length unit as {name}, and its "
                                      f"conversion factor could not be read"}
                return {"name": name, "prefix": None, "mm_per_unit": float(value) * si_mm,
                        "source": f"{unit.is_a()}({name}, {value} x SI {si_prefix or ''}METRE)"}
            if unit.is_a("IfcSIUnit"):
                prefix = unit.Prefix or None
                name = unit.Name or ""
                factor = _PREFIX_MM.get(prefix)
                written = f"IFCSIUNIT(*,.LENGTHUNIT.,{'.' + prefix + '.' if prefix else '$'},.{name}.)"
                if name != "METRE" or factor is None:
                    return {"name": name, "prefix": prefix, "mm_per_unit": None,
                            "source": written,
                            "reason": f"the file declares {prefix or ''} {name} as its length unit, "
                                      f"which this reader does not convert"}
                return {"name": name, "prefix": prefix, "mm_per_unit": factor, "source": written}
            return {"name": getattr(unit, "Name", ""), "prefix": None, "mm_per_unit": None,
                    "source": unit.is_a(),
                    "reason": f"the file declares its length unit as {unit.is_a()} "
                              f"({getattr(unit, 'Name', '')}), which this reader does not convert"}
    return {"name": None, "prefix": None, "mm_per_unit": None, "source": None,
            "reason": "the file declares no length unit"}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="unified_bim.ifc_worker")
    parser.add_argument("--file", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    record = {"status": "ok", "exit_code": 0, "file": Path(args.file).name}
    try:
        import ifcopenshell
    except ImportError:
        record.update({"status": "reader_not_installed", "exit_code": 4,
                       "reason": "IfcOpenShell is not installed in this interpreter"})
        Path(args.out).write_text(json.dumps(record), encoding="utf-8")
        return 4
    try:
        model = ifcopenshell.open(args.file)
    except Exception as exc:  # noqa: BLE001 - any failure to open is a refusal, with the reason
        record.update({"status": "refused", "exit_code": 2, "reason": f"{type(exc).__name__}: {exc}"})
        Path(args.out).write_text(json.dumps(record), encoding="utf-8")
        return 2
    text = Path(args.file).read_text(encoding="utf-8", errors="replace")
    types, products = {}, []
    for entity in model:
        name = entity.is_a().upper()
        types[name] = types.get(name, 0) + 1
    for product in model.by_type("IfcProduct"):
        kind = product.is_a().upper()
        category = MAPPING.get(kind)
        if not category:
            continue
        try:
            built = _footprint(product)
        except Exception as exc:  # noqa: BLE001 - one bad product must not lose the file
            built = {"defeated": [f"{type(exc).__name__}: {exc}"]}
        storey = ""
        for rel in getattr(product, "ContainedInStructure", []) or []:
            storey = getattr(rel.RelatingStructure, "Name", "") or ""
        entry = {"type": kind, "guid": product.GlobalId, "name": product.Name or "",
                 "category": category, "storey": storey}
        if category in ("door", "window"):
            entry["host"] = _host_of(product)
        if built and "footprint" in built:
            entry.update(built)
        elif built and "defeated" in built:
            entry["defeated"] = built["defeated"]
        products.append(entry)
    record["length_unit"] = _length_unit(model)
    record.update({"records": {"in_file": sum(1 for line in text.splitlines() if line.startswith("#")),
                               "read": len(list(model))},
                   "types": types, "products": products,
                   "notes": [f"{sum(1 for p in products if 'footprint' not in p)} products have no geometry this "
                             "reader can turn into a plan outline; each names the representation that defeated it"]})
    Path(args.out).write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    return 0


def _guard(argv=None) -> int:
    """Any failure still writes a record and returns a number: 5 is "the reader failed"."""
    try:
        return main(argv)
    except Exception as exc:  # noqa: BLE001
        import traceback
        target = Path(argv[argv.index("--out") + 1]) if argv and "--out" in argv else None
        record = {"status": "reader_failed", "exit_code": 5,
                  "reason": f"{type(exc).__name__}: {exc}",
                  "traceback": traceback.format_exc()[-2000:]}
        if target:
            target.write_text(json.dumps(record), encoding="utf-8")
        return 5


if __name__ == "__main__":
    sys.exit(_guard(sys.argv[1:]))
