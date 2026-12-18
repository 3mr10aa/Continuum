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


def _footprint(product):
    """The product's plan outline and its two elevations, from an extruded area solid."""
    representation = getattr(product, "Representation", None)
    if not representation:
        return None
    for rep in representation.Representations:
        for item in rep.Items:
            if item.is_a().upper() != "IFCEXTRUDEDAREASOLID":
                continue
            profile = item.SweptArea
            profile_kind = profile.is_a().upper()
            if profile_kind in ("IFCARBITRARYCLOSEDPROFILEDEF", "IFCARBITRARYPROFILEDEFWITHVOIDS"):
                points = _points_of(profile.OuterCurve)
            elif profile_kind == "IFCCIRCLEPROFILEDEF":
                import math
                r = float(profile.Radius)
                points = [(r * math.cos(2 * math.pi * i / 16), r * math.sin(2 * math.pi * i / 16))
                          for i in range(16)]
            elif profile_kind == "IFCRECTANGLEPROFILEDEF":
                x, y = profile.XDim / 2.0, profile.YDim / 2.0
                points = [(-x, -y), (x, -y), (x, y), (-x, y), (-x, -y)]
            else:
                continue
            if len(points) < 3:
                continue
            origin = item.Position.Location.Coordinates if item.Position else (0, 0, 0)
            placement = (0.0, 0.0, 0.0)
            if getattr(product, "ObjectPlacement", None) and getattr(product.ObjectPlacement, "RelativePlacement", None):
                location = product.ObjectPlacement.RelativePlacement.Location
                if location is not None:
                    placement = location.Coordinates
            moved = [(p[0] + origin[0] + placement[0], p[1] + origin[1] + placement[1]) for p in points]
            z0 = origin[2] + placement[2]
            return {"footprint": moved, "z0": round(z0, 1), "z1": round(z0 + float(item.Depth), 1)}
    return None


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
        built = _footprint(product)
        storey = ""
        for rel in getattr(product, "ContainedInStructure", []) or []:
            storey = getattr(rel.RelatingStructure, "Name", "") or ""
        products.append({"type": kind, "guid": product.GlobalId, "name": product.Name or "",
                         "category": category, "storey": storey, **(built or {})})
    record.update({"records": {"in_file": sum(1 for line in text.splitlines() if line.startswith("#")),
                               "read": len(list(model))},
                   "types": types, "products": products,
                   "notes": [f"{sum(1 for p in products if 'footprint' not in p)} products have no extruded "
                             "solid, so they are in the model without a plan outline"]})
    Path(args.out).write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
