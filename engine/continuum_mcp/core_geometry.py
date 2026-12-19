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

import re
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


def _counts(model: dict) -> dict:
    return {
        key: len(model.get(key) or [])
        for key in ("levels", "walls", "openings", "columns", "beams", "stairs", "foundations", "rooms")
    }


def _dwg_to_dxf(file: Path) -> tuple[Path, str]:
    """Convert a DWG to a DXF beside it in a temp folder, or refuse with the reason.

    The converter is looked up the way the handover contract says: DWG2DXF in the environment
    first, then dwg2dxf on PATH. Nothing is installed from here and nothing is guessed.
    """
    import os
    import shutil
    import subprocess
    import tempfile

    tool = os.environ.get("DWG2DXF") or shutil.which("dwg2dxf")
    if not tool:
        raise GeometryRefused(
            "dwg_no_converter",
            "no DWG converter is installed on this machine: dwg2dxf was not found on PATH, "
            "so this DWG cannot be converted to read it here.",
        )
    out_dir = Path(tempfile.mkdtemp(prefix="continuum-dwg-"))
    out = out_dir / (file.stem + ".dxf")
    try:
        done = subprocess.run([tool, "-o", str(out), str(file)], capture_output=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GeometryRefused("dwg_convert_failed", f"{file.name} could not be converted: {exc}")
    if done.returncode != 0 or not out.exists():
        said = (done.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        raise GeometryRefused(
            "dwg_convert_failed",
            f"{file.name} could not be converted: " + (said[-1] if said else f"dwg2dxf exited {done.returncode}"),
        )
    return out, "libre"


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
    route = "dxf"
    if suffix == ".dwg":
        # A DWG used to be refused here with "save it as DXF to open it here" - the app asking
        # the person to do the conversion it should do. It converts internally now, through
        # dwg2dxf, and the converted file goes down the same DXF path below. Only a converter
        # that is genuinely absent, a file that is not a DWG, or a read that finds no geometry
        # is allowed to surface, and each of those names the file and the reason.
        file, route = _dwg_to_dxf(file)
        suffix = ".dxf"
    if suffix in CLOUD_ONLY:
        code, message = CLOUD_ONLY[suffix]
        raise GeometryRefused(code, message)
    if suffix != ".dxf":
        raise GeometryRefused(
            "unsupported_format",
            f"this reads .dxf; {suffix or 'the path has no suffix'} was given",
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
        "route": route,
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
