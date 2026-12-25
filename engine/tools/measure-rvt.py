#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Measure the .rvt reader on a folder of Revit files, and print every number separately.

    cd engine
    python3 tools/measure-rvt.py /path/to/rvt/files

Nothing here is specific to a file or a project: it walks the folder it is given and
runs the reader the engine runs (`continuum_mcp.programs.unified.rvt_reader`). One row
per file, then a JSON record per file if `--out` is given, so a number in a report can
be traced back to the run that produced it.

The columns are separate on purpose, and none of them is quoted alone:

  read        elements the reader decoded from the file's element table
  in ifc      elements that reached the IFC export (the walker decoded some that the
              export then left out, and both counts are real)
  geom        elements carrying geometry that is not a bounding box
  of ifc sol  geom / the IFC's solids (in ifc minus its spaces) - the figure that flatters
  of read     geom / read        - the figure a person would assume "of the model" means
  boxes       elements drawn from their bounding box rather than their own shape
  none        elements with no shape at all
  ifc s       seconds in the IFC export alone
  total s     seconds for the whole read, geometry parsing included

A file can be 99% "with geometry" of the IFC and still be 91% boxes; `boxes` is the
column that says so.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp.programs.unified.rvt_model import assess, model_from_reading  # noqa: E402
from continuum_mcp.programs.unified.rvt_reader import RvtReadError, read_rvt  # noqa: E402

HEADER = ("file", "sha256", "revit", "read", "in ifc", "geom", "of ifc sol", "of read",
          "boxes", "none", "ifc s", "total s", "gate")


def measure(path: Path) -> dict:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    try:
        reading = read_rvt(str(path))
    except RvtReadError as exc:
        # A read that did not finish has no verdict: a percentage taken from a read that
        # was killed is a number about the machine, not about the file.
        return {"file": path.name, "sha256": digest, "error": str(exc),
                "gate": "no_verdict", "exit_code": getattr(exc, "exit_code", None)}
    coverage = (reading.get("manifest") or {}).get("coverage") or {}
    timings = (reading.get("manifest") or {}).get("timings") or {}
    model = model_from_reading(reading)
    gate = assess(reading.get("manifest") or {})
    if gate["state"] == "memory_bound_reached":
        # No percentage: the read stopped at its memory bound, so a share of what it managed
        # to parse is a number about the machine. The counts it stopped at are in the manifest.
        return {"file": path.name, "sha256": digest, "error": gate["headline"],
                "gate": "memory_bound_reached", "exit_code": reading.get("exit_code"),
                "manifest": reading.get("manifest")}
    row = {
        "file": path.name,
        "sha256": digest,
        "revit_version": reading.get("version"),
        "revit_build": reading.get("build"),
        "elements_read": coverage.get("elements_read"),
        "elements_in_ifc": coverage.get("elements_in_ifc"),
        "elements_with_geometry": coverage.get("elements_with_real_geometry"),
        "geometry_share_of_ifc_solids": coverage.get("geometry_share_of_ifc_solids"),
        "geometry_share_of_ifc_all": coverage.get("geometry_share_of_ifc_all"),
        "geometry_share_of_read": coverage.get("geometry_share_of_read"),
        "bounding_boxes": coverage.get("elements_with_bounding_box_only"),
        "no_shape": coverage.get("elements_without_geometry"),
        "ifc_seconds": timings.get("ifc_export"),
        "total_seconds": timings.get("total"),
        "ifc_sha256": ((reading.get("manifest") or {}).get("ifc") or {}).get("sha256"),
        "ifc_sha256_body": ((reading.get("manifest") or {}).get("ifc") or {}).get("sha256_body"),
        "with_parts": coverage.get("elements_with_geometry_in_their_parts"),
        "openings": coverage.get("openings"),
        # The two pairs, carried as they are named in the manifest: what the building side
        # says and what the table side says, never one as the other's denominator.
        "building_elements_decoded": coverage.get("building_elements_decoded"),
        "building_elements_total": coverage.get("building_elements_total"),
        "building_elements_drawn": coverage.get("building_elements_drawn"),
        "building_elements_solid": coverage.get("building_elements_solid"),
        "table_rows_decoded": coverage.get("table_rows_decoded"),
        "table_rows_total": coverage.get("table_rows_total"),
        "table_rows_note": coverage.get("table_rows_note"),
        "parameters": coverage.get("parameters"),
        "unsupported_features": coverage.get("unsupported_features"),
        "covered_features": coverage.get("covered_features"),
        "model": _model_block(model),
        "ifc_solids": coverage.get("ifc_solids"),
        "ifc_spaces": coverage.get("ifc_spaces"),
        "spaces_with_body": coverage.get("spaces_with_body"),
        "parts_note": coverage.get("parts_note"),
        "drawn_share": round(gate.get("geometry_fraction") or 0.0, 6),
        "counts": model["counts"],
        "gate": gate["state"],
        "headline": gate["headline"],
        "manifest": reading.get("manifest"),
    }
    return row


