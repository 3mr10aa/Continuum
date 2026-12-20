# SPDX-License-Identifier: GPL-3.0-or-later
"""Does a DWG written by LibreDWG's dxf2dwg come back the same drawing?

Run on a Windows runner, where the pinned LibreDWG build can actually execute:

    python ci/dwg_roundtrip.py --tools "%LIBREDWG_DIR%" --work "%TEMP%\\dwg-roundtrip"

The things compared, and nothing else:

1. the number of objects,
2. the object types (the reader's own vocabulary: line, poly, circle, text),
3. the layers and how many objects sit on each,
4. the drawn area - every closed boundary the reader can measure, in mm2 - but only when
   the sample actually has one. A sample with no closed boundary measures 0.0 on both
   sides, and 0.0 against 0.0 is not a comparison: the step says so instead of claiming
   the area agreed.

And one number that is not a comparison but a requirement: dwgread, LibreDWG's own reader,
must see more than nothing in the file that was written, and must count the same objects
this product's reader counts. The first version of this step skipped that check whenever
dwgread reported zero, which made it green on an 8 KB DWG its own reader could not see.

Any difference that is not explained by a loss written down in the writer's LOSSES list
fails the step by name. The point of the step is not to see a green tick: it is that
"the product writes DWG" is never said until this ran and agreed.
"""
from __future__ import annotations

import argparse
import collections
import json
import subprocess
import sys
import tempfile
from pathlib import Path

EXIT_OK, EXIT_MISMATCH, EXIT_TOOL, EXIT_EXPORT = 0, 1, 2, 3


def _engine() -> Path:
    return Path(__file__).resolve().parents[1] / "engine"


def _sample_dxf(work: Path) -> Path:
    """The DXF this product writes, from the project the repository already ships."""
    sys.path.insert(0, str(_engine()))
    sys.path.insert(0, str(_engine() / "continuum_mcp/programs/unified/examples"))
    import make_sample  # noqa: PLC0415
    from continuum_mcp.programs.unified.contract import build_document  # noqa: PLC0415
    from continuum_mcp.programs.unified.model import load_project  # noqa: PLC0415
    from continuum_mcp.programs.unified.server import export_all  # noqa: PLC0415

    project_dir = work / "sample"
    if not project_dir.exists():
        make_sample.main(project_dir)
    document = build_document(load_project(project_dir / "project.json"), "2026-01-01T00:00:00")
    out = work / "out"
    export_all(document, out)
    return out / "model.dxf"


