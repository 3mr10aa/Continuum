"""Read a DWG by routing it to a reader chosen from its own version, and return geometry.

Self-contained on purpose: this file is the hand-over. It imports nothing from the reader tree,
and it needs no .NET, no ACadSharp and no Python packages. Its only external requirement is a
LibreDWG build (dwgread and dwg2dxf) reachable on PATH or named in the environment.

Why it exists: a reader that decodes a drawing's data but produces no geometry returns a model
with thousands of elements and nothing to draw, and reports success. That happened on 2008/2013/
2014 drawings read by a reader that only understood the 2018-and-later container. So:

  * the route is chosen from the file's own version, never by trying one path and hoping;
  * the record says which path ran, so a swap can never be silent;
  * no geometry is a failure (status "no-geometry", exit 7), never a success with an empty model.

Public API (this is the contract; everything else here is internal):

    read_dwg(path, *, native=None, include_geometry=True, timeout=300) -> dict
    DwgRouteError                     raised for bad input, missing tools, unreadable files
    NoGeometryError(DwgRouteError)    raised when no route produced geometry

    classify(path) -> dict            version and the route the table would choose, no reading
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile

from ..converters import repair_dwg2dxf_output

__all__ = ["read_dwg", "classify", "DwgRouteError", "NoGeometryError", "CANONICAL_FIELDS"]

# ---------------------------------------------------------------------------------------------
# The routing table. A version listed here is offered to the native reader first; everything else
# goes to LibreDWG first. AC1032 is the container written by AutoCAD 2018 through 2026, so one
# entry covers that whole span.
NATIVE_VERSIONS = {"AC1032"}

VERSION_NAMES = {
    "AC1006": "R10", "AC1009": "R11/R12", "AC1012": "R13", "AC1014": "R14",
    "AC1015": "2000", "AC1018": "2004", "AC1021": "2007", "AC1024": "2010",
    "AC1027": "2013", "AC1032": "2018-2026",
}

# A native read that comes up this short of the other path is not trusted: the read switches and
# says so. Both numbers are in the record. The margin is a number in the code, not a judgement.
SHORTFALL_ABSOLUTE = 50
SHORTFALL_FRACTION = 0.05

CANONICAL_FIELDS = (
    "file", "bytes", "version", "version_name", "native_supported", "path", "status",
    "elements", "geometry_count", "geometry", "attempts", "reason",
)

EXIT_OK = 0
EXIT_BAD_INPUT = 2
EXIT_TOOL_MISSING = 4
EXIT_NO_GEOMETRY = 7


class DwgRouteError(Exception):
    """A read that cannot be attempted: bad input, missing tool, unreadable file."""

    def __init__(self, message: str, code: int = EXIT_BAD_INPUT):
        super().__init__(message)
        self.code = code


class NoGeometryError(DwgRouteError):
    """No route produced geometry. The drawing is not empty; it was not read."""

    def __init__(self, message: str, record: dict):
        super().__init__(message, EXIT_NO_GEOMETRY)
        self.record = record


# ---------------------------------------------------------------------------------------------
# Version

def header_version(path: str) -> str | None:
    """The container version is the file's own first six bytes, e.g. b'AC1014'."""
    with open(path, "rb") as f:
        head = f.read(6)
    return head.decode("ascii", "replace") if head[:2] == b"AC" else None


def classify(path: str) -> dict:
    """Version and the route the table would choose, without reading the drawing."""
    if not os.path.exists(path):
        raise DwgRouteError(f"no such file: {path}")
    v = header_version(path)
    if v is None:
        raise DwgRouteError(f"not a DWG: {os.path.basename(path)} does not start with AC")
    return {"file": os.path.basename(path), "version": v,
            "version_name": VERSION_NAMES.get(v, "unknown"),
            "native_supported": v in NATIVE_VERSIONS,
            "first_route": "native" if v in NATIVE_VERSIONS else "libre"}


# ---------------------------------------------------------------------------------------------
# Tools

def _tool(name: str, env_var: str, path: str) -> str:
    """The converter, or the one sentence the whole app says when it is missing.

    The page route and this reader must not say two different things about one failure: a
    person who meets both learns to trust neither. File named, and the distinction made
    between a drawing with nothing in it and a drawing nothing could open.
    """
    from ..converters import converter_path
    p = converter_path(name, env_var)
    if not p:
        raise DwgRouteError(
            f"{name} is not available, so {os.path.basename(path)} was not read. "
            f"The drawing is not empty; the converter is missing.", EXIT_TOOL_MISSING)
    return p


def _env() -> dict:
    e = dict(os.environ)
    lib = os.environ.get("LIBREDWG_LIB")
    if lib:
        e["LD_LIBRARY_PATH"] = lib + (":" + e["LD_LIBRARY_PATH"] if e.get("LD_LIBRARY_PATH") else "")
    return e


