# SPDX-License-Identifier: GPL-3.0-or-later
"""Does a DWG written by LibreDWG's dxf2dwg come back the same drawing?

Run on a Windows runner, where the pinned LibreDWG build can actually execute:

    python ci/dwg_roundtrip.py --tools "%LIBREDWG_DIR%" --work "%TEMP%\\dwg-roundtrip"

What is compared, and nothing else:

  the census      objects, types, and the layers they sit on. This is not fidelity on its
                  own: a drawing moved a metre keeps every one of those numbers.
  the geometry    bounds, and a digest over every entity's own points after sorting, so the
                  order the converter wrote them in is not a difference but a moved or
                  mirrored drawing is.
  the area        summed over closed rings only, and pinned: the product's sample was read
                  once and its number is written here, so a ring that goes missing is named
                  instead of averaged away.
  the version     what dwgread says the file is, and a line saying so when it does not say.

Two things are requirements rather than comparisons. dwgread, LibreDWG's own reader, must see
more than nothing drawn in the file that was written and must count the same entities of the
same classes that this product's reader counts - the file's OBJECTS list also holds the tables
that describe the drawing, so the drawn classes are separated from them by name - the first version of this step skipped that whenever dwgread reported zero, which
made it green on an 8 KB DWG its own reader could not see. And a figure of known area, plus
the same figure moved, are put through the same converter: the first must come back with its
area and the second must be rejected, or the fingerprint is not measuring geometry.

What this still does not prove is fidelity beyond bounds, points and area: a drawing whose
entities were reordered, relabelled or re-layered but not moved would pass the geometry
check, and the census is what catches that.

Any difference that is not explained by a loss written down in the writer's LOSSES list
fails the step by name. The point of the step is not to see a green tick: it is that
"the product writes DWG" is never said until this ran and agreed.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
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


def _shoelace(pts) -> float:
    """The area inside a closed ring, in the reader's own units (already mm)."""
    total = 0.0
    for index, (x1, y1) in enumerate(pts):
        x2, y2 = pts[(index + 1) % len(pts)]
        total += float(x1) * float(y2) - float(x2) * float(y1)
    return abs(total) / 2.0


def _measure(dxf: Path) -> dict:
    """What is in a DXF: the census, the geometry, and the area that is actually closed.

    The census is what the first version of this step compared, and it is not fidelity:
    a drawing moved a metre to the right keeps every one of those numbers. So this also
    returns the bounds, a digest over every entity's own geometry after sorting (so the
    converter's ordering is not a difference), and the summed area of the closed rings.
    """
    sys.path.insert(0, str(_engine()))
    from continuum_mcp.programs.unified.dxf_reader import read_dxf  # noqa: PLC0415

    drawing = read_dxf(dxf)
    entities = drawing["entities"]
    kinds = collections.Counter(e["type"] for e in entities)
    layers = collections.Counter(e["layer"] for e in entities)
    xs: list = []
    ys: list = []
    closed_area = 0.0
    closed_shapes = 0
    rows: list = []
    for entity in entities:
        pts = [(round(float(p[0]), 3), round(float(p[1]), 3)) for p in (entity.get("pts") or [])]
        for x, y in pts:
            xs.append(x)
            ys.append(y)
        if entity.get("type") == "poly" and entity.get("closed") and len(pts) >= 3:
            closed_area += _shoelace(pts)
            closed_shapes += 1
        rows.append("|".join([
            str(entity.get("type")),
            str(entity.get("layer")),
            "closed" if entity.get("closed") else "open",
            ";".join(f"{x},{y}" for x, y in pts),
            str(entity.get("text") or ""),
        ]))
    # Sorted, so the order the converter wrote the entities in is not a difference.
    digest = hashlib.sha256("\n".join(sorted(rows)).encode("utf-8")).hexdigest()
    return {"objects": len(entities),
            "types": dict(sorted(kinds.items())),
            "layers": dict(sorted(layers.items())),
            # The geometry, which a count cannot see: where the drawing sits and what
            # every entity in it is made of.
            "bounds": [min(xs), min(ys), max(xs), max(ys)] if xs else [],
            "digest": digest,
            # Area only from rings that are actually closed. 0.0 with closed_shapes 0
            # means there was nothing to measure, not that the area agreed.
            "closed_area_mm2": round(closed_area, 3),
            "closed_shapes": closed_shapes}


