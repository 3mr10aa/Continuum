# SPDX-License-Identifier: GPL-3.0-or-later
"""ezdxf in its own process: the MIT reader is called, never imported by the engine.

    python -m continuum_mcp.programs.unified.ezdxf_worker --file plan.dxf --out record.json

Why a separate process and not an import: the engine payload carries no third-party
DXF package (`requirements.txt` is `-e .`), and a reader that is not installed has to
be a named refusal with its own exit code, not an ImportError inside the application.
This is the same boundary `ifc_worker.py` uses for IfcOpenShell.

What it adds over `dxf_reader.read_dxf`, which is kept and stays the default:

* binary DXF, which the pure reader refuses by name ("binary DXF is not supported");
* the entity types the pure reader counts as unsupported - DIMENSION, HATCH, LEADER,
  and any block content that arrives through them;
* recovery of a damaged file (`ezdxf.recover`), which the pure reader cannot do.

The record is the same shape `read_dxf` returns, in millimetres, plus `annotations`:
the measured value of each DIMENSION, the boundary and area of each HATCH, the points
of each LEADER. Annotations are reported, never folded into `entities`, so a drawing
that reads today produces exactly the same entities afterwards.

Exit codes are the reader boundary's six: 0 read, 2 refused or unreadable, 3 read but
partial, 4 the reader is not installed, 5 the reader failed, 6 it timed out.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import traceback
from pathlib import Path

EXIT_READ, EXIT_REFUSED, EXIT_PARTIAL, EXIT_MISSING, EXIT_FAILED, EXIT_TIMEOUT = 0, 2, 3, 4, 5, 6

INSUNITS_TO_MM = {1: 25.4, 2: 304.8, 3: 1609344.0, 4: 1.0, 5: 10.0, 6: 1000.0, 7: 1000000.0,
                  9: 0.0254, 10: 914.4, 13: 0.001, 14: 100.0, 15: 10000.0, 16: 100000.0,
                  # US survey units (AutoCAD 2017+), common in American site and civil files
                  21: 304.8006096, 22: 25.4000508, 23: 914.4018288, 24: 1609347.2186944}
MAX_DEPTH = 8
#: One flattening step for every curve, in drawing units. The pure reader uses a
#: sixteenth of a turn for its arcs; a distance keeps splines and ellipses honest too.
FLATTEN = 1.0


def _shoelace(points) -> float:
    total = 0.0
    for i, (x1, y1) in enumerate(points):
        x2, y2 = points[(i + 1) % len(points)]
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


def _mm_scale(insunits: int, unitless_mm: float) -> tuple[float, bool]:
    scale = INSUNITS_TO_MM.get(int(insunits or 0))
    return (scale, False) if scale is not None else (unitless_mm, True)


def _path_points(entity, scale: float):
    """A curve or a polyline as one point list in millimetres, or None."""
    from ezdxf import path as ezpath

    try:
        p = ezpath.make_path(entity)
    except Exception:
        return None
    points = [(v.x * scale, v.y * scale) for v in p.flattening(FLATTEN)]
    return points if len(points) > 1 else None


def _text_of(entity) -> str:
    kind = entity.dxftype()
    if kind == "MTEXT":
        return entity.plain_text()
    if kind == "DIMENSION":
        return str(entity.dxf.get("text", "") or "")
    return entity.dxf.get("text", "") or ""


def _walk(layout, scale: float, depth: int, out: dict) -> None:
    for e in layout:
        kind = e.dxftype()
        base = {"layer": e.dxf.get("layer", "0"), "handle": e.dxf.get("handle", ""), "closed": False}

        if kind == "INSERT":
            if depth >= MAX_DEPTH:
                out["unsupported"]["INSERT_DEPTH"] = out["unsupported"].get("INSERT_DEPTH", 0) + 1
                continue
            try:
                _walk(e.virtual_entities(), scale, depth + 1, out)
            except Exception:
                out["unsupported"]["INSERT"] = out["unsupported"].get("INSERT", 0) + 1
            continue

        if kind == "LINE":
            start, end = e.dxf.start, e.dxf.end
            out["entities"].append({**base, "type": "line",
                                    "pts": [(start.x * scale, start.y * scale),
                                            (end.x * scale, end.y * scale)]})
            continue

        if kind in ("LWPOLYLINE", "POLYLINE"):
            points = _path_points(e, scale)
            if points is None:
                out["unsupported"][kind] = out["unsupported"].get(kind, 0) + 1
                continue
            out["entities"].append({**base, "type": "poly", "pts": points,
                                    "closed": bool(getattr(e, "closed", False))})
            continue

        if kind in ("ARC", "CIRCLE", "ELLIPSE", "SPLINE"):
            points = _path_points(e, scale)
            if points is None:
                out["unsupported"][kind] = out["unsupported"].get(kind, 0) + 1
                continue
            if kind == "CIRCLE":
                c = e.dxf.center
                out["entities"].append({**base, "type": "circle", "pts": points, "closed": True,
                                        "center": (c.x * scale, c.y * scale),
                                        "r": float(e.dxf.radius) * scale})
            else:
                out["entities"].append({**base, "type": "poly", "pts": points,
                                        "closed": kind == "ELLIPSE" and e.dxf.end_param - e.dxf.start_param >= 6.28,
                                        "approx": kind in ("ELLIPSE", "SPLINE")})
            continue

        if kind in ("TEXT", "MTEXT", "ATTRIB"):
            text = _text_of(e).strip()
            if not text:
                continue
            p = e.dxf.insert
            out["entities"].append({**base, "type": "text", "pts": [(p.x * scale, p.y * scale)],
                                    "text": text})
            continue

        if kind == "DIMENSION":
            # The number a quantity model wants, plus the geometry it was drawn with.
            try:
                value = e.get_measurement()
            except Exception:
                value = None
            text = _text_of(e).strip()
            defpoints = []
            for name in ("defpoint", "defpoint2", "defpoint3"):
                point = e.dxf.get(name, None)
                if point is not None:
                    defpoints.append((point.x * scale, point.y * scale))
            # The dimension's own graphics (extension lines, arrows, the text) are the
            # annotation, not the building: they stay here and never enter `entities`.
            out["annotations"].append({"type": "dimension", "layer": base["layer"],
                                       "handle": base["handle"], "text": text,
                                       "measurement": None if value is None else float(value) * scale,
                                       "unit_scale": scale, "defpoints": defpoints})
            continue

        if kind == "HATCH":
            boundary, area = [], None
            try:
                for p in e.paths:
                    pts = []
                    for getter in ("vertices_in_wcs", "vertices"):
                        try:
                            found = getattr(p, getter)
                            found = found() if callable(found) else found
                            pts = [(v[0] * scale, v[1] * scale) for v in found]
                            break
                        except Exception:
                            continue
                    if len(pts) > 1:
                        boundary.append(pts)
            except Exception:
                pass
            try:
                area = float(e.dxf.get("area", 0.0) or 0.0) * scale * scale
            except Exception:
                area = 0.0
            if not area and boundary:
                area = sum(_shoelace(ring) for ring in boundary)
            out["annotations"].append({"type": "hatch", "layer": base["layer"],
                                       "handle": base["handle"], "boundary": boundary, "area": area})
            continue

        if kind == "LEADER":
            try:
                points = [(v[0] * scale, v[1] * scale) for v in e.vertices]
            except Exception:
                points = []
            out["annotations"].append({"type": "leader", "layer": base["layer"],
                                       "handle": base["handle"], "pts": points})
            continue

        out["unsupported"][kind] = out["unsupported"].get(kind, 0) + 1


def read_file(path: Path, unitless_mm: float = 1.0) -> dict:
    try:
        import ezdxf
        from ezdxf import recover
    except ImportError as exc:  # the payload is allowed to be without it
        raise SystemExit(json.dumps({"exit_code": EXIT_MISSING,
                                     "reason": f"ezdxf is not installed: {exc}"}))

    raw = path.read_bytes()
    damaged = False
    try:
        doc = ezdxf.readfile(str(path))
    except Exception:
        doc, auditor = recover.readfile(str(path))
        damaged = True
        if auditor.has_errors:
            damaged = True

    insunits = int(doc.header.get("$INSUNITS", 0) or 0)
    scale, assumed = _mm_scale(insunits, unitless_mm)
    out = {"entities": [], "annotations": [], "unsupported": {}}
    _walk(doc.modelspace(), scale, 0, out)

    exit_code = EXIT_READ
    if damaged or out["unsupported"]:
        exit_code = EXIT_PARTIAL
    return {"file": path.name, "sha256": hashlib.sha256(raw).hexdigest(), "insunits": insunits,
            "units_assumed": assumed, "scale_mm": scale, "entities": out["entities"],
            "annotations": out["annotations"], "unsupported": dict(sorted(out["unsupported"].items())),
            "ezdxf_version": getattr(ezdxf, "__version__", ""), "recovered": damaged,
            "records": None, "records_source": f"ezdxf {getattr(ezdxf, '__version__', '')}",
            "exit_code": exit_code}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--unitless-mm", type=float, default=1.0)
    args = parser.parse_args(argv)
    try:
        record = read_file(Path(args.file), args.unitless_mm)
    except SystemExit as exc:
        Path(args.out).write_text(str(exc), encoding="utf-8")
        return EXIT_MISSING
    except Exception as exc:
        Path(args.out).write_text(json.dumps({"exit_code": EXIT_FAILED, "reason": f"{exc}",
                                              "trace": traceback.format_exc()[-1500:]}),
                                  encoding="utf-8")
        return EXIT_FAILED
    Path(args.out).write_text(json.dumps(record), encoding="utf-8")
    return record["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
