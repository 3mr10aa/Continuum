"""GET /v1/geometry: one drawing on this machine -> the canonical model the Core page draws.

This is the route the shell's Core page calls, and it is the only place a drawing
file becomes a model. It adds no reader of its own: it drives the Autodesk
program's own offline DXF reader (`programs/autodesk/tools/dxf.py`) and its own
recognition and verification (`programs/autodesk/tools/model.py`), so the page
and the MCP tools see the same model from the same code.

What it refuses, and why the refusal is the point:

* `.dwg` is converted here, on this machine, by dwg2dxf (LibreDWG), and the converted
  copy is read down the same DXF path. A converter that is not installed is named as
  the reason, with the file it left unread: a missing converter is never answered with
  an empty model, and the drawing he opened is only ever read, never written to.
* `.ifc` has no reader at all. IFC is read through APS Model Derivative, cloud.
* A file with no walls and no columns is not an empty model: it is a refusal
  that names the layers that were there, so the next question is answerable.
"""
from __future__ import annotations

import math
import os
import re
import shutil
import statistics
import subprocess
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


# The formats that are real, and what stands between this machine and them.
CLOUD_ONLY = {
    ".ifc": (
        "ifc_needs_cloud",
        "An IFC is not read on this machine: this build has no IFC reader. "
        "IFC is read through Autodesk Model Derivative (an APS token and a network).",
    ),
    ".rvt": (
        "rvt_needs_product",
        "A Revit model is not read on this machine: the native Revit reader has never run "
        "inside Revit and is marked NOT VERIFIED. It needs Revit installed.",
    ),
    ".dgn": (
        "no_reader",
        "A DGN is not read on this machine: this build has no reader for it.",
    ),
}


# The reader's own patterns, mirrored here so "recognised" means the same thing in
# both places. They are copied rather than imported because they are the program's
# internals, and a definition of "unknown" must not drift with them silently.
WALL_LAYER = re.compile(r"wall|جدار|حائط|حوائط|A-WALL|مباني", re.I)
COL_LAYER = re.compile(r"col|عمود|أعمدة|اعمدة|S-COLS", re.I)
DOOR_BLK = re.compile(r"door|باب|DR", re.I)
WIN_BLK = re.compile(r"win|شباك|نافذة|WD", re.I)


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