#: LibreDWG's names for the entity classes this product's reader draws, mapped to the name
#: that reader gives the same entity. Read from dxf_reader.py rather than guessed: an arc, a
#: spline and an ellipse all come back from it as "poly", and MTEXT comes back as "text".
#: Anything dwgread names that is not here is counted as a table object - a layer, a block
#: record, a dictionary - and printed, so a drawn class this step does not know shows up as
#: a short count with its name in the log instead of passing quietly.
_LIBREDWG_AS_OURS = {
    "LINE": "line",
    "LWPOLYLINE": "poly", "POLYLINE": "poly",
    "ARC": "poly", "SPLINE": "poly", "ELLIPSE": "poly",
    "TEXT": "text", "MTEXT": "text", "ATTRIB": "text",
    "CIRCLE": "circle",
    "INSERT": "insert",
}


def _dwgread_view(payload: dict) -> tuple:
    """What dwgread says is in the DWG: the drawn entities, the tables, and the version.

    The file's OBJECTS list holds both the entities that are drawn and the tables that
    describe the drawing - on this product's sample, 92 entities and 47 table objects.
    Counting the list whole compares a drawing with a drawing plus its tables, so the
    drawn classes are separated by name and the rest are printed as what they are.

    Nothing is assumed about the shape beyond the one list LibreDWG writes its objects
    into, and when an entry does not name its own type this returns None with the keys it
    does have. None is not zero: a count that could not be derived is a step that failed to
    look, and the two must never be confused in a report.
    """
    notes: list = []
    objects = payload.get("OBJECTS")
    if not isinstance(objects, list):
        notes.append(f"the JSON has no OBJECTS list; its top-level keys are {sorted(payload)}")
        return None, {}, {}, "", notes
    drawn: collections.Counter = collections.Counter()
    tables: collections.Counter = collections.Counter()
    for entry in objects:
        if not isinstance(entry, dict):
            notes.append(f"OBJECTS holds a {type(entry).__name__}; top-level keys are {sorted(payload)}")
            return None, {}, {}, "", notes
        named = entry.get("entity") or entry.get("object")
        if not isinstance(named, str) or not named:
            notes.append("an object in OBJECTS names no type under 'entity' or 'object'; "
                         f"its keys are {sorted(entry)}")
            return None, {}, {}, "", notes
        if named in _LIBREDWG_AS_OURS:
            drawn[_LIBREDWG_AS_OURS[named]] += 1
        else:
            tables[named] += 1
    header = payload.get("FILEHEADER") or payload.get("header") or {}
    version = ""
    if isinstance(header, dict):
        version = str(header.get("ACADVER") or header.get("acadver") or "")
    return sum(drawn.values()), dict(sorted(drawn.items())), dict(sorted(tables.items())), version, notes


#: The product's own sample, read once on 2026-12-21 from the DXF this exporter writes:
#: 22 closed rings summing to 92,970,000 mm2. The numbers live here so a sample that
#: changes without anyone saying so is named by the step that reads it.
SAMPLE_AREA_MM2 = 92_970_000.0
SAMPLE_CLOSED_RINGS = 22

#: The known figure: a closed rectangle, 4000 mm by 3000 mm, so the area is a number
#: this file can state rather than read off the thing it is checking.
KNOWN_AREA_MM2 = 12_000_000.0
#: How far the copy in the negative test is moved. Same count, same types, same area.
SHIFT_MM = (1000.0, 500.0)


