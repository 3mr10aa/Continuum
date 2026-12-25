#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Assemble the per-file coverage record the UI reads from measurement records.

`tools/measure-rvt.py --out DIR` writes one `<file>.json` per Revit file. This turns a
folder of those into one record that says, per file, what the reader read, how much of it
carries drawable geometry, and whether the gate lets it be drawn - plus the totals, so a
screen can say "5 of 7 files can be drawn" instead of a bare percentage.

    python3 tools/rvt-coverage.py --records /tmp/m --out engine/docs/rvt-coverage.json

The record is a statement about the files that were measured, not about Revit: every
figure in it came from a read that ran, and each file is named by its SHA-256 so the read
can be repeated on the same bytes.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path


OPENING_FIELDS = ("doors", "windows", "with_a_host", "without_a_host", "host_sources_agree",
                  "host_sources_disagree", "ifc_rel_voids", "ifc_rel_fills",
                  "openings_without_a_filling", "doors_and_windows_with_no_host_named",
                  "doors_and_windows_without_a_usable_host")


def _sum_openings(records: list) -> dict:
    """The per-file openings added up, computed here rather than in someone's message.

    A total quoted from a message is a total nobody measured: it is the one figure with no
    command behind it. These are summed from the records in this file, and a test checks the
    sum against the per-file records.
    """
    totals = {field: 0 for field in OPENING_FIELDS}
    for row in records:
        block = row.get("openings") or {}
        for field in OPENING_FIELDS:
            totals[field] += block.get(field) or 0
    totals["doors_and_windows"] = totals["doors"] + totals["windows"]
    totals["note"] = "summed from the per-file records in this file; nothing here is typed"
    return totals