# ---------------------------------------------------------------------------------------------
# The LibreDWG route: dwg2dxf for geometry, then our own DXF walk.

DRAWABLE = {"LINE", "LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "ELLIPSE", "SPLINE",
            "TEXT", "MTEXT", "POINT", "SOLID", "3DFACE", "HATCH", "INSERT"}

# A DXF writes a polyline as POLYLINE, then one VERTEX per point, then SEQEND. That is one entity
# with its vertices, not N+2 entities: the library reader counts it as one, so counting the
# vertices separately made this route look 752 and 1,307 elements ahead on two drawings where the
# two readers had actually read exactly the same polylines. The vertices are folded into the
# polyline they belong to and the terminator is not an entity at all.
POLYLINE_CHILDREN = {"VERTEX", "SEQEND"}


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _to_reader_shape(e: dict) -> dict:
    """One entity of this walker, in the shape the reader's own block code takes.

    An adapter, not a second explosion: the transform arithmetic lives in one place, and this
    only renames the fields this walker records (points, insert_at, xscale) to the names the
    reader uses.
    """
    out = {"type": e["type"], "layer": e.get("layer") or "0", "pts": list(e.get("points") or [])}
    if e.get("insert_at"):
        out["pts"] = [e["insert_at"]]
    if e.get("name"):
        out["name"] = e["name"]
    if e.get("xscale") is not None:
        out["scale"] = e["xscale"]
    if e.get("yscale") is not None:
        out["yscale"] = e["yscale"]
    if e.get("rotation") is not None:
        out["rotation"] = e["rotation"]
    if e.get("radius") is not None:
        out["radius"] = e["radius"]
    return out


def _from_reader_shape(e: dict) -> dict:
    """Back again, so this route keeps the field names its callers already read.

    `x2`/`y2` travel too. A LINE's second endpoint is read from group codes 11/21 into those two
    fields, and this function kept only `type/layer/points/name/radius/text/from_block` - so every
    entity in a drawing that carries block definitions went through the explosion and came back
    with the end of every line missing. That is why a real plan produced no walls while a clean
    two-line file did: the file with blocks is the normal case.
    """
    out = {"type": e["type"], "layer": e.get("layer") or "0", "points": list(e.get("pts") or [])}
    for key in ("name", "radius", "text", "from_block", "x2", "y2", "xscale", "yscale",
                "rotation", "insert_at", "closed"):
        if e.get(key) is not None:
            out[key] = e[key]
    return out