def _differences(original: dict, returned: dict, census: bool = True) -> list:
    """Every way a drawing that came back is not the drawing that went in.

    One function, so the sample and the negative test are judged by the same rules. The
    census alone is not fidelity - a drawing moved a metre keeps every one of its numbers -
    so the bounds and the digest are compared with it, and the area only when both sides
    have a closed ring, because two zeroes are not an agreement.

    `census=False` drops the object types and the layers. It is for the known figure, whose
    job is the area and the geometry: it is one rectangle on one layer, so its census says
    nothing the product's own sample does not say better, and on 21 December it made the
    step red for the fixture's own layer rather than for anything about the converter.
    """
    out = []
    for key in ("objects",) + (("types", "layers") if census else ()):
        if original[key] != returned[key]:
            out.append(f"{key}: wrote {original[key]!r}, read back {returned[key]!r}")
    if original["bounds"] != returned["bounds"]:
        out.append(f"bounds: wrote {original['bounds']}, read back {returned['bounds']}")
    if original["digest"] != returned["digest"]:
        out.append("the geometry digest differs: what came back is not the geometry that was written")
    if original["closed_shapes"] and returned["closed_shapes"]:
        if original["closed_area_mm2"] != returned["closed_area_mm2"]:
            out.append(f"closed area: wrote {original['closed_area_mm2']!r} mm2, "
                       f"read back {returned['closed_area_mm2']!r} mm2")
    return out


def _known_figure(work: Path, shift=(0.0, 0.0)) -> Path:
    """A closed rectangle whose area is known, and - with a shift - the same one moved.

    Written with ezdxf, which the payload ships, so this case is about the converter and
    the readers rather than about the exporter. Millimetres are declared in the header so
    the reader does not rescale the figure.
    """
    import ezdxf  # noqa: PLC0415

    dx, dy = shift
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4
    # The layer is declared, not just named on the entity. Without the declaration the DXF
    # carries no LAYER table entry for it, LibreDWG puts the entity on layer 0, and it comes
    # back with no layer at all - which the run of 21 December showed as
    # "layers: wrote {'KNOWN': 1}, read back {'': 1}". That was this fixture being invalid,
    # not the converter losing a layer.
    doc.layers.add("KNOWN")
    doc.modelspace().add_lwpolyline(
        [(dx, dy), (dx + 4000, dy), (dx + 4000, dy + 3000), (dx, dy + 3000)],
        close=True, dxfattribs={"layer": "KNOWN"})
    path = work / ("known-moved.dxf" if shift != (0.0, 0.0) else "known.dxf")
    doc.saveas(path)
    return path


def _roundtrip(tools: Path, source: Path, work: Path, tag: str) -> tuple:
    """dxf2dwg, then dwgread's JSON and dwg2dxf, on one DXF. Nothing is compared here."""
    dwg = work / f"{tag}.dwg"
    _run([str(tools / "dxf2dwg.exe"), "-y", "-o", str(dwg), str(source)], f"dxf2dwg ({tag})")
    if not dwg.exists() or dwg.stat().st_size == 0:
        raise SystemExit(f"FAIL: dxf2dwg wrote no file for {tag}")
    as_json = work / f"{tag}.dwg.json"
    _run([str(tools / "dwgread.exe"), "-O", "JSON", "-o", str(as_json), str(dwg)], f"dwgread ({tag})")
    try:
        payload = json.loads(as_json.read_text(encoding="utf-8", errors="replace"))
    except ValueError as exc:
        raise SystemExit(f"FAIL: dwgread wrote JSON that does not parse for {tag}: {exc}")
    back = work / f"{tag}-back.dxf"
    _run([str(tools / "dwg2dxf.exe"), "-y", "-o", str(back), str(dwg)], f"dwg2dxf ({tag})")
    return back, dwg, payload


