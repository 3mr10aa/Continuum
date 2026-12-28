"""GET /v1/geometry: one drawing on this machine -> the canonical model the Core page draws.

This is the route the shell's Core page calls, and it is the only place a drawing
file becomes a model. It adds no reader of its own: it drives the Autodesk
program's own offline DXF reader (`programs/autodesk/tools/dxf.py`) and its own
recognition and verification (`programs/autodesk/tools/model.py`), so the page
and the MCP tools see the same model from the same code.

What it refuses, and why the refusal is the point:

* `.dwg` has no local reader anywhere in this tree. It is read through Autodesk
  Design Automation (an APS token and a network) or through the Revit drawing
  server (Revit installed). Naming that is the difference between a page that
  says "not on this machine" and a page that draws nothing.
* `.ifc` has no reader at all. IFC is read through APS Model Derivative, cloud.
* A file with no walls and no columns is not an empty model: it is a refusal
  that names the layers that were there, so the next question is answerable.
"""
from __future__ import annotations

import json
import math
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

from . import definitions

SCHEMA = "canonical-bim/1"


class GeometryRefused(Exception):
    """A drawing that will not become a model, with a reason a person can read."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# A format with no reader at all, and the reason. It is one entry and not a family: a DWG is not
# in here because the reader has its own answer for it (dwg_needs_converter - LibreDWG's dwg2dxf,
# which runs here, is what stands between this machine and a DWG), an IFC is not in here because
# it is read (_from_ifc), and a DGN is in here because there is nothing to read it with. Three
# formats, three different walls; one word for all three - "needs cloud" - named none of them.
NOT_READ_HERE = {
    ".dgn": (
        "no_reader",
        "A DGN is not read on this machine: this build has no reader for it.",
    ),
}


# The reader's own patterns, imported rather than mirrored. They were copied here once, with
# the note that a copy keeps "unknown" from drifting with the program's internals - but a copy
# is exactly how the two definitions drift: edit one and "recognised" means two things in the
# two places the Core page and the MCP tools read. One definition, imported, is the same
# guarantee without the second place to forget. (`model.py` imports math and re only, so this
# is not the heavy import the lazy ones below are there to avoid.)
from .programs.autodesk.tools.model import COL_LAYER, DOOR_BLK, WALL_LAYER, WIN_BLK  # noqa: E402


def unknown_elements(entities: list[dict]) -> list[dict]:
    """What the reader did not turn into a wall, an opening or a column.

    Grouped by what the drawing itself carries - the layer and the entity type, and the
    block name for an insert - so one definition covers every instance in every file.
    Nothing here is guessed: an entity is unknown when no rule of the reader claims it.
    """
    has_wall_layer = any(WALL_LAYER.search(str(e.get("layer") or "")) for e in entities)
    groups: dict[str, dict] = {}
    for e in entities:
        kind = str(e.get("type") or "")
        layer = str(e.get("layer") or "")
        name = str(e.get("name") or "")
        recognised = False
        if kind == "INSERT" and (DOOR_BLK.search(name) or WIN_BLK.search(name)):
            recognised = True
        elif kind in ("LINE", "LWPOLYLINE", "POLYLINE") and (
            WALL_LAYER.search(layer) or not has_wall_layer
        ):
            # The reader's own fallback: with no wall layer named, every line is a wall.
            recognised = True
        elif COL_LAYER.search(layer):
            recognised = True
        if recognised:
            continue
        key = f"{layer or '(no layer)'}|{kind}" + (f"|{name}" if name else "")
        slot = groups.setdefault(key, {"key": key, "layer": layer, "type": kind, "block": name, "count": 0,
                                       "bbox": [float("inf"), float("inf"), float("-inf"), float("-inf")]})
        slot["count"] += 1
        for p in e.get("pts") or []:
            if len(p) >= 2:
                slot["bbox"][0] = min(slot["bbox"][0], float(p[0]))
                slot["bbox"][1] = min(slot["bbox"][1], float(p[1]))
                slot["bbox"][2] = max(slot["bbox"][2], float(p[0]))
                slot["bbox"][3] = max(slot["bbox"][3], float(p[1]))
    out = []
    for slot in groups.values():
        b = slot["bbox"]
        slot["bbox"] = None if b[0] == float("inf") else [round(v, 1) for v in b]
        out.append(slot)
    out.sort(key=lambda r: (-r["count"], r["key"]))
    return out


REVIT_SUFFIXES = (".rvt", ".rfa", ".rte")


def _counts(model: dict) -> dict:
    return {
        key: len(model.get(key) or [])
        for key in ("levels", "walls", "openings", "columns", "beams", "stairs", "foundations", "rooms", "slabs")
    }


def read_revit(path: Path) -> dict:
    """A .rvt/.rfa/.rte on this machine -> the same envelope a DXF read returns.

    The reader is `programs/unified/rvt_reader.py`; the model and the gate are
    `rvt_model`. A read below the geometry threshold is a refusal that carries the
    manifest's own sentence, because the page must say "elements, no drawing" rather
    than draw boxes that read as the building.
    """
    from .programs.unified.rvt_model import assess, model_from_reading, verify
    from .programs.unified.rvt_reader import RvtReadError, read_rvt

    try:
        reading = read_rvt(str(path))
    except RvtReadError as exc:
        text = str(exc)
        if getattr(exc, "exit_code", 2) == 4:
            code = "rvt_reader_missing"
        elif "killed by the operating system" in text or "did not finish" in text:
            # No verdict: the file was not read, so there is nothing to be right or wrong about.
            code = "rvt_no_verdict"
        else:
            code = "rvt_read_failed"
        raise GeometryRefused(code, text)
    model = model_from_reading(reading)
    manifest = reading.get("manifest") or {}
    gate = assess(manifest)
    if gate["state"] == "memory_bound_reached":
        # Its own code, not the coverage refusal: the page must be able to say the read
        # stopped at a memory bound rather than that the file has no drawable geometry.
        raise GeometryRefused("rvt_memory_bound_reached", gate["headline"])
    if gate["state"] != "drawn":
        raise GeometryRefused("rvt_no_drawable_geometry", gate["headline"])
    check = verify(model)
    counts = model["counts"]
    if counts["walls"] == 0 and counts["columns"] == 0 and counts["beams"] == 0:
        raise GeometryRefused(
            "no_elements",
            f"{path.name}: the file was read ({counts['elements']} elements) but no wall, column or beam "
            "was among them, so there is nothing a plan can show.")
    return {
        "ok": True,
        "path": str(path),
        "name": path.stem,
        "schema": model["schema"],
        "units": model["units"],
        "model": model,
        "verify": check,
        "counts": counts,
        "unknown": model.get("unhosted_openings") or [],
        "layers": sorted({str(e.get("category")) for e in model["elements"] if e.get("category")}),
        "reader": reading.get("reader"),
        "revit_version": reading.get("version"),
        "revit_build": reading.get("build"),
        "manifest": manifest,
        "coverage": gate,
        "headline": gate["headline"],
        "read_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def read_drawing(path: str, wall_height: float | None = None, svg_path: str | None = None,
                 pdf_scale: float | None = None, include_svg: bool = False,
                 request: str = "") -> dict:
    """A drawing's path -> {model, verify, counts, layers, kind, plan}. Raises GeometryRefused.

    One reader for every format: the same call the MCP tools make (`reader.build_model`), so
    the Core page and a tool cannot report two different numbers for one file. A format this
    build cannot open is a refusal that names what would open it, never a blank page.

    `request` is the page's own id for this read. When it is given, the read says what it is
    doing as it goes - `convert`, `read` with a count of the records it has taken, `walls`,
    `model` - so a page waiting on a 25,000-primitive drawing can show the stage instead of a
    blank canvas, and so a wait that runs out can name where it stopped.
    """
    from . import progress
    from .reader import Refusal, build_model
    from .reader.render import plan_svg
    from .reader.drawing import open_drawing
    from .reader.plan import recognise
    from .reader.classify import classify

    named = (path or "").strip()
    if not named:
        raise GeometryRefused("no_path", "no drawing was named: call /v1/geometry?path=<file>")
    # The file is asked about before the cache is: a file that was deleted or moved must not be
    # served a model out of memory, because that is an answer about a file that is not there.
    file = Path(named)
    if not file.exists():
        raise GeometryRefused("not_found", f"there is no file at {named}")
    if not file.is_file():
        raise GeometryRefused("not_a_file", f"{named} is not a file")
    # A frame of the page while it is still reading has to be a frame of a read that is still
    # running. The cache is on disk and shared by every process on the machine, so the loading
    # shot - a second run of the same file - was answered from the first run's cache in 57.8 ms
    # and the "during load" picture showed a finished drawing. With this set the answer is read
    # again and the frame is of a read that is actually going.
    fresh = (os.environ.get("CONTINUUM_NO_CACHE") or "").strip() in ("1", "true", "yes")
    cached = None if fresh else _cache_get(named, wall_height, include_svg)
    if cached is not None:
        return cached

    # One place decides the format, and the Revit reader is a backend called from it - not a
    # second road beside it. Everything that is a drawing goes through build_model below, which
    # is the same call the MCP tools make; a .rvt is not a drawing of lines, so its backend
    # answers with the same envelope instead of a Drawing.
    suffix = file.suffix.lower()
    if suffix in REVIT_SUFFIXES:
        return read_revit(file)
    if suffix in NOT_READ_HERE:
        code, message = NOT_READ_HERE[suffix]
        raise GeometryRefused(code, message)
    # The moment a worker took this read, after the arrival line the route printed. Between the
    # two, a request that arrives and waits for a thread is visible as a gap; with the read's own
    # closing line, a read that started and stalled is visible as the second gap.
    import sys as _sys, time as _time
    print(f"geometry: reading path={named!r} request={request!r} at={_time.time():.3f}",
          file=_sys.stderr, flush=True)
    progress.publish(request, "convert" if suffix in (".dwg", ".dws", ".dwt") else "open",
                     note=("the DWG is being converted to DXF" if suffix in (".dwg", ".dws", ".dwt")
                           else "the file is being opened"))
    # The read samples its own stack while it runs. His plan spends 97.5 of its 115 seconds
    # inside the recognition and nothing so far has said which line; a read that finishes
    # quickly prints nothing, so this costs a slow file one frame walk per 50 ms and a fast
    # file nothing at all.
    from .slowread import sampled
    # The read's own time, apart from the fetch and apart from the request: the file is already
    # on disk when this starts, so this is the number that says what the reader costs.
    read_started = time.time()
    try:
        with sampled(f"read {Path(named).name}"), progress.heartbeat(request):
            built, drawing, plan = build_model(named, wall_height=wall_height, svg_path=svg_path,
                                               pdf_scale=pdf_scale, keep=True, progress=request)
    except Refusal as refusal:
        raise GeometryRefused(refusal.code, refusal.message) from refusal
    except FileNotFoundError as exc:
        raise GeometryRefused("not_found", str(exc)) from exc
    finally:
        # The cap memo is emptied when the read ends, not when the process does: a drawing's
        # answers must not be waiting for the next drawing to ask the same question.
        from .reader.plan import _caps_forget
        _caps_forget()
    print(f"geometry: read {Path(named).name} {int((time.time() - read_started) * 1000)} ms",
          file=sys.stderr, flush=True)

    # A wall parked far from the plan is not part of it: it is dropped here, before any count
    # is taken, so the number on the frame is the number of walls the page draws.
    dropped = _drop_far_walls(built)
    if dropped.get("count"):
        built["counts"]["walls"] = len(built.get("walls") or [])
        built["counts"]["openings"] = len(built.get("openings") or [])
    # What the drawing is made of, by type and by the layers each type sits on. The page said
    # `columns=0` on a plan with a column grid drawn in the middle of it, and nothing in the log
    # said what those columns are made of - an INSERT of a block, a CIRCLE, a closed LWPOLYLINE.
    # A census answers it with the file's own names instead of a guess, once per read.
    _ledger = built.get("ledger") or {}
    _types = _ledger.get("types") or {}
    if _types:
        census = {name: {"read": value.get("read"),
                         "layers": (value.get("layers") or [])[:4]}
                  for name, value in sorted(_types.items())}
        print("geometry: types " + json.dumps(census, ensure_ascii=False)[:1500],
              file=__import__("sys").stderr, flush=True)
    counts = dict(built["counts"])
    progress.publish(request, "walls", count=counts.get("walls", 0),
                     note="the elements have been counted")
    counts.setdefault("levels", len(built.get("levels") or []))
    counts.setdefault("beams", 0)
    counts.setdefault("foundations", 0)
    # A drawing with no walls is not a failed read. A section, a detail, a raft, a site map
    # and a services plan are all drawings, and every one of them was refused here before it
    # was ever drawn - the file had been read successfully and thrown away for not being a
    # floor plan. Nothing is refused for what it does not contain: the kind is decided, and
    # the page draws what the drawing has.

    verdict = classify(drawing, plan)
    notes = list(built.get("notes") or [])
    if counts.get("walls", 0) == 0 and counts.get("columns", 0) == 0:
        drawn = sorted(((value, key) for key, value in (built.get("ledger") or {}).get("named", {}).items()),
                       reverse=True)[:5]
        notes.append(
            f"{Path(named).name} was read as {'an' if built['kind'][:1] in 'aeiou' else 'a'} {built['kind']} drawing and holds no walls and no "
            f"columns. What it is made of: "
            + (", ".join(f"{count} {name}" for count, name in drawn) or "primitives the ledger names") + ".")
    # Every element the reader measured goes out in the model, not only the ones the page
    # happened to draw first. A count on the frame that is missing from the JSON is a number
    # nobody downstream can check - the plates, the ledger, the suspects and the notes are
    # part of the reading, so they are part of the answer.
    # The whole model the reader built, not a hand-picked subset of it: a subset silently drops
    # every field added later - the layouts, the sheet's paper scale, the dimensions, the axis
    # labels, the rotation - and the page then draws a drawing with no sheet while the reader
    # is holding five layouts. What is added here is added, never rebuilt.
    model = dict(built)
    model["counts"] = counts
    model["notes"] = notes
    check = {
        "walls": counts.get("walls", 0), "openings": counts.get("openings", 0),
        "columns": counts.get("columns", 0), "stairs": counts.get("stairs", 0),
        "openings_without_host": counts.get("openings_without_host", 0),
        "ok": True,
    }
    if built.get("room_note"):
        notes.append(built["room_note"])
    answer = {
        "ok": True,
        "path": str(Path(named)),
        "route": _route_of(named),
        "name": Path(named).stem,
        "schema": built["schema"],
        "units": built["units"],
        "kind": built["kind"],
        "confidence": built["confidence"],
        "evidence": built["evidence"],
        "discipline": verdict.get("discipline"),
        "model": model,
        # Which reader made this answer, at the top level and not only inside the model: a number
        # without the code that made it is not comparable with another number, and a field that
        # exists only inside a helper is a field the caller never sees. 25 December: the reader
        # reported the tree's commit under this name, then the app path returned None.
        "reader_version": (model.get("reader") or {}).get("reader_version"),
        # The fingerprint first: the files are the identity, the commit is the history behind it.
        "reader_stamp": (model.get("reader") or {}).get("reader_stamp"),
        "reader_stamp_source": (model.get("reader") or {}).get("reader_stamp_source"),
        "reader_commit": (model.get("reader") or {}).get("reader_commit"),
        "reader_commit_source": (model.get("reader") or {}).get("reader_commit_source"),
        # What the read covered, and how much of the ink is annotation rather than building. The
        # reader states both; left under `meta` they were fields the shell never saw, and a number
        # the page cannot read is a number the page does not have. 25 December: `complete` and
        # `not_in_a_body` were removed from the root by the reader and nothing said so.
        "geometry_coverage": (model.get("coverage_verdict") or {}).get("geometry_coverage"),
        "annotation_share": (model.get("coverage_verdict") or {}).get("annotation_share"),
        # The two shapes that live under `meta`, promoted to the root together: `layouts` and
        # `sheets` are siblings in `meta`, and promoting one of them alone is how the shell read
        # the root, found no `sheets`, and drew a page with no paper while the reader was holding
        # four sheets. If you add one of these here, add the other. `meta` stays the source; what
        # is here is a copy of it, and `model.meta.sheets` is the same object.
        # DEPRECATED 2026-12-25 as a way to reach a sheet's windows: each sheet carries its own in
        # `sheets[].views`, with the scale every window shows. This line stays while the shell
        # still reads it, and goes when it reads `sheets`.
        "layouts": (model.get("meta") or {}).get("layouts") or [],
        "sheets": (model.get("meta") or {}).get("sheets"),
        # DEPRECATED 2026-12-25: the old per-sheet shape, kept only until the shell reads
        # `sheets`. Read payload["sheets"] (or model.meta.sheets) instead: this row set is
        # counted from the drawn items and carries no paper, no window and no scale witness.
        "sheet_index": _with_empty_attribs(_sheet_index(model, draw_items(drawing, model), drawing,
                                                        (model.get("meta") or {}).get("sheets")),
                                           drawing),
        "draw": draw_items(drawing, model),
        # The same annotation the sheet needs, in one list a page can draw without walking the
        # model: dimensions with their chains and their numbers, plus the fill. A dimension is
        # not a wall, a room or a column, so a page that draws only the plan's shapes draws a
        # sheet with no numbers on it.
        "annotation": annotation_items(model),
        "draw_count": len(drawing.prims),
        # A block reference is drawn by the primitives it expanded into, which are in the list
        # themselves; the reference is counted here so the two numbers can be reconciled.
        "draw_note": (f"{len(drawing.prims)} primitives read; the "
                      f"{sum(1 for p in drawing.prims if p.get('type') == 'insert')} block "
                      f"references among them are drawn by the primitives they expanded into"),
        "verify": check,
        "counts": counts,
        "unknown": [],
        "dropped": dropped,
        "layers": sorted(built.get("layers") or {}),
        "layer_roles": {name: state.get("role") for name, state in (built.get("layers") or {}).items()},
        # What the drawing holds on layers no rule names, said out loud. A layer is "not in the
        # rules" when no pattern in the classifier matches its name: in a drawing that names
        # layers by material (a_bu_masonry_s is brickwork, and brickwork is a wall) that is most
        # of it, and a person reading the sheet cannot tell which parts of it became walls and
        # which are only ink. These primitives are drawn - nothing is removed - but they are not
        # elements, and the count is the difference between the drawing and the model.
        "unclassified": _unclassified(drawing, built),
        "ledger": built.get("ledger"),
        "notes": notes,
        # The Core page draws from the model, so the sheet SVG is opt-in: it is ~1 MB for a
        # 13k-primitive drawing and paying that on every read is latency the page feels.
        "plan_svg": plan_svg(model, drawing) if include_svg else None,
        "read_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    # The unit, in one object the page can draw without a second call: what the file said, what
    # was applied, how far the drawing reaches in its own units, and what that size is under each
    # reading. A file that declares nothing gets a size that is measured and a rule that says so -
    # the number on screen must never read as if the file had stated it.
    detail = dict(model.get("units_detail") or {})
    # The primitives are already in millimetres - the reader scaled them - so a number taken
    # from them is millimetres and says so. `extent_units` is the drawing's own measure, in the
    # units the file is in, which is what the page prints: "it measures 58.7 units across,
    # 0.0587 m read as millimetres and 58.7 m read as metres". Dividing by the scale is what
    # turns the measured millimetres back into the file's own units; without it the same number
    # was printed as both 58700 units and 58700 m.
    extent_mm = _extent_of(answer.get("draw") or [])
    scale = float(detail.get("applied_mm") or 1.0) or 1.0
    if extent_mm > 0.0:
        extent = extent_mm / scale
        detail["extent_units"] = round(extent, 4)
        detail["scale_to_mm"] = scale
        detail["extent_mm"] = round(extent_mm, 4)
        detail["size_as_millimetres_m"] = round(extent / 1000.0, 4)
        detail["size_as_metres_m"] = round(extent, 4)
    unit_name = str(answer.get("units") or detail.get("length") or "")
    detail["declared"] = str(detail.get("source") or "") == "declared"
    # The sentence carries the numbers it used, not only its conclusion: a rule stated without
    # its evidence is the thing a person cannot check. The page prints its own sentence from the
    # same fields; this one is what a log or a report has when only the rule is kept.
    if detail["declared"]:
        detail["rule"] = f"declared as {unit_name}"
    elif detail.get("basis"):
        # The rule that decided it, in the file's own numbers: a scale a person cannot check is
        # a scale they have to take on trust, and this one is checkable in a sentence.
        detail["rule"] = (f"one unit is {float(detail.get('scale_to_mm') or 1.0):g} mm - "
                          f"{detail['basis']}")
    else:
        detail["rule"] = (
            f"read as {unit_name} from the walls: {detail.get('extent_units')} units across, "
            f"{detail.get('size_as_millimetres_m')} m read as millimetres or "
            f"{detail.get('size_as_metres_m')} m read as metres")
    model["units_detail"] = detail
    answer["units_detail"] = detail
    # The page reads `unit_rule` (shell-slint/src/lib.rs, the block that prints "declared" and
    # the scale). The tool route has always published that name; this route published
    # `units_detail` only, so the page asked for a key nothing set and fell back to millimetres
    # on a drawing that had been read as metres - 58.5 units printed as 58.5 mm. One object,
    # both names, so the page and the tool cannot disagree about what a unit is.
    model["unit_rule"] = detail
    answer["unit_rule"] = detail
    _cache_put(named, wall_height, include_svg, answer)
    progress.publish(request, "model", count=counts.get("walls", 0),
                     note="the model is ready and the page is being given it")
    return answer

# A drawing is read once. The second open of the same file is the same answer, and re-reading
# a 85 MB IFC to get it costs five seconds of a person's day every time they look at it. The
# key is the file itself - path, size, modification time - so a changed drawing is read again
# and a changed answer is never served.
_CACHE_DIR = Path(tempfile.gettempdir()) / "continuum-geometry-cache"


_READER_STAMP: str | None = None


def _reader_stamp() -> str:
    """A hash of the reader's own source, so an answer drawn by older code is never served.

    The first version of this keyed on the files' mtimes. mtime is the wrong key: a build that
    unpacks its files with the same timestamps in two different releases gives two different
    readers the same stamp, the key collides, and the older reader answers for the newer one.
    The code comment below records that incident once already (13,270 primitives from the cache
    against 13,286 from the code). The content is what changed, so the content is hashed, and a
    reader that changes by one line can never be served from a cache written before it.
    """
    global _READER_STAMP
    if _READER_STAMP:
        return _READER_STAMP
    import hashlib

    here = Path(__file__).resolve()
    folder = here.parent / "reader"
    # The reader's own files are hashed by one function, shared with the identity the payload
    # reports: two hashes of the same files, built differently, is two answers to one question.
    from .reader.model import _reader_fingerprint

    # The DXF/DWG decode lives beside the reader, not in it: a cache keyed on the reader alone
    # served answers decoded by the older decoder. This file transforms the model after the read,
    # so its own content belongs in the key too.
    decoder = folder.parent / "programs" / "unified" / "dxf_reader.py"
    digest = hashlib.sha256()
    digest.update((_reader_fingerprint(folder) or "").encode("utf-8"))
    for file in [here, decoder]:
        try:
            digest.update(file.name.encode("utf-8"))
            digest.update(file.read_bytes())
        except OSError:
            continue
    _READER_STAMP = digest.hexdigest()
    return _READER_STAMP


def _cache_key(path: str, wall_height: float, include_svg: bool) -> str:
    import hashlib

    stat = Path(path).stat()
    # The commit is in the key with the content stamp: the stamp says the code did not change, and
    # the commit says which code is being named. Without it a cached answer reported the commit
    # that was HEAD when it was built, which is not the commit whose files produced it.
    from .reader.model import _reader_identity

    raw = (f"{Path(path).resolve()}|{stat.st_size}|{int(stat.st_mtime)}|{wall_height}|"
           f"{include_svg}|{_reader_stamp()}|{_reader_identity().get('reader_commit')}")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _cache_get(path: str, wall_height: float, include_svg: bool) -> dict | None:
    try:
        key = _cache_key(path, wall_height, include_svg)
    except OSError:
        return None
    file = _CACHE_DIR / f"{key}.json"
    if not file.exists():
        return None
    try:
        answer = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    answer["cached"] = True
    return answer


def _extent_of(items) -> float:
    """How many file units the drawing is across: the longest side of every point it holds.

    The number the page says out loud when a file does not declare its units - "it measures N
    units across, so it was read as metres" - has to come from the drawing itself. Every point a
    drawn item carries is collected here (a wall's two ends, a polyline's vertices, a column's
    corners), and the largest span on either axis is the extent. Nothing is assumed about the
    item's shape: an item with no points contributes nothing rather than a zero that would drag
    the box to the origin.
    """
    xs, ys = [], []

    def take(point):
        if isinstance(point, (list, tuple)) and len(point) >= 2:
            try:
                xs.append(float(point[0]))
                ys.append(float(point[1]))
            except (TypeError, ValueError):
                return

    for item in items or []:
        if not isinstance(item, dict):
            continue
        for key in ("start", "end", "center", "centre", "point", "position"):
            take(item.get(key))
        # The drawn item's own geometry: `p` is the point list every kind uses (a line's two
        # ends, a polyline's vertices, a solid's corners), whatever the item is called.
        for key in ("p", "points", "vertices", "corners", "polygon"):
            value = item.get(key) or []
            if isinstance(value, (list, tuple)) and len(value) >= 2 and \
                    isinstance(value[0], (int, float)):
                take(value)
                continue
            for point in value:
                take(point)
        for key in ("x", "y"):
            value = item.get(key)
            if isinstance(value, (int, float)):
                (xs if key == "x" else ys).append(float(value))
    if len(xs) < 2 or len(ys) < 2:
        return 0.0
    return max(max(xs) - min(xs), max(ys) - min(ys))


def _drop_far_walls(model: dict) -> dict:
    """Lines parked far from the plan are not part of it; drop them, and say how many.

    A real drawing often carries a wall-type detail or a legend drawn off to one side, on the
    same layer as the plan. Read as walls, two such lines 1.8 km away stretch the model's
    footprint to 1.8 km, and everything that fits the model to the view then fits 1.8 km: the
    plan itself becomes a sliver and the storey height, which is real, cannot be seen. So a
    handful of walls that sit far outside the bulk of the drawing are left out of the model,
    with the count kept so the read is still honest about what it saw.

    The rule is deliberately timid: it acts only when the far group is a handful (under 5% of
    the walls), so a drawing that genuinely holds two buildings is left as it is.
    """
    walls = model.get("walls") or []
    if len(walls) < 20:
        return {"count": 0}
    cx = [(w["start"][0] + w["end"][0]) * 0.5 for w in walls]
    cy = [(w["start"][1] + w["end"][1]) * 0.5 for w in walls]
    mx, my = statistics.median(cx), statistics.median(cy)
    reach = sorted(math.hypot(x - mx, y - my) for x, y in zip(cx, cy))
    p95 = reach[min(len(reach) - 1, int(len(reach) * 0.95))]
    limit = max(50_000.0, p95 * 4.0)
    keep, far = [], []
    for w in walls:
        near = min(
            math.hypot(w["start"][0] - mx, w["start"][1] - my),
            math.hypot(w["end"][0] - mx, w["end"][1] - my),
        )
        (far if near > limit else keep).append(w)
    if not far or len(far) > len(walls) // 20:
        return {"count": 0}
    kept = {w.get("id") for w in keep}
    model["walls"] = keep
    if model.get("openings"):
        model["openings"] = [o for o in model["openings"] if o.get("host") in kept]
    # The by-layer tally is what the page reads out loud; it counts the walls the model has,
    # not the lines the file held, so the numbers on screen add up to the model beside them.
    layers = model.get("wall_layers")
    if isinstance(layers, dict):
        for w in far:
            name = w.get("layer") or ""
            if name in layers:
                layers[name] = max(0, layers[name] - 1)
    return {
        "count": len(far),
        "limit_mm": round(limit, 1),
        "why": "walls that sit far outside the plan are not part of it",
    }


def _cache_put(path: str, wall_height: float, include_svg: bool, answer: dict) -> None:
    try:
        key = _cache_key(path, wall_height, include_svg)
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        stored = {k: v for k, v in answer.items() if k != "plan_svg" or include_svg}
        (_CACHE_DIR / f"{key}.json").write_text(json.dumps(stored), encoding="utf-8")
    except (OSError, TypeError, ValueError):
        pass


def _route_of(path: str) -> str:
    """Which reading produced this answer: dxf, dwg through LibreDWG, ifc, rvt or pdf.

    The word for a DWG is `libre`, the same word `drawing/dwg_route.py` answers with, because
    it is the same reader: LibreDWG, whether it arrives as dwgread's JSON or as the DXF its
    dwg2dxf writes. The page said "dwg via dwg2dxf" while the tool said "libre" for one file
    read once, and the build's chain - which asks the page for the route the tool reported -
    stopped at that difference. A route name is a fact about the reader, not about the tool.
    """
    suffix = Path(path).suffix.lower().lstrip(".")
    return {"dxf": "dxf", "dwg": "libre", "ifc": "ifc via IfcOpenShell",
            "rvt": "revit preview only", "pdf": "pdf vector"}.get(suffix, suffix or "unknown")

# What each layer role is called on the sheet, in the vocabulary the page draws by.
_DRAW_KIND = {
    "wall": "wall_face", "door": "opening_symbol", "window": "opening_symbol",
    "aluminium": "facade", "glass": "facade", "fill": "floor_covering",
    "dimension": "dimension", "text": "text", "axis": "axis", "hatch": "hatch",
    "column": "wall_face", "stair": "other", "steel": "other", "stone": "other",
    "insulation": "other", "facing": "other", "detail": "other", "legend": "other",
    "reference": "other", "frame": "other", "space": "other",
}


def _with_empty_attribs(rows, drawing) -> list[dict]:
    """How many attribute fields on each sheet the drawing left blank.

    A blank attribute draws nothing, so it is not a draw item; but it is an entity the sheet
    carries, and a title block with three empty fields is a fact about the drawing. Counting it
    here keeps the drawing honest without putting empty text on the page.
    """
    counts = {}
    for prim in getattr(drawing, "prims", ()):
        if not prim.get("attrib_tag"):
            continue
        if (prim.get("text") or "").strip():
            continue
        key = prim.get("layout") or ""
        counts[key] = counts.get(key, 0) + 1
    for row in rows:
        row["empty_attribs"] = counts.get(row.get("name") if row.get("name") != "(no sheet)" else "", 0)
    return rows


def _unclassified(drawing, built) -> dict:
    """Layers no classification rule names, with how much of the drawing sits on them.

    Named, not counted alone: "41 layers not in the rules" is a number nobody can act on, and
    "a_bu_masonry_s, 62 primitives" is a layer a person can look at and say what it should be.
    """
    roles = {name: state.get("role") for name, state in (built.get("layers") or {}).items()}
    per_layer: dict[str, int] = {}
    for prim in getattr(drawing, "prims", ()):
        name = prim.get("layer") or ""
        if roles.get(name) in (None, "", "other"):
            per_layer[name] = per_layer.get(name, 0) + 1
    ordered = sorted(per_layer.items(), key=lambda kv: (-kv[1], kv[0]))
    return {"layers": [name for name, _ in ordered],
            "prims": sum(per_layer.values()),
            "per_layer": {name: n for name, n in ordered}}


def _sheet_index(model, items, drawing=None, sheets=None) -> list[dict]:
    """Every sheet the drawing declares, with what it carries, and the sheetless remainder.

    The sheet's own numbers come from `sheets`, by layout name, and not from the layout record:
    on 25 December a row carried the layout's paper size while the page drew the sheet from
    `sheets`, so one sheet had two boxes - the frame's and the element's - twenty-eight
    millimetres apart. A row that draws a boundary must carry the box the boundary is.
    """
    counts = {}
    for item in items:
        if item.get("sp") != "paper":
            continue
        key = item.get("layout") or ""
        counts[key] = counts.get(key, 0) + 1
    # What is on each sheet as primitives, against what the sheet draws. The difference is
    # named by reason, because a sheet that reports 485 items over 589 primitives and cannot
    # say which 104 are missing is a number nobody can check.
    prims_by_layout, not_drawn = {}, {}
    if drawing is not None:
        for prim in getattr(drawing, "prims", ()):
            name = prim.get("layout") or ""
            if not name and prim.get("space") != "paper":
                # The (no sheet) row is about paper space that found no layout. Model space
                # has no layout either, and counting it there put 20,601 primitives beside a
                # sheet that holds 29 items.
                continue
            prims_by_layout[name] = prims_by_layout.get(name, 0) + 1
            reason = None
            if prim.get("type") == "text" and not (prim.get("text") or "").strip():
                reason = "empty_text"
            elif prim.get("type") == "insert":
                reason = "insert_container"
            elif prim.get("type") == "viewport":
                reason = "viewport"
            if reason:
                bucket = not_drawn.setdefault(name, {})
                bucket[reason] = bucket.get(reason, 0) + 1
    rows = []
    paper_total = sum(1 for item in items if item.get("sp") == "paper")
    model_total = len(items) - paper_total
    by_layout = {sheet.get("layout"): sheet
                 for sheet in ((sheets or {}).get("sheets") or []) if sheet.get("layout")}
    for layout in (model.get("meta") or {}).get("layouts") or []:
        name = layout.get("name") or ""
        sheet = by_layout.get(name) or {}
        row = {"name": name, "items": counts.get(name, 0),
               # The sheet's paper, measured from its own frame and crosses: the number the page
               # draws. The layout record's own numbers are kept beside it under their own names,
               # because they answer a different question and the two were read as one.
               "paper_width_mm": sheet.get("paper_width_mm"),
               "paper_height_mm": sheet.get("paper_height_mm"),
               "paper": sheet.get("paper"),
               "paper_orientation": sheet.get("paper_orientation"),
               "frame_box_mm": sheet.get("frame_box_mm"),
               "scale": sheet.get("scale"),
               "scales": sheet.get("scales"),
               "layout_paper_width_mm": layout.get("paper_width_mm"),
               "layout_paper_height_mm": layout.get("paper_height_mm"),
               "viewports": len(layout.get("viewports") or [])}
        if drawing is not None:
            row["prims"] = prims_by_layout.get(name, 0)
            row["not_drawn"] = not_drawn.get(name, {})
            row["drawn_plus_not_drawn"] = (row["items"]
                                           + sum(row["not_drawn"].values()))
        if not row["items"]:
            # A declared layout with nothing on it is a fact, and a bare 0 does not say
            # whether the sheet is empty or the reader could not find its content. This one
            # says what was looked at: the layout's block record, and the paper space there.
            row["empty_reason"] = (
                f"declared and empty: {paper_total} paper-space items in the file and none on "
                f"this layout's block record ({layout.get('block') or 'none'}); "
                f"{model_total} model-space primitives are on the drawing, not on a sheet")
        rows.append(row)
    if counts.get(""):
        # The file writes these on paper space itself and gives them no layout. Naming them
        # after the nearest sheet would be inventing a name the drawing does not have - and a
        # coordinate cannot decide it either, because every layout's paper space shares one
        # coordinate system. So they are counted here, with the reason and what they are.
        layers = {}
        for item in items:
            if item.get("sp") == "paper" and not item.get("layout"):
                layers[item.get("l") or ""] = layers.get(item.get("l") or "", 0) + 1
        rows.append({"name": "(no sheet)", "items": counts[""], "paper_width_mm": None,
                     "paper_height_mm": None, "viewports": 0,
                     "prims": prims_by_layout.get("", 0),
                     "not_drawn": not_drawn.get("", {}),
                     "reason": ("paper space with no layout code (410) on the entity, and "
                                "neither the entity's owner chain nor the insert that placed it "
                                "reaches a layout's block record; the sheets share one paper "
                                "space, so a coordinate cannot say which sheet it is"),
                     "layers": dict(sorted(layers.items(), key=lambda kv: -kv[1])[:5])})
    return rows


def annotation_items(model) -> list[dict]:
    """What a sheet carries besides the plan: dimensions with their chains, and the fill."""
    out = []
    chains = {chain["id"]: chain for chain in (model.get("dimension_chains") or [])}
    for dimension in model.get("dimensions") or []:
        chain = chains.get(dimension.get("chain") or "", {})
        number = (dimension.get("text") or "").strip()
        if number in ("", "<>") and dimension.get("measured_mm"):
            number = f"{dimension['measured_mm']:.0f}"
        out.append({
            "k": "dimension",
            "id": dimension.get("id"),
            "chain": dimension.get("chain"),
            "position": dimension.get("position"),
            "p": [dimension.get("start"), dimension.get("end")],
            "s": number,
            "measured_mm": dimension.get("measured_mm"),
            "stated_mm": dimension.get("stated_mm"),
            "stated_mismatch": dimension.get("stated_mismatch"),
            "layer": dimension.get("layer"),
            "chain_segments": chain.get("segments"),
            "chain_total_mm": chain.get("measured_total_mm"),
        })
    for wall in model.get("walls") or []:
        if wall.get("hatched"):
            out.append({"k": "hatch", "id": wall.get("id"),
                        "p": [wall.get("start"), wall.get("end")],
                        "prims": wall.get("hatch_prims") or [], "layer": wall.get("layer")})
    return out


def draw_items(drawing, model=None) -> list[dict]:
    """Every primitive the reader read, as something a page can draw.

    The model carries the elements the reader recognised - walls, openings, columns. A sheet
    also holds the things that are not elements: axis lines, dimensions, hatching, notes. A
    page that draws only the elements shows an empty screen for a drawing of axes, and a
    thinner drawing than the paper for everything else. This is the drawing itself, in the
    smallest shape that still says what each piece is: kind, colour, weight, layer, geometry.
    """
    from .reader.render import aci_to_rgb

    # Which element each primitive belongs to, so a page can select a line on the sheet and get
    # back the wall, opening, column, stair or dimension it is part of.
    element_of = {}
    for key in ("walls", "plates", "openings", "columns", "stairs", "legend_items",
                "dimensions", "curved_walls"):
        for element in (model or {}).get(key) or ():
            for prim_id in element.get("prims") or ():
                if prim_id:
                    element_of[prim_id] = element.get("id")
    items = []
    # A dimension's block already draws its dimension line and its number. The record is what
    # carries the measurement, and emitting its line and number on top of the block's would draw
    # every dimension twice: the same line, and the same digits in the same place. What the
    # drawing already draws is kept, and the record only fills in what is missing.
    drawn_segments = []
    drawn_text_points = []
    for prim in getattr(drawing, "prims", ()):
        kind_of = prim.get("type")
        if kind_of in ("line", "poly"):
            pts = prim.get("pts") or ()
            if len(pts) >= 2:
                drawn_segments.append((pts[0], pts[-1]))
        elif kind_of == "text":
            pts = prim.get("pts") or ()
            if pts:
                drawn_text_points.append(pts[0])

    def _line_already_drawn(start, end, tol=2.0):
        for first, second in drawn_segments:
            if (abs(first[0] - start[0]) <= tol and abs(first[1] - start[1]) <= tol
                    and abs(second[0] - end[0]) <= tol and abs(second[1] - end[1]) <= tol):
                return True
            if (abs(first[0] - end[0]) <= tol and abs(first[1] - end[1]) <= tol
                    and abs(second[0] - start[0]) <= tol and abs(second[1] - start[1]) <= tol):
                return True
        return False

    def _text_already_drawn(point, tol=150.0):
        for other in drawn_text_points:
            if abs(other[0] - point[0]) <= tol and abs(other[1] - point[1]) <= tol:
                return True
        return False

    for prim in getattr(drawing, "prims", ()):
        state = (drawing.layers or {}).get(prim.get("layer"), {})
        role = state.get("role")
        kind = _DRAW_KIND.get(role or "", "other")
        if prim.get("type") == "text":
            kind = "text"
        elif prim.get("type") == "hatch_line":
            # A fill's pattern line. It was read - 5,001 of them on one drawing - and then never
            # turned into an item, so a section of concrete came out as an empty outline: the
            # material was in the file and not on the page. A hatch is not the wall it fills:
            # it is drawn under it, which is what the rank is for.
            kind = "hatch"
        elif prim.get("fill") and kind == "other":
            kind = "hatch"
        colour = aci_to_rgb(state.get("color", 7))
        weight = state.get("lineweight", -3)
        weight = float(weight) / 100.0 if isinstance(weight, int) and weight > 0 else 0.0
        pts = prim.get("pts") or []
        stated_space = prim.get("space")
        space, space_source = ((stated_space, "read") if isinstance(stated_space, str)
                               else ("model", "default"))
        if prim.get("type") in ("line", "poly", "hatch_line") and len(pts) >= 2:
            items.append({"k": kind, "sp": space, "space_source": space_source,
                          "eid": element_of.get(prim.get("id")),
                          # The primitive this item was drawn from. Without it a sheet's item count
                          # is a number nothing can point at: 485 items against 589 primitives on
                          # the layout, and no way to say which 104 are missing.
                          "pid": prim.get("id"), "src": prim.get("type"),
                          "lay": prim.get("layer") or "",
                          "layout": prim.get("layout") or "",
                          # A polyline is a polyline whether or not it closes: an axis line
                          # drawn as an open polyline was counted as a line, so the sheet's
                          # polylines read 65 where the drawing has 132.
                          "t": "poly" if prim.get("type") == "poly" else "line",
                          "c": colour, "w": round(weight, 2), "l": prim.get("layer") or "",
                          "p": [[round(x, 1), round(y, 1)] for x, y in pts]})
            # DXF stores closure as a flag, not by repeating the first vertex. Preserve it
            # without inventing a value for a backend that did not state it.
            if prim.get("type") == "poly" and isinstance(prim.get("closed"), bool):
                items[-1]["closed"] = prim["closed"]
        elif prim.get("type") == "circle" and prim.get("center"):
            cx, cy = prim["center"]
            items.append({"k": kind, "sp": space, "space_source": space_source,
                          "eid": element_of.get(prim.get("id")),
                          # The primitive this item was drawn from. Without it a sheet's item count
                          # is a number nothing can point at: 485 items against 589 primitives on
                          # the layout, and no way to say which 104 are missing.
                          "pid": prim.get("id"), "src": prim.get("type"),
                          "lay": prim.get("layer") or "",
                          "layout": prim.get("layout") or "", "t": "circle",
                          "c": colour, "w": round(weight, 2),
                          "l": prim.get("layer") or "",
                          "p": [[round(cx, 1), round(cy, 1), round(prim.get("r") or 0.0, 1)]]})
        elif prim.get("type") == "dimension":
            # A dimension is a line and a number, and it was neither: the block that draws it
            # was walked, the record that measures it was dropped, and this function only ever
            # emitted line, poly, circle and text. A sheet of dimensions drew none of them.
            pts = prim.get("pts") or []
            if len(pts) < 2:
                continue
            start, end = pts[0], pts[-1]
            number = (prim.get("text") or "").strip()
            # "<>" is the drawing saying "put the measured value here"; it is a placeholder, not
            # a dimension anybody can read.
            if number in ("", "<>") and prim.get("measure"):
                number = f"{(prim.get('measure') or 0.0):.0f}"
            if not _line_already_drawn(start, end):
                entry = {"k": "dimension", "sp": space, "space_source": space_source,
                         "eid": element_of.get(prim.get("id")),
                          # The primitive this item was drawn from. Without it a sheet's item count
                          # is a number nothing can point at: 485 items against 589 primitives on
                          # the layout, and no way to say which 104 are missing.
                          "pid": prim.get("id"), "src": prim.get("type"),
                         "lay": prim.get("layer") or "",
                         "layout": prim.get("layout") or "",
                         "t": "line", "c": colour, "w": round(weight, 2),
                         "l": prim.get("layer") or "",
                         "p": [[round(start[0], 1), round(start[1], 1)],
                               [round(end[0], 1), round(end[1], 1)]]}
                if number:
                    # The block that draws a dimension already draws its number, in its own
                    # place: the number travels with the line as its text rather than as a
                    # second item that would put the same digits on the sheet twice.
                    entry["s"] = number[:200]
                items.append(entry)
        elif prim.get("type") == "text":
            text = (prim.get("text") or "").strip()
            # A TEXT with no value is not an item: it draws nothing and it says nothing. An
            # ATTRIB with no value is a field the drawing left blank - the entity is on the
            # sheet and is counted as the text it is, with empty = true so a page skips it.
            if not text:
                continue
            at = pts[0] if pts else (0.0, 0.0)
            items.append({"k": "text", "sp": space, "space_source": space_source,
                          "eid": element_of.get(prim.get("id")),
                          # The primitive this item was drawn from. Without it a sheet's item count
                          # is a number nothing can point at: 485 items against 589 primitives on
                          # the layout, and no way to say which 104 are missing.
                          "pid": prim.get("id"), "src": prim.get("type"),
                          "lay": prim.get("layer") or "",
                          "layout": prim.get("layout") or "", "t": "text",
                          "c": colour, "w": round(weight, 2),
                          "l": prim.get("layer") or "",
                          "p": [[round(at[0], 1), round(at[1], 1), round(prim.get("height") or 0.0, 1),
                                 round(prim.get("rotation") or 0.0, 1)]],
                          "s": text[:200], "empty": not text})
    return items