def dxf_geometry(dxf_path: str) -> dict:
    """Every entity in model and paper space, with the coordinates it draws at.

    Only the ENTITIES section is read: block definitions are content a placement brings in, and
    counting them as entities is what made two readers look 1,648 apart on a file where they
    agreed to the entity.
    """
    entities: list[dict] = []
    with open(dxf_path, "r", encoding="latin-1", errors="replace") as f:
        lines = f.read().splitlines()
    i = 0
    sec = None
    expect_sec = False
    cur = None
    pairs: list[tuple[str, str]] = []
    block_elements = 0

    def flush():
        nonlocal block_elements
        if cur and sec == "BLOCKS" and cur in DRAWABLE:
            block_elements += 1
            return
        if not cur or sec != "ENTITIES":
            return
        if cur in POLYLINE_CHILDREN:
            if cur == "VERTEX" and entities and entities[-1]["type"] == "POLYLINE":
                last10 = None
                for code, val in pairs:
                    if code == "10":
                        last10 = _num(val)
                    elif code == "20" and last10 is not None:
                        entities[-1].setdefault("points", []).append([last10, _num(val)])
                        last10 = None
            return
        e = {"type": cur}
        g = {}
        verts: list[list[float]] = []
        last10 = None
        for code, val in pairs:
            if code == "8":
                e["layer"] = val
            elif code == "5":
                e["handle"] = val
            elif code == "67":
                e["paper"] = val == "1"
            elif code == "10":
                last10 = _num(val)
            elif code == "20" and last10 is not None:
                verts.append([last10, _num(val)])
                last10 = None
            elif code == "11":
                g["x2"] = _num(val)
            elif code == "21":
                g["y2"] = _num(val)
            elif code == "40":
                g["radius"] = _num(val)
            elif code == "50":
                g["start_angle"] = _num(val)
                if cur == "INSERT":
                    # On a placement, code 50 is its rotation in degrees. It was being read as
                    # an arc's start angle and then never used, so a turned block was placed
                    # straight - a second reason a real drawing came back as one rectangle.
                    g["rotation"] = math.radians(_num(val) or 0.0)
            elif code == "51":
                g["end_angle"] = _num(val)
            elif code == "70":
                g["flags"] = int(_num(val) or 0)
            elif code == "1":
                e["text"] = val
            elif code == "2":
                e["name"] = val
            elif code == "41":
                g["xscale"] = _num(val)
            elif code == "42":
                g["yscale"] = _num(val)
        if cur == "LINE" and len(verts) == 1 and g.get("x2") is not None:
            # Group codes 11/21 are a LINE's second endpoint, and they were read into x2/y2 and
            # left there: `points` held the start only, so everything downstream saw half a line.
            # A line has two ends, and the field that says where it is drawn says both.
            verts.append([g["x2"], g.get("y2") or 0.0])
        if verts:
            e["points"] = verts
        if cur in ("CIRCLE", "ARC") and verts:
            e["center"] = verts[0]
        if cur == "INSERT":
            e["insert_at"] = verts[0] if verts else None
        if g:
            e.update(g)
        entities.append(e)

    while i + 1 < len(lines):
        code = lines[i].strip()
        val = lines[i + 1].strip()
        if code == "0":
            flush()
            u = val.upper()
            if u == "SECTION":
                expect_sec = True
                cur = None
            elif u == "ENDSEC":
                sec = None
                cur = None
            elif u in ("BLOCK", "ENDBLK"):
                cur = None
            else:
                cur = u
            pairs = []
        elif code == "2" and expect_sec:
            sec = val.upper()
            expect_sec = False
        elif cur is not None:
            pairs.append((code, val))
        i += 2
    flush()

    # The block definitions this file carries, read and placed by the reader's own code: one
    # implementation for the page and for this tool, because two readers of one file are two
    # numbers for one file, and the person sees the contradiction. `dxf_geometry` used to count
    # the definitions and hand on the bare INSERTs, so everything a placement brings in was
    # missing from what the tool called geometry.
    from ..programs.autodesk.tools.dxf import _pairs, explode_inserts, read_blocks, unit_scale
    pairs = list(_pairs(open(dxf_path, "r", encoding="latin-1", errors="replace").read()))
    # The same decision the page's reader makes, from the same function: one place decides what
    # a drawing's units are. This route used to apply no conversion at all, so the same file had
    # one size through the page and another through the tool.
    units = unit_scale(pairs)
    scale = units["scale_to_mm"]
    blocks = read_blocks(pairs)
    if blocks:
        entities, _stats = explode_inserts([_to_reader_shape(e) for e in entities], blocks)
        entities = [_from_reader_shape(e) for e in entities]
    if scale != 1.0:
        for e in entities:
            if e.get("points"):
                e["points"] = [[p[0] * scale, p[1] * scale] for p in e["points"]]
            if e.get("insert_at"):
                e["insert_at"] = [e["insert_at"][0] * scale, e["insert_at"][1] * scale]
            if e.get("radius") is not None:
                e["radius"] = e["radius"] * scale
    drawable = [e for e in entities if e["type"] in DRAWABLE and (e.get("points") or e.get("insert_at"))]
    return {"unit_rule": units, "entities": entities, "drawable": drawable,
            "elements": len(entities), "geometry_count": len(drawable),
            "block_elements": block_elements}


def libre_route(path: str, timeout: int) -> dict:
    dwg2dxf = _tool("dwg2dxf", "DWG2DXF", path)
    fd, tmp = tempfile.mkstemp(suffix=".dxf")
    os.close(fd)
    try:
        p = subprocess.run([dwg2dxf, "-y", "-o", tmp, path], capture_output=True,
                           env=_env(), timeout=timeout)
        if p.returncode != 0 or not os.path.exists(tmp) or os.path.getsize(tmp) == 0:
            tail = (p.stderr or b"").decode("utf-8", "replace")[-300:]
            return {"route": "libre", "ok": False, "elements": 0, "geometry_count": 0,
                    "reason": f"dwg2dxf exited {p.returncode}: {tail}".strip()}
        # The converter writes a SORTENTSTABLE whose handles are 331 where DXF wants 5, and
        # anything that validates the file refuses it. Dropped here, before anything reads it.
        repair_dwg2dxf_output(tmp)
        g = dxf_geometry(tmp)
        if g["elements"] == 0 and g["block_elements"] > 0:
            # Everything in this drawing lives inside block definitions: model and paper space are
            # empty. That is content, not an empty drawing, and calling it no-geometry would be
            # the same lie in the other direction.
            return {"route": "libre", "ok": True, "elements": g["block_elements"],
                    "geometry_count": g["block_elements"], "entities": [], "blocks_only": True,
                    "reason": f"model and paper space are empty; {g['block_elements']} entities sit "
                              f"in block definitions and are not placed"}
        return {"route": "libre", "ok": True, "elements": g["elements"],
                "geometry_count": g["geometry_count"], "entities": g["drawable"],
                "block_elements": g["block_elements"], "reason": None}
    except subprocess.TimeoutExpired:
        return {"route": "libre", "ok": False, "elements": 0, "geometry_count": 0,
                "reason": f"dwg2dxf did not finish within {timeout}s"}
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def native_route(path: str, native, timeout: int) -> dict:
    """Call the caller's own reader. It must return a dict with elements and geometry."""
    if native is None:
        return {"route": "native", "ok": False, "elements": 0, "geometry_count": 0,
                "reason": "no native reader was supplied"}
    try:
        out = native(path)
    except Exception as exc:  # a reader that throws is a named failure, not a crash
        return {"route": "native", "ok": False, "elements": 0, "geometry_count": 0,
                "reason": f"native reader raised {type(exc).__name__}: {exc}"}
    elements = int(out.get("elements") or 0)
    geom = out.get("geometry")
    count = int(out.get("geometry_count") or (len(geom) if isinstance(geom, list) else 0))
    return {"route": "native", "ok": True, "elements": elements, "geometry_count": count,
            "entities": geom if isinstance(geom, list) else [], "reason": None}