def _drop_far_walls(model: dict) -> dict:
    """Lines parked far from the plan are not part of it; drop them, and say how many.

    A real drawing often carries a wall-type detail or a legend drawn off to one side,
    on the same layer as the plan. Read as walls, two such lines 1.8 km away stretch the
    model's footprint to 1.8 km, and everything that fits the model to the view then fits
    1.8 km: the plan itself becomes a sliver and the storey height, which is real, cannot
    be seen. So a handful of walls that sit far outside the bulk of the drawing are left
    out of the model, with the count kept so the read is still honest about what it saw.

    The rule is deliberately timid: it acts only when the far group is a handful (under
    5% of the walls), so a drawing that genuinely holds two buildings is left as it is.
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
    # One wall outside the rest is not a stray line: it is a site boundary, a fence, a wall of
    # a shed. It is kept, whatever it costs the view, because deleting one real wall is worse
    # than a model that is hard to frame. A handful - two or more, still under 5% of the
    # drawing - is a legend or a detail parked off to one side, and those are the ones left out.
    if len(far) < 2 or len(far) > len(walls) // 20:
        return {"count": 0}
    kept = {w.get("id") for w in keep}
    dropped = {w.get("id") for w in walls} - kept
    model["walls"] = keep
    if model.get("openings"):
        # An opening whose host is None is not a wrong opening: it is one the recogniser could
        # not tie to a particular wall, and the page still has to show the building's doors and
        # windows. Only an opening whose wall was just dropped loses its place, so only those
        # go - filtering by `host in kept` deleted every unanchored opening with the walls it
        # had nothing to do with (26-3: 292 -> 0, a building with no doors or windows).
        model["openings"] = [o for o in model["openings"] if o.get("host") not in dropped]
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


def _counts(model: dict) -> dict:
    return {
        key: len(model.get(key) or [])
        for key in ("levels", "walls", "openings", "columns", "beams", "stairs", "foundations", "rooms")
    }


def _dwg_to_dxf(file: Path) -> tuple[Path, Path]:
    """A DWG -> (a DXF in a scratch folder of our own, that folder). Raises GeometryRefused.

    The converter is looked up the way the hand-over contract says: DWG2DXF in the environment
    first, then dwg2dxf on PATH. Nothing is installed from here and nothing is guessed. The
    converted copy goes into a fresh temp folder, never beside the original: the drawing he
    opened is only ever read, and the caller removes the folder when the read is done, on
    every path including the failures.
    """
    from .converters import converter_path
    tool = converter_path("dwg2dxf", "DWG2DXF")
    if not tool:
        # One sentence for this failure, shared with the reader in drawing/dwg_route.py: the
        # file named, and the distinction between an empty drawing and a missing converter.
        raise GeometryRefused(
            "dwg_no_converter",
            f"dwg2dxf is not available, so {file.name} was not read. "
            "The drawing is not empty; the converter is missing.",
        )
    out_dir = Path(tempfile.mkdtemp(prefix="continuum-dwg-"))
    out = out_dir / (file.stem + ".dxf")
    try:
        done = subprocess.run([tool, "-o", str(out), str(file)], capture_output=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        shutil.rmtree(out_dir, ignore_errors=True)
        raise GeometryRefused(
            "dwg_convert_failed",
            f"dwg2dxf could not run, so {file.name} was not read. "
            f"The drawing is not empty; the conversion failed ({exc}).",
        )
    if done.returncode != 0 or not out.exists():
        said = (done.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        shutil.rmtree(out_dir, ignore_errors=True)
        raise GeometryRefused(
            "dwg_convert_failed",
            f"dwg2dxf ran and failed, so {file.name} was not read. The drawing is not empty; "
            "the conversion failed ("
            + (said[-1] if said else f"dwg2dxf exited {done.returncode}")
            + ").",
        )
    return out, out_dir


def read_drawing(path: str, wall_height: float = 3000.0) -> dict:
    """A drawing's path -> {model, verify, counts, layers}. Raises GeometryRefused."""
    named = (path or "").strip()
    if not named:
        raise GeometryRefused("no_path", "no drawing was named: call /v1/geometry?path=<file>")
    file = Path(named)
    if not file.exists():
        raise GeometryRefused("not_found", f"there is no file at {named}")
    if not file.is_file():
        raise GeometryRefused("not_a_file", f"{named} is not a file")

    suffix = file.suffix.lower()
    source = file
    route = "dxf"
    scratch = None
    if suffix == ".dwg":
        # A DWG used to be refused here with "save it as DXF to open it here" - the app asking
        # the person to do the conversion it should do. It converts internally now, through
        # dwg2dxf, and the converted copy goes down the same DXF path below. Only a converter
        # that is genuinely absent, a converter that fails, or a read that finds no geometry is
        # allowed to surface, and each of those names the file and says it was not read.
        file, scratch = _dwg_to_dxf(source)
        route = "libre"
        suffix = ".dxf"
    try:
        if suffix in CLOUD_ONLY:
            code, message = CLOUD_ONLY[suffix]
            raise GeometryRefused(code, message)
        if suffix != ".dxf":
            raise GeometryRefused(
                "unsupported_format",
                f"this reads .dxf; {suffix or 'the path has no suffix'} was given",
            )
        return _model_from_dxf(file, wall_height, source, route)
    finally:
        # The scratch copy exists only for this read. Every path leaves it removed, and the
        # original was never opened for writing at all.
        if scratch is not None:
            shutil.rmtree(scratch, ignore_errors=True)


def _annotation_counts(entities: list[dict], file: Path) -> tuple[dict, dict]:
    """The annotation this read carries, counted from the entities it produced.

    The reader reads DIMENSION, HATCH, LEADER, SOLID and POINT now - it hands them to the
    unified reader instead of skipping them - so the counts come from the same pass as the
    model, not from a second reader over the same file. A hatch inside a block that is
    inserted three times is drawn three times; the file's own record count is kept beside it
    because the two numbers answer different questions.
    """
    kinds = {"DIMENSION": "dimension", "HATCH": "hatch", "LEADER": "leader",
             "SOLID": "solid", "POINT": "point"}
    counts = {name: 0 for name in kinds.values()}
    for entity in entities:
        name = kinds.get(str(entity.get("type") or ""))
        if name:
            counts[name] += 1
    records = _record_counts(file)
    counts["hatch_records"] = records.get("HATCH", 0)
    # What is still unread: a record type the file holds that produced no entity at all. INSERT,
    # POLYLINE and their children are not on that list - they are expanded into the geometry they
    # place, which is reading them, not dropping them.
    produced = {str(e.get("type") or "") for e in entities}
    unread = {}
    for kind, count in records.items():
        if not count or kind in ("INSERT", "POLYLINE", "VERTEX", "SEQEND", "ATTRIB", "ENDBLK", "BLOCK"):
            continue
        if ("TEXT" if kind == "MTEXT" else kind) not in produced:
            unread[kind] = count
    return counts, unread