def _run(argv, label: str) -> subprocess.CompletedProcess:
    done = subprocess.run(argv, capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit(f"{label} exited {done.returncode}: {(done.stderr or done.stdout).strip()[:400]}")
    return done


def _measure(dxf: Path) -> dict:
    sys.path.insert(0, str(_engine()))
    from continuum_mcp.programs.unified.dxf_reader import read_dxf  # noqa: PLC0415

    drawing = read_dxf(dxf)
    kinds = collections.Counter(e["type"] for e in drawing["entities"])
    layers = collections.Counter(e["layer"] for e in drawing["entities"])
    area = 0.0
    areas = 0
    for annotation in drawing.get("annotations") or []:
        if annotation.get("type") == "hatch" and annotation.get("area"):
            area += float(annotation["area"])
            areas += 1
    return {"objects": len(drawing["entities"]),
            "types": dict(sorted(kinds.items())),
            "layers": dict(sorted(layers.items())),
            "area_mm2": round(area, 3),
            # How many boundaries were actually summed. Without it, 0.0 mm2 is
            # indistinguishable from "there was nothing to measure".
            "areas": areas}


def _dwgread_view(payload: dict) -> tuple:
    """What dwgread says is in the DWG: how many entities, of what kind, and the version.

    Nothing is assumed about the shape beyond the one list LibreDWG writes its objects
    into, and when an entry does not name its own type this returns None with the keys it
    does have. None is not zero: a count that could not be derived is a step that failed
    to look, and the two must never be confused in a report.
    """
    notes: list = []
    objects = payload.get("OBJECTS")
    if not isinstance(objects, list):
        notes.append(f"the JSON has no OBJECTS list; its top-level keys are {sorted(payload)}")
        return None, {}, "", notes
    kinds: collections.Counter = collections.Counter()
    for entry in objects:
        if not isinstance(entry, dict):
            notes.append(f"OBJECTS holds a {type(entry).__name__}; top-level keys are {sorted(payload)}")
            return None, {}, "", notes
        named = entry.get("entity") or entry.get("object")
        if not isinstance(named, str) or not named:
            notes.append("an object in OBJECTS names no type under 'entity' or 'object'; "
                         f"its keys are {sorted(entry)}")
            return None, {}, "", notes
        kinds[named] += 1
    header = payload.get("FILEHEADER") or payload.get("header") or {}
    version = ""
    if isinstance(header, dict):
        version = str(header.get("ACADVER") or header.get("acadver") or "")
    return sum(kinds.values()), dict(sorted(kinds.items())), version, notes


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tools", required=True, help="directory holding dxf2dwg.exe and dwgread.exe")
    parser.add_argument("--work", default="", help="scratch directory (default: a temp one)")
    args = parser.parse_args(argv)

    tools = Path(args.tools)
    for name in ("dxf2dwg.exe", "dwgread.exe", "dwg2dxf.exe"):
        if not (tools / name).exists():
            print(f"FAIL: {name} is not in {tools}", file=sys.stderr)
            return EXIT_TOOL

    work = Path(args.work) if args.work else Path(tempfile.mkdtemp(prefix="dwg-roundtrip-"))
    work.mkdir(parents=True, exist_ok=True)
    source = _sample_dxf(work)
    if not source.exists():
        print("FAIL: the exporter wrote no model.dxf", file=sys.stderr)
        return EXIT_EXPORT

    dwg = work / "model.dwg"
    _run([str(tools / "dxf2dwg.exe"), "-y", "-o", str(dwg), str(source)], "dxf2dwg")
    if not dwg.exists() or dwg.stat().st_size == 0:
        print("FAIL: dxf2dwg wrote no file", file=sys.stderr)
        return EXIT_TOOL

    as_json = work / "model.dwg.json"
    _run([str(tools / "dwgread.exe"), "-O", "JSON", "-o", str(as_json), str(dwg)], "dwgread")
    try:
        payload = json.loads(as_json.read_text(encoding="utf-8", errors="replace"))
    except ValueError as exc:
        print(f"FAIL: dwgread wrote JSON that does not parse: {exc}", file=sys.stderr)
        return EXIT_TOOL

    back = work / "back.dxf"
    _run([str(tools / "dwg2dxf.exe"), "-y", "-o", str(back), str(dwg)], "dwg2dxf")

    original, returned = _measure(source), _measure(back)
    dwg_objects, dwg_types, version, shape_notes = _dwgread_view(payload)

    print(f"source DXF : {source}")
    print(f"written DWG: {dwg}  ({dwg.stat().st_size} bytes, "
          f"ACADVER {version or 'not read by dwgread'})")
    print(f"dwgread    : {dwg_objects if dwg_objects is not None else 'unreadable'} entities in the file")
    if dwg_types:
        print(f"dwgread    : types {dwg_types}")
    if not version:
        print("version    : dwgread's JSON named no ACADVER, so this step does not measure "
              "the version of the file it wrote")
    for label, measured in (("source", original), ("returned", returned)):
        print(f"{label:>10} : {measured['objects']} objects, "
              f"{len(measured['layers'])} layers, {measured['area_mm2']} mm2 "
              f"from {measured['areas']} closed boundary(ies)")
        print(f"{'':>10}   types {measured['types']}")

    differences = []
    for key in ("objects", "types", "layers"):
        if original[key] != returned[key]:
            differences.append(f"{key}: wrote {original[key]!r}, read back {returned[key]!r}")
    # The area is compared only when there is an area on both sides. Two zeroes are not
    # an agreement, and saying they are is how a step goes green while measuring nothing.
    if original["areas"] and returned["areas"]:
        if original["area_mm2"] != returned["area_mm2"]:
            differences.append(f"area_mm2: wrote {original['area_mm2']!r}, "
                               f"read back {returned['area_mm2']!r}")
    else:
        print("area       : not measured - the sample has no closed boundary, so both sides "
              "are 0.0 and this step does not claim the area agreed")
    # dwgread is the independent reader, and its silence is a finding, not a pass. The
    # first version of this file wrote `if dwg_objects and ...`, so a zero skipped the
    # comparison and the step was green on a DWG its own reader could not see.
    if dwg_objects is None:
        differences.append("dwgread's JSON could not be read into a count: " + "; ".join(shape_notes))
    elif dwg_objects == 0:
        differences.append("dwgread found 0 entities in the DWG: the file carries nothing "
                           "that reader can see")
    elif dwg_objects != returned["objects"]:
        differences.append(f"dwgread saw {dwg_objects} entities, our reader saw {returned['objects']}")
    if differences:
        print("\nFAIL: the DWG is not the drawing that was written:", file=sys.stderr)
        for line in differences:
            print("  - " + line, file=sys.stderr)
        print("The writer stays out of the product until this agrees.", file=sys.stderr)
        return EXIT_MISMATCH
    area_note = "" if original["areas"] else ", with the area not measured (no closed boundary in the sample)"
    print(f"\nOK: objects, types and layers agree through a full DWG round trip, "
          f"and dwgread read {dwg_objects} entities from the file{area_note}.")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
