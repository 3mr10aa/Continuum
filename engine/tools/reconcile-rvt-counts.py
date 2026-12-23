#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Reconcile the .rvt reader's count with the Revit add-in's count, item by item.

The two numbers answer different questions and are both right:

  the add-in   `FilteredElementCollector(doc).WhereElementIsNotElementType()` - every
               non-type element in the document: model elements, rooms, openings,
               groups, grids, views, sheets, levels, dimensions, annotations, tags,
               materials, sketches, reference planes, fill patterns.
  this reader  building elements only: one record per Revit ElementId that appears as
               an IFC product in the export.

So a difference is not an error until it is itemised. This script does the itemising.

    python3 tools/reconcile-rvt-counts.py --manifest school.manifest.json \
                                          --addin addin-school.json

`--manifest` is a coverage manifest written by `tools/measure-rvt.py --out DIR`
(`<name>.manifest.json`). `--addin` is the add-in's own JSON: either its whole record
(the one with `counts` and `nodes`), or just the `counts` dict. With `nodes` - which the
add-in already writes, one per element with `class` and `category` - the difference is
closed to the category. Without them only the totals can be reconciled, and the script
says which categories it cannot attribute instead of guessing.
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

#: Categories the add-in counts that an IFC export does not write as products. Named
#: here so the reconciliation has a place to put them, not as a claim about any file.
NOT_EXPORTED = {
    "Rooms": "written as IfcSpace only when the export resolves them",
    "Openings": "an opening is a void in its host, not a product",
    "Grids": "an axis grid is annotation",
    "Lines": "model lines are not building elements",
    "Dimensions": "annotation",
    "Text Notes": "annotation",
    "Reference Planes": "construction geometry",
    "Materials": "a material is not an element of the building",
    "Views": "a view is not an element of the building",
    "Sheets": "a sheet is not an element of the building",
    "Levels": "a level is a datum",
    "Groups": "a group instance contains its members, which are counted too",
    "Schedules": "a schedule is documentation",
    "Mass": "written as IfcBuildingElementProxy only when the export keeps it",
}


def load_manifest(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    coverage = data.get("coverage") or {}
    return {"file": data.get("file"), "version": data.get("version"),
            "read": coverage.get("elements_read"), "in_ifc": coverage.get("elements_in_ifc"),
            "with_geometry": coverage.get("elements_with_real_geometry"),
            "by_category": coverage.get("by_category") or {}}


def load_addin(path: Path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if "counts" in data:
        counts = data["counts"]
        nodes = data.get("nodes") or data.get("elements") or []
    else:
        counts = data
        nodes = []
    histogram = collections.Counter()
    classes = collections.Counter()
    for node in nodes:
        if not isinstance(node, dict):
            continue
        histogram[str(node.get("category") or "(no category)")] += 1
        classes[str(node.get("class") or "")] += 1
    return counts, histogram, classes, bool(nodes)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", required=True, help="a <name>.manifest.json from measure-rvt.py --out")
    parser.add_argument("--addin", required=True, help="the add-in's JSON record or its counts dict")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    mine = load_manifest(Path(args.manifest))
    counts, histogram, classes, have_nodes = load_addin(Path(args.addin))
    building = counts.get("elements_building")
    total = counts.get("elements")

    print(f"file                 {mine['file']} (Revit {mine['version']})")
    print(f"reader: read         {mine['read']}")
    print(f"reader: in ifc       {mine['in_ifc']}")
    print(f"reader: with geometry {mine['with_geometry']}")
    print(f"reader: by category  {dict(sorted(mine['by_category'].items(), key=lambda kv: -kv[1]))}")
    print()
    print(f"add-in: elements     {total}")
    print(f"add-in: building     {building}")
    print(f"add-in: types        {counts.get('element_types')}")
    print(f"add-in: views        {counts.get('views')}  sheets {counts.get('sheets')}  levels {counts.get('levels')}")
    print()
    if building is not None and mine["read"] is not None:
        print(f"difference, building - read: {building - mine['read']}")
    if total is not None and building is not None:
        print(f"difference, all - building:  {total - building}  (document content that is not a building element)")
    print()

    if not have_nodes:
        print("No per-element `nodes` in the add-in record, so the difference cannot be closed by category here.")
        print("What would close it: the add-in's own per-element list (it already writes `class` and")
        print("`category` on every node), or the same counts with a category histogram.")
        print("Categories that explain a difference of this shape, and are not IFC products:")
        for name, why in NOT_EXPORTED.items():
            print(f"  - {name}: {why}")
        return 0

    print(f"{'category':<28}{'add-in':>8}{'reader':>8}{'diff':>8}")
    print("-" * 52)
    mine_lower = {str(k).lower(): v for k, v in mine["by_category"].items()}
    attributed = 0
    for category, count in histogram.most_common():
        match = mine_lower.get(category.lower(), 0)
        attributed += min(count, match)
        print(f"{category[:27]:<28}{count:>8}{match:>8}{count - match:>8}")
    print("-" * 52)
    print(f"matched: {attributed}; unattributed add-in elements: {(building or total or 0) - attributed}")
    if classes:
        print()
        print("by class:", dict(classes.most_common(15)))
    if args.json:
        print(json.dumps({"mine": mine, "addin_counts": counts, "histogram": dict(histogram)}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
