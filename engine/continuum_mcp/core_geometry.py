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
    ".dwg": (
        "dwg_needs_cloud",
        "A DWG is not read on this machine: this build has no local DWG reader. "
        "A DWG is read through Autodesk Design Automation (an APS token and a network) "
        "or through the Revit drawing server (Revit installed). Save it as DXF to open it here.",
    ),
    ".ifc": (
        "ifc_needs_cloud",
        "An IFC is not read on this machine: this build has no IFC reader. "
        "IFC is read through Autodesk Model Derivative (an APS token and a network).",
    ),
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
    if suffix in REVIT_SUFFIXES:
        return read_revit(file)
    if suffix in CLOUD_ONLY:
        code, message = CLOUD_ONLY[suffix]
        raise GeometryRefused(code, message)
    if suffix != ".dxf":
        raise GeometryRefused(
            "unsupported_format",
            f"this reads .dxf and .rvt; {suffix or 'the path has no suffix'} was given",
        )

    # The program's own reader, imported here so the engine and the MCP tools
    # cannot drift: one reader, one recognition, one verification.
    from .programs.autodesk.tools.dxf import read_dxf
    from .programs.autodesk.tools.model import recognize, verify

    try:
        read = read_dxf(str(file))
    except Exception as exc:  # a broken DXF is a refusal, not a 500
        raise GeometryRefused("read_failed", f"the DXF could not be read: {type(exc).__name__}: {exc}")
    entities = read.get("entities") or []
    if not entities:
        raise GeometryRefused("no_entities", "the DXF carries no entities in its model space")

    model = recognize(entities, height=wall_height)
    counts = _counts(model)
    layers = sorted({str(e.get("layer") or "") for e in entities if e.get("layer")})
    if counts["walls"] == 0 and counts["columns"] == 0:
        raise GeometryRefused(
            "no_elements",
            "no walls and no columns were recognised in "
            f"{file.name}; its layers are: {', '.join(layers[:8]) or 'none named'}",
        )
    check = verify(model)
    unknown = definitions.apply(unknown_elements(entities))
    return {
        "ok": True,
        "path": str(file),
        "name": file.stem,
        "schema": model.get("schema", SCHEMA),
        "units": model.get("units", "mm"),
        "model": model,
        "verify": check,
        "counts": counts,
        "unknown": unknown,
        "layers": layers,
        "read_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