def _model_block(model: dict) -> dict:
    """What the canonical-bim/1 model carries, counted - the shape the DXF path produces.

    A wall is an instance with an axis, a thickness and a height; an opening names its host
    and its offset along that axis. These are the fields the plan draws from, so they are
    counted here rather than asserted in a report.
    """
    walls = model.get("walls") or []
    thicknesses, heights = {}, {}
    for wall in walls:
        if wall.get("thickness"):
            thicknesses[wall["thickness"]] = thicknesses.get(wall["thickness"], 0) + 1
        if wall.get("height"):
            heights[wall["height"]] = heights.get(wall["height"], 0) + 1
    reasons = {}
    for opening in model.get("unhosted_openings") or []:
        reasons[opening.get("why") or "unnamed"] = reasons.get(opening.get("why") or "unnamed", 0) + 1
    example = None
    if walls:
        wall = max(walls, key=lambda w: len([o for o in model.get("openings") or [] if o["host"] == w["id"]]))
        example = {key: wall.get(key) for key in ("id", "level", "start", "end", "thickness", "height")}
        example["openings"] = [o["id"] for o in (model.get("openings") or []) if o["host"] == wall["id"]]
    return {
        "counts": model.get("counts"),
        "walls_with_thickness": len([w for w in walls if w.get("thickness")]),
        "walls_without_thickness": len([w for w in walls if not w.get("thickness")]),
        "wall_thicknesses": dict(sorted(thicknesses.items(), key=lambda kv: -kv[1])[:8]),
        "walls_with_height": len([w for w in walls if w.get("height")]),
        "walls_without_height": len([w for w in walls if not w.get("height")]),
        "wall_heights": dict(sorted(heights.items(), key=lambda kv: -kv[1])[:8]),
        "openings_bound": len(model.get("openings") or []),
        "openings_unhosted": len(model.get("unhosted_openings") or []),
        "unhosted_reasons": reasons,
        "walls_with_an_opening": len({o["host"] for o in (model.get("openings") or [])}),
        "example_wall": example,
        "note": ("walls are instances with an axis, a thickness and a height; an opening names its host "
                 "and its offset along that axis - the same shape the DXF reader produces, so the plan "
                 "does not know which reader drew it"),
    }


def _pct(value):
    return "" if value is None else f"{value * 100:.1f}%"


def print_table(rows: list[dict]) -> None:
    widths = [max(len(str(r.get(k, ""))) for r in rows + [{k: h for k, h in zip(HEADER, HEADER)}])
              for k in ("file", "sha256", "revit", "gate")]
    head = (f"{'file':<{widths[0]}}  {'sha256':<12}  {'revit':>5}  {'read':>6}  {'in ifc':>6}  "
            f"{'geom':>6}  {'of ifc sol':>10}  {'of read':>7}  {'boxes':>6}  {'none':>5}  {'ifc s':>6}  "
            f"{'total s':>7}  gate")
    print(head)
    print("-" * len(head))
    for row in rows:
        if row.get("error"):
            print(f"{row['file']:<{widths[0]}}  {row['sha256'][:12]}  {'':>5}  {'':>6}  {'':>6}  "
                  f"{'':>6}  {'':>7}  {'':>7}  {'':>6}  {'':>5}  {'':>6}  {'':>7}  refused: {row['error'][:60]}")
            continue
        print(f"{row['file']:<{widths[0]}}  {row['sha256'][:12]}  {str(row['revit_version']):>5}  "
              f"{row['elements_read']:>6}  {row['elements_in_ifc']:>6}  {row['elements_with_geometry']:>6}  "
              f"{_pct(row['geometry_share_of_ifc_solids']):>10}  {_pct(row['geometry_share_of_read']):>7}  "
              f"{row['bounding_boxes']:>6}  {row['no_shape']:>5}  {row['ifc_seconds']:>6}  "
              f"{row['total_seconds']:>7}  {row['gate']}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Measure the .rvt reader over a folder of Revit files.")
    parser.add_argument("path", help="a folder of .rvt/.rfa/.rte files, or one file")
    parser.add_argument("--out", default="", help="write one JSON record per file into this folder")
    parser.add_argument("--json", action="store_true", help="print the rows as JSON instead of a table")
    args = parser.parse_args(argv)

    target = Path(args.path)
    files = ([target] if target.is_file() else
             sorted(p for p in target.rglob("*") if p.suffix.lower() in (".rvt", ".rfa", ".rte")))
    if not files:
        print(f"no .rvt/.rfa/.rte file under {target}", file=sys.stderr)
        return 2

    rows = []
    for path in files:
        row = measure(path)
        rows.append(row)
        if args.out:
            out = Path(args.out)
            out.mkdir(parents=True, exist_ok=True)
            (out / f"{path.stem}.json").write_text(
                json.dumps({k: v for k, v in row.items() if k != "manifest"}, indent=1, ensure_ascii=False)
                + "\n", encoding="utf-8")
            if row.get("manifest"):
                (out / f"{path.stem}.manifest.json").write_text(
                    json.dumps(row["manifest"], indent=1, ensure_ascii=False) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps([{k: v for k, v in r.items() if k != "manifest"} for r in rows], indent=1,
                         ensure_ascii=False))
    else:
        print_table(rows)
        print()
        for row in rows:
            if not row.get("error"):
                print(f"{row['file']}: {row['headline']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