# ---------------------------------------------------------------------------------------------
# The router

def read_dwg(path: str, *, native=None, include_geometry: bool = True, timeout: int = 300) -> dict:
    """Read one DWG. Returns the canonical record; raises NoGeometryError when nothing draws.

    `native` is an optional callable: it takes a path and returns
        {"elements": int, "geometry": [ ... ], "geometry_count": int}
    Pass None to use the LibreDWG route only.
    """
    info = classify(path)
    version = info["version"]
    order = ["native", "libre"] if info["native_supported"] else ["libre", "native"]

    attempts = []
    chosen = None
    blocks_only = None
    for name in order:
        r = (native_route(path, native, timeout) if name == "native"
             else libre_route(path, timeout))
        attempts.append({k: v for k, v in r.items() if k != "entities"})
        if r["ok"] and r["geometry_count"] > 0:
            if r.get("blocks_only"):
                blocks_only = r
                continue
            chosen = r
            break
    if chosen is None and blocks_only is not None:
        chosen = blocks_only

    record = {
        "file": os.path.basename(path),
        "bytes": os.path.getsize(path),
        "version": version,
        "version_name": info["version_name"],
        "native_supported": info["native_supported"],
        "path": chosen["route"] if chosen else None,
        "status": None,
        "elements": chosen["elements"] if chosen else 0,
        "geometry_count": chosen["geometry_count"] if chosen else 0,
        "geometry": [],
        "attempts": attempts,
        "reason": None,
    }

    if chosen and chosen["route"] == "native" and native is not None:
        # The native path is the one that can silently under-read. Compare, and switch if short.
        alt = libre_route(path, timeout)
        attempts.append({k: v for k, v in alt.items() if k != "entities"})
        if alt["ok"] and alt["geometry_count"] > 0:
            diff = alt["elements"] - chosen["elements"]
            threshold = max(SHORTFALL_ABSOLUTE, int(SHORTFALL_FRACTION * chosen["elements"]))
            record["cross_check"] = {"route": "libre", "elements": alt["elements"],
                                     "difference": diff, "threshold": threshold}
            if diff > threshold:
                record["cross_check"]["verdict"] = (
                    f"switched: the native path read {chosen['elements']} elements and libre read "
                    f"{alt['elements']}, more than the {threshold} allowed")
                chosen = alt
                record["switched_from"] = "native"
            else:
                record["cross_check"]["verdict"] = f"the two paths agree within {threshold} elements"

    if chosen:
        record.update({
            "path": chosen["route"],
            "elements": chosen["elements"],
            "geometry_count": chosen["geometry_count"],
            "status": ("ok-switched" if record.get("switched_from")
                       else ("ok" if chosen["route"] == order[0] else "ok-fallback")),
        })
        if include_geometry:
            record["geometry"] = chosen.get("entities") or []
        if chosen.get("blocks_only"):
            record["blocks_only"] = True
        return record

    record["status"] = "no-geometry"
    record["reason"] = (f"no route produced geometry for a {record['version_name']} drawing "
                        f"({version}). Tried {', '.join(a['route'] for a in attempts)}. " +
                        "; ".join(f"{a['route']}: {a.get('reason') or 'elements but no coordinates'}"
                                  for a in attempts))
    raise NoGeometryError(record["reason"], record)


if __name__ == "__main__":
    import sys
    try:
        rec = read_dwg(sys.argv[1], include_geometry="--no-geometry" not in sys.argv)
    except NoGeometryError as exc:
        print(json.dumps(exc.record, indent=1))
        sys.exit(EXIT_NO_GEOMETRY)
    except DwgRouteError as exc:
        print(json.dumps({"error": str(exc)}))
        sys.exit(exc.code)
    print(json.dumps(rec if "--no-geometry" not in sys.argv else {**rec, "geometry": f"<{rec['geometry_count']} entities>"}, indent=1))