def _sum_parameters(records: list) -> dict:
    """The parameter rows across the files, summed from each file's own counts.

    Every number here is a sum of a number in a record: the totals say how many parameter rows
    these files carried, how many got a name, and how many did not, with the ids that did not.
    """
    # The per-file distinct-id counts are not summed: 61 distinct ids in one file and 58 in
    # another are not 119 ids, they may be the same ids. Only the ids the table does not
    # publish are listed by id, so the union of those is a real count.
    totals = {"files_with_a_parameters_block": 0, "rows": 0, "rows_named_by_the_file": 0,
              "rows_built_in": 0, "rows_named_from_the_table": 0, "rows_with_no_name": 0,
              "attached_rows": 0, "not_attached": {}}
    unresolved = {}
    for row in records:
        block = row.get("parameters") or {}
        if not block:
            continue
        totals["files_with_a_parameters_block"] += 1
        for key in ("rows", "rows_named_by_the_file", "rows_built_in", "rows_named_from_the_table",
                    "rows_with_no_name", "attached_rows"):
            totals[key] += block.get(key) or 0
        for reason, count in (block.get("not_attached") or {}).items():
            totals["not_attached"][reason] = totals["not_attached"].get(reason, 0) + count
        for entry in block.get("built_in_ids_not_in_the_table") or []:
            seen = unresolved.setdefault(entry["parameter_id"], {"rows": 0, "files": []})
            seen["rows"] += entry.get("rows") or 0
            seen["files"].append(row.get("file"))
    totals["distinct_built_in_ids_not_in_the_table"] = len(unresolved)
    totals["built_in_ids_not_in_the_table"] = [
        {"parameter_id": key, "rows": value["rows"], "files": value["files"]}
        for key, value in sorted(unresolved.items(), key=lambda kv: -kv[1]["rows"])]
    totals["note"] = ("rows is the sum of each record's own rows; a row is counted once in that "
                      "record, so the sum is a count of rows and not of distinct parameters. The "
                      "per-file distinct-id counts are not summed for the same reason, and the ids "
                      "Autodesk does not publish are counted as a union because each is listed by id")
    return totals


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--records", required=True, help="folder of <file>.json from measure-rvt.py --out")
    parser.add_argument("--out", required=True, help="where to write the coverage record")
    parser.add_argument("--threshold", type=float, default=0.90)
    args = parser.parse_args(argv)

    records = []
    for path in sorted(Path(args.records).glob("*.json")):
        if path.name.endswith(".manifest.json"):
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        if "file" not in data:
            continue
        # The reason behind the verdict, not only the verdict: the manifest beside the
        # record names what the reader could not reach.
        manifest_path = path.with_name(path.stem + ".manifest.json")
        cause = None
        if manifest_path.exists():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            coverage = manifest.get("coverage") or {}
            failures = coverage.get("geometry_failures") or {}
            cause = {
                "geometry_failures": dict(sorted(failures.items(), key=lambda kv: -kv[1])[:3]),
                "unsupported_features": (coverage.get("unsupported_features") or [])[:6],
                "levels_source": (manifest.get("levels") or {}).get("source"),
                "elements_without_geometry": coverage.get("elements_without_geometry"),
                "elements_with_bounding_box_only": coverage.get("elements_with_bounding_box_only"),
            }
        records.append({
            "file": data.get("file"),
            "sha256": data.get("sha256"),
            "revit_version": data.get("revit_version"),
            "revit_build": data.get("revit_build"),
            "elements_read": data.get("elements_read"),
            "elements_in_ifc": data.get("elements_in_ifc"),
            "building_elements_decoded": data.get("building_elements_decoded"),
            "building_elements_total": data.get("building_elements_total"),
            "building_elements_drawn": data.get("building_elements_drawn"),
            "building_elements_solid": data.get("building_elements_solid"),
            "table_rows_decoded": data.get("table_rows_decoded"),
            "table_rows_total": data.get("table_rows_total"),
            "table_rows_note": data.get("table_rows_note"),
            "elements_with_geometry": data.get("elements_with_geometry"),
            "geometry_share_of_ifc_solids": data.get("geometry_share_of_ifc_solids"),
            "geometry_share_of_ifc_all": data.get("geometry_share_of_ifc_all"),
            "geometry_share_of_read": data.get("geometry_share_of_read"),
            "bounding_boxes": data.get("bounding_boxes"),
            "no_shape": data.get("no_shape"),
            "ifc_seconds": data.get("ifc_seconds"),
            "total_seconds": data.get("total_seconds"),
            "gate": data.get("gate") or ("no_verdict" if data.get("error") else None),
            "headline": data.get("headline") or data.get("error"),
            "ifc_sha256": data.get("ifc_sha256"),
            "drawn_share": data.get("drawn_share"),
            "with_real": data.get("elements_with_geometry"),
            "with_box": data.get("bounding_boxes"),
            "with_parts": data.get("with_parts"),
            "openings": data.get("openings"),
            "parameters": data.get("parameters"),
            "unsupported_features": data.get("unsupported_features"),
            "covered_features": data.get("covered_features"),
            "model": data.get("model"),
            "ifc_solids": data.get("ifc_solids"),
            "ifc_spaces": data.get("ifc_spaces"),
            "spaces_with_body": data.get("spaces_with_body"),
            "without_geometry": (cause or {}).get("elements_without_geometry") if cause else None,
            "parts_note": data.get("parts_note"),
            "cause": cause,
        })
    if not records:
        print(f"no measurement records under {args.records}", file=sys.stderr)
        return 2

    drawn = [r for r in records if r["gate"] == "drawn"]
    refused = [r for r in records if r["gate"] == "element-data-only"]
    bound = [r for r in records if r["gate"] == "memory_bound_reached"]
    undecided = [r for r in records if r["gate"] not in ("drawn", "element-data-only", "memory_bound_reached")]
    summary = {
        "schema": "continuum/rvt-coverage/1",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "gate": {
            "threshold": args.threshold,
            "what_it_decides": ("a read is drawn only when at least this share of its solid elements "
                                "carry their own geometry rather than a bounding box; below it the Core "
                                "panel says the file has element data but no drawable geometry"),
        },
        "totals": {"files": len(records), "drawn": len(drawn), "refused": len(refused),
                   "openings": _sum_openings(records),
                   "parameters": _sum_parameters(records),
                   "no_verdict": len(undecided), "memory_bound_reached": len(bound),
                   "drawn_share": round(len(drawn) / len(records), 4),
                   "note": ("no_verdict means the read did not finish (killed, timed out, or the "
                            "reader is not installed); it has no percentage because a percentage "
                            "from a read that did not finish is a number about the machine. "
                            "memory_bound_reached means the read stopped itself at its own memory "
                            "bound: it has no percentage either, and the counts it stopped at are "
                            "in that file's row")},
        "files": records,
    }
    # One file per measured file, beside the index: a number that opens a gate has to be
    # readable on its own, against the bytes it was measured on.
    per_file = Path(args.out).parent / "rvt-coverage"
    per_file.mkdir(parents=True, exist_ok=True)
    for row in records:
        (per_file / f"{Path(str(row['file'])).stem}.json").write_text(
            json.dumps(row, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{out}: {len(records)} files, {len(drawn)} drawn, {len(refused)} refused, "
          f"{len(undecided)} no verdict, {len(bound)} memory bound ({summary['totals']['drawn_share']:.0%} "
          f"drawn at a {args.threshold:.0%} threshold)")
    for row in records:
        if row["gate"] not in ("drawn", "element-data-only"):
            print(f"  {row['file']:<22} -> {row['gate']}: {(row['headline'] or '')[:70]}")
            continue
        share = row["geometry_share_of_ifc_solids"] or 0.0
        print(f"  {row['file']:<22} v{row['revit_version']}  "
              f"{row['elements_with_geometry']}/{row['elements_in_ifc']} "
              f"({share:.1%})  boxes {row['bounding_boxes']}  -> {row['gate']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
