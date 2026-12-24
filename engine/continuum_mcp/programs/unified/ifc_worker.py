# SPDX-License-Identifier: GPL-3.0-or-later
"""IfcOpenShell in its own process: the LGPL reader is called, never linked.

    python -m unified_bim.ifc_worker --file model.ifc --out record.json

One JSON record and one exit code, the contract's six: 0 read, 2 refused or unreadable,
3 read but partial, 4 the reader is not installed, 5 the reader failed, 6 it timed out.
"""
from __future__ import annotations

import argparse
import json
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
        return [(p.Coordinates[0], p.Coordinates[1]) for p in curve.Points]
    if kind == "IFCINDEXEDPOLYCURVE":
        return [(p[0], p[1]) for p in curve.Points.CoordList]
    return []


def _bbox_footprint(points, z0, z1):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return {"footprint": [[min(xs), min(ys)], [max(xs), min(ys)], [max(xs), max(ys)], [min(xs), max(ys)],
                          [min(xs), min(ys)]],
            "z0": round(z0, 1), "z1": round(z1, 1), "method": "bounding box of the solid"}


def _item_geometry(item, depth=0):
    """One representation item -> a plan footprint, or (None, the kind that defeated us)."""
    if depth > 4:
        return None, "nested deeper than 4 levels"
    kind = item.is_a().upper()
    if kind in ("IFCBOOLEANRESULT", "IFCBOOLEANCLIPPINGRESULT"):
        return _item_geometry(item.FirstOperand, depth + 1)  # the void only subtracts
    if kind == "IFCMAPPEDITEM":
        source = item.MappingSource
        target = item.MappingTarget
        inner, why = _item_geometry(source.MappedRepresentation.Items[0], depth + 1)
        if not inner:
            return None, why
        offset = getattr(target, "Transform", None)  # a 4x4 when the mapping carries one
        if offset and len(offset) >= 12:
            tx, ty, tz = offset[3], offset[7], offset[11]
        else:
            origin = getattr(target, "LocalOrigin", None)
            coordinates = getattr(origin, "Coordinates", None) or (0.0, 0.0, 0.0)
            tx, ty, tz = coordinates[0], coordinates[1], coordinates[2]
        return {"footprint": [[p[0] + tx, p[1] + ty] for p in inner["footprint"]],
                "z0": round(inner["z0"] + tz, 1), "z1": round(inner["z1"] + tz, 1),
                "method": "mapped item: " + inner["method"]}, None
    if kind == "IFCEXTRUDEDAREASOLID":
        profile = item.SweptArea
        profile_kind = profile.is_a().upper()
        if profile_kind in ("IFCARBITRARYCLOSEDPROFILEDEF", "IFCARBITRARYPROFILEDEFWITHVOIDS"):
            points = _points_of(profile.OuterCurve)
        elif profile_kind == "IFCRECTANGLEPROFILEDEF":
            x, y = profile.XDim / 2.0, profile.YDim / 2.0
            points = [(-x, -y), (x, -y), (x, y), (-x, y), (-x, -y)]
        elif profile_kind == "IFCCIRCLEPROFILEDEF":
            import math
            r = float(profile.Radius)
            points = [(r * math.cos(2 * math.pi * i / 16), r * math.sin(2 * math.pi * i / 16)) for i in range(16)]
        elif getattr(profile, "OverallWidth", None) and getattr(profile, "OverallDepth", None):
            # Every I, L, T, U, C and Z profile carries its overall size. The plan wants the
            # column's footprint, and the bounding rectangle of the section is that footprint.
            x, y = float(profile.OverallWidth) / 2.0, float(profile.OverallDepth) / 2.0
            points = [(-x, -y), (x, -y), (x, y), (-x, y), (-x, -y)]
        else:
            return None, f"profile {profile.is_a()}"
        if len(points) < 3:
            return None, f"profile {profile.is_a()} with {len(points)} points"
        origin = item.Position.Location.Coordinates if item.Position else (0, 0, 0)
        return {"footprint": [[p[0] + origin[0], p[1] + origin[1]] for p in points],
                "z0": round(origin[2], 1), "z1": round(origin[2] + float(item.Depth), 1),
                "method": "extruded profile"}, None
    if kind in ("IFCTRIANGULATEDFACESET", "IFCTRIANGULATEDFACESETWITHNORMALS", "IFCPOLYGONALFACESET"):
        # A mesh: the vertices are the geometry, and their bounding rectangle is the plan
        # outline. The file may carry thousands of triangles per element, which is why the
        # reader takes the box rather than the triangles.
        coordinates = getattr(item, "Coordinates", None)
        rows = getattr(coordinates, "CoordList", None) or []
        points = [(float(r[0]), float(r[1]), float(r[2]) if len(r) > 2 else 0.0) for r in rows]
        if not points:
            return None, f"{item.is_a()} with no coordinates"
        zs = [p[2] for p in points]
        return _bbox_footprint([(p[0], p[1]) for p in points], min(zs), max(zs)), None
    if kind in ("IFCFACETEDBREP", "IFCADVANCEDBREP", "IFCMANIFOLDSOLIDBREP",
                "IFCSHELLBASEDSURFACEMODEL", "IFCFACETEDBREPWITHVOIDS"):
        points = []
        shell = getattr(item, "Outer", None)
        for face in getattr(shell, "CfsFaces", None) or []:
            for bound in getattr(face, "Bounds", None) or []:
                for vertex in getattr(getattr(bound, "Bound", None), "Polygon", None) or []:
                    points.append(tuple(vertex.Coordinates))
        for face in getattr(item, "Faces", None) or []:
            for loop in getattr(face, "Bounds", None) or []:
                for vertex in getattr(loop, "Bound", None).Polygon if getattr(loop, "Bound", None) else []:
                    points.append(tuple(vertex.Coordinates))
        if not points:
            return None, f"{item.is_a()} with no readable vertices"
        zs = [p[2] for p in points]
        return _bbox_footprint([(p[0], p[1]) for p in points], min(zs), max(zs)), None
    if kind == "IFCSWEPTDISKSOLID":
        points = _points_of(item.Directrix)
        if not points:
            return None, f"{item.is_a()} with no readable centreline"
        radius = float(getattr(item, "Radius", 0) or 0)
        zs = [0.0]
        return {"footprint": [[p[0] - radius, p[1] - radius] for p in points[:1]] +
                             [[p[0] + radius, p[1] + radius] for p in points[-1:]],
                "z0": round(min(zs), 1), "z1": round(max(zs) + 2 * radius, 1), "method": "swept disk"}, None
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
    """The outline and elevations moved by the product's placement."""
    if matrix is None:
        return built
    try:
        m = matrix
        moved = []
        for point in built["footprint"]:
            x, y = float(point[0]), float(point[1])
            moved.append([m[0][0] * x + m[0][1] * y + m[0][3],
                          m[1][0] * x + m[1][1] * y + m[1][3]])
        built["footprint"] = moved
        lift = float(m[2][3])
        built["z0"] = round(float(built.get("z0") or 0.0) + lift, 1)
        built["z1"] = round(float(built.get("z1") or 0.0) + lift, 1)
        built["placed"] = True
    except Exception:
        pass
    return built


def _footprint(product):
    """The product's plan outline and its two elevations, wherever it stands in the building."""
    representation = getattr(product, "Representation", None)
    if not representation:
        return None
    defeated = []
    for rep in representation.Representations:
        for item in rep.Items:
            built, why = _item_geometry(item)
            if built:
                built["representation"] = item.is_a()
                return _place(built, _placement_matrix(product))
            defeated.append(why)
    if defeated:
        return {"defeated": sorted(set(defeated))}
    return None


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
