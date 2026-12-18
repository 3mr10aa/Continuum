#!/usr/bin/env python3
"""Read a real IFC inside the built payload, through the shipped reader.

The lane's round trip ran in a checkout where IfcOpenShell happened to be installed, which is how
the feature shipped inert: the payload never carried it and the two tests that need it skipped.
This runs where the feature has to work - the payload's own interpreter, an IFC the payload itself
exports, read back as the only source by ifc_worker.py in its own process - and prints the numbers
so the run's log carries them.

Exit code 0 only when the file reads fully and the geometry is where the drawings put it.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

STAMP = "2026-01-01T00:00:00"

# In the payload the interpreter's own path file already puts the package root on sys.path; this
# is for a checkout, where the script is run by path from engine/.
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def main() -> int:
    from continuum_mcp.programs.unified.contract import build_document
    from continuum_mcp.programs.unified.model import load_project
    from continuum_mcp.programs.unified.examples import make_sample
    from continuum_mcp.programs.unified.server import export_all

    try:
        import ifcopenshell  # noqa: F401 - the point of the check
    except ImportError as exc:  # pragma: no cover - the build fails before this in that case
        print(f"the payload's interpreter cannot import ifcopenshell: {exc}")
        return 1

    with tempfile.TemporaryDirectory(prefix="ifc-payload-") as tmp:
        root = Path(tmp)
        make_sample.main(root / "sample")
        from_dxf = build_document(load_project(root / "sample" / "project.json"), STAMP)
        written = export_all(from_dxf, root / "out")
        ifc_file = root / "out" / "model.ifc"
        if not ifc_file.exists():
            print(f"the export wrote no IFC: {sorted(p.name for p in (root / 'out').glob('*'))}")
            return 1
        ifc_bytes = ifc_file.stat().st_size
        project = json.loads((root / "sample" / "project.json").read_text(encoding="utf-8"))
        project["drawings"] = [{"id": "ifc-01", "file": "../out/model.ifc",
                                "discipline": "arch", "level": "L01"}]
        (root / "sample" / "p2.json").write_text(json.dumps(project), encoding="utf-8")
        from_ifc = build_document(load_project(root / "sample" / "p2.json"), STAMP)

    source = from_ifc["sources"][0]
    categories: dict[str, int] = {}
    for element in from_ifc["elements"]:
        categories[element["category"]] = categories.get(element["category"], 0) + 1
    wall = next((e for e in from_ifc["elements"] if e["category"] == "wall"), None)
    coverage = sorted({row["type_name"] for row in from_ifc["coverage"]})

    print(f"ifc: {ifc_file.name} {ifc_bytes} bytes, "
          f"{len(written.get('artifacts', written))} exports written")
    print(f"source: format={source.get('format')} verdict={source.get('verdict')} "
          f"records_in={source.get('records_in')} records_read={source.get('records_read')} "
          f"unit={source.get('unit_inferred')}")
    print(f"elements: {len(from_ifc['elements'])} in {len(categories)} categories: {categories}")
    print(f"wall: z0={wall['z0'] if wall else None} z1={wall['z1'] if wall else None} "
          f"object_ids={len(wall['object_ids']) if wall else 0}")
    print(f"coverage rows: {', '.join(coverage[:8])}{' ...' if len(coverage) > 8 else ''}")

    problems = []
    if source.get("format") != "ifc":
        problems.append(f"the source was read as {source.get('format')!r}, not 'ifc'")
    if source.get("records_in") != source.get("records_read"):
        problems.append(f"read {source.get('records_read')} of {source.get('records_in')} records")
    if (source.get("records_in") or 0) < 700:
        problems.append(f"only {source.get('records_in')} records in the file")
    if not from_ifc["elements"]:
        problems.append("no elements came back from the IFC")
    if wall is None:
        problems.append("no wall in the IFC's elements")
    elif (wall["z0"], wall["z1"]) != (0.0, 3200.0):
        problems.append(f"the wall is at z {wall['z0']}..{wall['z1']}, not 0..3200")
    if "IFCWALL" not in coverage:
        problems.append("the coverage rows do not name IFCWALL")
    if problems:
        for problem in problems:
            print(f"  {problem}")
        return 1
    print("the payload reads a real IFC: every record, the elements, and the wall where the drawings put it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