def _record_counts(file: Path) -> dict:
    """How many records of each type the ENTITIES section itself holds.

    One walk of the group-code pairs: a 0-code opens a record and the code after it is its
    type. Nothing is parsed - this counts what the file states, which is the number a person
    comparing with their CAD program will see there.
    """
    try:
        lines = file.read_text(errors="replace").splitlines()
    except OSError:
        return {}
    section, counts, i = None, {}, 0
    while i + 1 < len(lines):
        code, value = lines[i].strip(), lines[i + 1].strip()
        if code == "0" and value == "SECTION":
            section = lines[i + 3].strip() if i + 3 < len(lines) else None
        elif code == "0" and value == "ENDSEC":
            section = None
        elif code == "0" and section == "ENTITIES":
            counts[value] = counts.get(value, 0) + 1
        i += 2
    return counts


def _annotation_shapes(entities: list[dict]) -> list[dict]:
    """The annotation itself, as shapes the page can draw: points, and the dimension's number.

    The counts say how much there is; this is what it looks like. Only what the reader really
    produced is here - a record it could not read is not drawn and is named in `unread` instead,
    because an invented shape would be worse than a missing one.
    """
    shapes = []
    for entity in entities:
        kind = str(entity.get("type") or "")
        if kind not in ("DIMENSION", "HATCH", "LEADER", "SOLID"):
            continue
        points = []
        for p in entity.get("pts") or []:
            try:
                points.append([round(float(p[0]), 1), round(float(p[1]), 1)])
            except (TypeError, ValueError, IndexError):
                continue
        if len(points) < 2:
            continue
        shape = {"kind": kind.lower(), "pts": points,
                 # A hatch and a solid are closed outlines; a leader and a dimension are open.
                 "closed": kind in ("HATCH", "SOLID")}
        if kind == "DIMENSION":
            value = entity.get("measurement")
            # Not rounded: a measurement the file states as 1234.5 is 1234.5 on the page. The
            # page decides how to write it; the reader does not decide what it is.
            shape["measurement"] = float(value) if isinstance(value, (int, float)) else None
            # The text the drawing itself carries: a dimension can be written as something
            # other than its measurement, and when it is, that is what the page must show.
            said = entity.get("text")
            if isinstance(said, str) and said.strip():
                shape["text"] = said
        shapes.append(shape)
    return shapes


def _model_from_dxf(file: Path, wall_height: float, source: Path, route: str) -> dict:
    """A DXF on disk -> the canonical model. Raises GeometryRefused."""
    # The program's own reader, imported here so the engine and the MCP tools
    # cannot drift: one reader, one recognition, one verification.
    from .programs.autodesk.tools.dxf import read_dxf
    from .programs.autodesk.tools.model import recognize, verify

    try:
        read = read_dxf(str(file))
    except Exception as exc:  # a broken DXF is a refusal, not a 500
        raise GeometryRefused("read_failed", f"the DXF could not be read: {type(exc).__name__}: {exc}")
    entities = read.get("entities") or []
    # What the reader decided about this file's units, and whether the file said. It travels with
    # the model so the page can say "this drawing did not declare its units and was read as
    # millimetres" instead of handing over a number that looks measured and is a rule.
    units = read.get("units") or {}
    if not entities:
        raise GeometryRefused("no_entities", "the DXF carries no entities in its model space")

    model = recognize(entities, height=wall_height, blocks=read.get("blocks") or {})
    dropped = _drop_far_walls(model)
    counts = _counts(model)
    layers = sorted({str(e.get("layer") or "") for e in entities if e.get("layer")})
    if counts["walls"] == 0 and counts["columns"] == 0:
        raise GeometryRefused(
            "no_elements",
            "no walls and no columns were recognised in "
            f"{source.name}; its layers are: {', '.join(layers[:8]) or 'none named'}",
        )
    check = verify(model)
    annotations, unread = _annotation_counts(entities, file)
    unknown = definitions.apply(unknown_elements(entities))
    return {
        "ok": True,
        # The file he opened, not the scratch copy the converter made: that one is gone by the
        # time this returns.
        "path": str(source),
        "route": route,
        "name": source.stem,
        "schema": model.get("schema", SCHEMA),
        "units": model.get("units", "mm"),
        "model": model,
        "verify": check,
        "counts": counts,
        "unknown": unknown,
        # What the read left out and why. Zero on a drawing whose walls all belong to it.
        "dropped": dropped,
        # The annotation the model has no place for, counted by name, and what is still unread.
        "annotations": annotations,
        "annotation": _annotation_shapes(entities),
        "unread": unread,
        "unit_rule": units,
        # A plan carries no storey height: its walls are lines. The height they are given is
        # therefore a rule, not a measurement, and the page says so instead of letting a
        # number that looks measured stand for one. It travels with the model so the sentence
        # is written where the height is used, not guessed again on the screen.
        "wall_height": {
            "value": wall_height,
            "assumed": True,
            "why": "the drawing carries no storey height; its walls are plan lines",
        },
        "wall_layers": model.get("wall_layers", {}),
        "layers": layers,
        "read_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