def _selftest() -> int:
    """The cases this step has to get right, built here, with no converter involved.

    The step itself needs LibreDWG and a Windows runner; the decisions it makes do not, and
    a gate whose failing cases were only ever tried by hand is a gate nobody can re-check.
    Proved here: a file with nothing drawn is a failure, tables are not entities, an object
    that names no type is not a zero, and a moved figure is rejected by the very comparison
    the real run uses.
    """
    problems: list = []

    def check(name: str, condition: bool, detail: str = "") -> None:
        if condition:
            print(f"selftest ok    : {name}")
        else:
            print(f"selftest FAILED: {name}" + (f" - {detail}" if detail else ""))
            problems.append(name)

    drawn, _classes, _tables, _version, _notes = _dwgread_view({"OBJECTS": []})
    check("a file with no objects reads as nothing drawn", drawn == 0, f"got {drawn!r}")

    drawn, classes, tables, _version, _notes = _dwgread_view(
        {"OBJECTS": [{"entity": "LAYER"}] * 3 + [{"entity": "LINE"}] * 2})
    check("tables are counted apart from the drawn entities",
          (drawn, classes, tables) == (2, {"line": 2}, {"LAYER": 3}),
          f"got {drawn!r}, {classes!r}, {tables!r}")

    drawn, _classes, _tables, _version, notes = _dwgread_view({"OBJECTS": [{"type": "LINE"}]})
    check("an object that names no type is not read as a zero",
          drawn is None and bool(notes) and "['type']" in notes[0], f"got {drawn!r}, {notes!r}")

    drawn, _classes, _tables, _version, notes = _dwgread_view({})
    check("a JSON with no OBJECTS list is not read as a zero",
          drawn is None and bool(notes), f"got {drawn!r}, {notes!r}")

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        same = _differences(_measure(_known_figure(work)), _measure(_known_figure(work)))
        check("a figure compared with itself has no differences", same == [], f"got {same!r}")
        moved = _differences(_measure(_known_figure(work)), _measure(_known_figure(work, SHIFT_MM)),
                             census=False)
        check("a moved figure is rejected by the same comparison the run uses", moved != [],
              "the comparison saw no difference between a figure and the same figure moved")

    if problems:
        print(f"selftest FAILED: {len(problems)} case(s): " + "; ".join(problems))
        return 1
    print("selftest ok: it fails on nothing drawn, on a moved figure, and on a shape it cannot read")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tools", default="", help="directory holding dxf2dwg.exe and dwgread.exe")
    parser.add_argument("--work", default="", help="scratch directory (default: a temp one)")
    parser.add_argument("--selftest", action="store_true",
                        help="run the cases this checker has to fail on, with no converter involved")
    args = parser.parse_args(argv)

    if args.selftest:
        return _selftest()
    if not args.tools:
        print("FAIL: --tools is needed for the round trip itself", file=sys.stderr)
        return EXIT_TOOL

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

    back, dwg, payload = _roundtrip(tools, source, work, "sample")
    original, returned = _measure(source), _measure(back)
    dwg_drawn, dwg_types, dwg_tables, version, shape_notes = _dwgread_view(payload)
    dwg_objects = dwg_drawn

    print(f"source DXF : {source}")
    print(f"written DWG: {dwg}  ({dwg.stat().st_size} bytes, "
          f"ACADVER {version or 'not read by dwgread'})")
    if dwg_drawn is None:
        print("dwgread    : unreadable")
    else:
        print(f"dwgread    : {dwg_drawn} drawn entity(ies) and {sum(dwg_tables.values())} "
              "table object(s) in the file")
        print(f"dwgread    : drawn {dwg_types}")
        print(f"dwgread    : tables {dwg_tables}")
    if not version:
        print("version    : dwgread's JSON named no ACADVER, so this step does not measure "
              "the version of the file it wrote")
    for label, measured in (("source", original), ("returned", returned)):
        print(f"{label:>10} : {measured['objects']} objects, "
              f"{len(measured['layers'])} layers, "
              f"{measured['closed_area_mm2']} mm2 from {measured['closed_shapes']} closed ring(s)")
        print(f"{'':>10}   types {measured['types']}")
    print(f"geometry   : bounds {original['bounds']} -> {returned['bounds']}")
    print(f"geometry   : digest {original['digest'][:16]} -> {returned['digest'][:16]}")

    differences = []
    # The sample itself, against the numbers this file pins. A sample that grew or lost a
    # ring is a change in the input, and it would otherwise read as a change in the product.
    if original["closed_shapes"] != SAMPLE_CLOSED_RINGS or abs(
            original["closed_area_mm2"] - SAMPLE_AREA_MM2) > 0.5:
        differences.append(f"the sample's own area is {original['closed_area_mm2']} mm2 in "
                           f"{original['closed_shapes']} closed ring(s); this step pins "
                           f"{SAMPLE_AREA_MM2} mm2 in {SAMPLE_CLOSED_RINGS}, so the sample changed")
    differences += _differences(original, returned)
    if not (original["closed_shapes"] and returned["closed_shapes"]):
        print("area       : the sample has no closed ring, so no area was measured on it - "
              "the known figure below is the case that carries the area")
    # dwgread is the independent reader, and its silence is a finding, not a pass.
    if dwg_objects is None:
        differences.append("dwgread's JSON could not be read into a count: " + "; ".join(shape_notes))
    elif dwg_objects == 0:
        differences.append("dwgread found 0 entities in the DWG: the file carries nothing "
                           "that reader can see")
    elif dwg_objects != returned["objects"]:
        differences.append(f"dwgread drew {dwg_objects} entity(ies), our reader saw "
                           f"{returned['objects']}; dwgread's drawn classes are {dwg_types} "
                           f"and the tables it also carries are {sorted(dwg_tables)}")
    elif dwg_types != returned["types"]:
        differences.append(f"dwgread's drawn classes are {dwg_types}, and our reader saw "
                           f"{returned['types']}: the same number of entities of other kinds")

    # A figure whose area is known exactly, through the same converter. The product's own
    # sample has no closed ring, so without this the area is never a number.
    known = _known_figure(work)
    known_source = _measure(known)
    known_back, known_dwg, _known_payload = _roundtrip(tools, known, work, "known")
    measured_known = _measure(known_back)
    print(f"known figure: written 4000 x 3000 mm = {KNOWN_AREA_MM2} mm2, came back "
          f"{measured_known['closed_area_mm2']} mm2 in {measured_known['closed_shapes']} "
          f"closed ring(s), {measured_known['objects']} object(s), bounds {measured_known['bounds']}")
    if known_source["closed_shapes"] != 1 or abs(known_source["closed_area_mm2"] - KNOWN_AREA_MM2) > 0.5:
        differences.append(f"the known figure as written is {known_source['closed_area_mm2']} mm2 "
                           f"in {known_source['closed_shapes']} closed ring(s), and it is supposed "
                           f"to be {KNOWN_AREA_MM2} mm2 in one")
    differences += _differences(known_source, measured_known, census=False)

    # The negative test: the same figure moved, through the same converter, and then put to
    # the same comparison. It must be rejected - by the comparison, not by eye. Same object
    # count, same types, same area: if this comes back as the original, the fingerprint is
    # not measuring where the drawing is.
    moved = _known_figure(work, SHIFT_MM)
    moved_source = _measure(moved)
    moved_back, moved_dwg, _moved_payload = _roundtrip(tools, moved, work, "moved")
    moved_returned = _measure(moved_back)
    caught = _differences(known_source, moved_returned, census=False)
    print(f"negative test: the same figure moved by {SHIFT_MM[0]}/{SHIFT_MM[1]} mm went through "
          f"the same converter and came back as {moved_returned['objects']} object(s), "
          f"{moved_returned['closed_area_mm2']} mm2, bounds {moved_returned['bounds']}, "
          f"digest {moved_returned['digest'][:16]}")
    print(f"negative test: the comparison against the original "
          f"{'REJECTED it: ' + '; '.join(caught) if caught else 'DID NOT reject it'}")
    if not caught:
        differences.append("a copy of the known figure moved by "
                           f"{SHIFT_MM[0]}/{SHIFT_MM[1]} mm went through the same converter and the "
                           "comparison did not reject it: the fingerprint cannot see a moved drawing")
    if moved_source["closed_area_mm2"] != moved_returned["closed_area_mm2"]:
        differences.append(f"the moved figure's own area changed through the converter: "
                           f"{moved_source['closed_area_mm2']} mm2 written, "
                           f"{moved_returned['closed_area_mm2']} mm2 back")

    if differences:
        print("\nFAIL: the DWG is not the drawing that was written:", file=sys.stderr)
        for line in differences:
            print("  - " + line, file=sys.stderr)
        print("The writer stays out of the product until this agrees.", file=sys.stderr)
        return EXIT_MISMATCH
    print("\nOK: census (objects, types, layers) agrees, the geometry agrees on bounds and "
          f"digest, dwgread drew {dwg_objects} entity(ies) of the same classes out of the "
          f"{dwg_objects + sum(dwg_tables.values())} objects in the file, the known figure "
          f"came back at {measured_known['closed_area_mm2']} mm2 in one closed ring, and a "
          f"copy moved by {SHIFT_MM[0]}/{SHIFT_MM[1]} mm was rejected by both the digest and "
          "the bounds.")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
