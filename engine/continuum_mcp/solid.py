"""Plan polygons -> solids, and the checks on them, through Sculta.

Sculta is a pure-Rust polyhedral modeller (GPL-3.0-or-later, the same licence as this
application). It is driven here as an external program, not linked: the boundary is a
script in and a file out, so the kernel can be updated on its own and this tree keeps
no GPL code in its dependency graph. See the note in the patch that added this file for
the reasoning.

What this module is for, concretely: our own reader gives a plan polygon (a floor, a
room, a wall footprint) and this turns it into a closed solid with its openings cut
out, then asks the kernel two questions we cannot answer ourselves - what the wall
thickness actually is, and whether two solids intersect, touch or stand apart.

WHAT A PASSING CHECK DOES NOT MEAN. Every limit below was measured on this kernel, not
inferred from its README, and they are the reason nothing here may be reported as "the
geometry is sound":

* It reads no drawing. No DWG, DXF, IFC or RVT. The plan comes from our reader or
  there is no solid.
* It is geometry, not engineering. A 30 mm wall passed every check: wall_min 30, no
  finding. The only thin-wall finding that could be provoked was a 0.4 mm plate, and
  its threshold is a fraction of the model (wall_proxy 0.0001 < 0.0050), not a
  thickness in millimetres. A 50 mm partition, a 100 mm load-bearing wall and a 30 mm
  slab all pass silently. It knows nothing about codes, materials, spans or loads.
* `features()` reports wall_med as the largest through-thickness, so a 30 mm wall three
  metres tall reports wall_med=3000. An engineer reading that as the wall's thickness
  would be misled; only wall_min and wall_p01 are the thickness.
* The contact graph is not a clash detector. A box that genuinely overlaps a plate in
  all three axes was reported FlushContact, while a real overlap elsewhere was
  reported Intersecting. A clash can be reported as contact.
* clearance() answers CLEAR with a distance even for a 0.5 mm gap; NEAR_GAP lives in
  the lint graph, not in clearance. "Is it touching" depends on which call you ask,
  and the two disagree.
* No semantics above the mesh: a hole is a hole, not a door; a level is not a level.
  Levels, rooms and element names stay with our canonical model.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

# The kernel's own default is metres. Our models are millimetres, and a silent
# thousand-fold error is the worst failure this file could have, so the unit is
# always written into the script rather than assumed.
UNIT_MM = 'units("mm")\n'


class SolidRefused(Exception):
    """A solid that was not built, with a reason a person can read."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def binary() -> str:
    """The kernel's binary: the one this application ships, or the one on the path."""
    named = os.environ.get("CONTINUUM_SCULTA", "").strip()
    if named:
        if Path(named).exists():
            return named
        raise SolidRefused("sculta_missing", f"CONTINUUM_SCULTA points at {named}, and there is no file there")
    found = shutil.which("sculta")
    if found:
        return found
    raise SolidRefused(
        "sculta_missing",
        "the geometry kernel is not on this machine: set CONTINUUM_SCULTA to the sculta "
        "binary, or put sculta on PATH. Nothing is guessed in its place.",
    )


def _script(points, holes, z0, z1, name="part") -> str:
    def ring(pts):
        return "[" + ",".join(f"({float(x):.4f},{float(y):.4f})" for x, y in pts) + "]"

    lines = [UNIT_MM, f"{name} = extrude2d({ring(points)}, {float(z0):.4f}, {float(z1):.4f}"]
    if holes:
        lines.append(", holes=[" + ",".join(ring(h) for h in holes) + "]")
    lines.append(")\n")
    lines.append(f"section({name}, {(float(z0) + float(z1)) / 2.0:.4f})\n")
    lines.append(f"features({name})\n")
    return "".join(lines)


def _read_obj(path: Path) -> dict:
    """The kernel's OBJ: vertices in model units, faces as polygons (often quads)."""
    verts: list[list[float]] = []
    faces: list[list[int]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("v "):
            parts = line.split()
            verts.append([float(parts[1]), float(parts[2]), float(parts[3])])
        elif line.startswith("f "):
            idx = []
            for tok in line.split()[1:]:
                n = int(tok.split("/")[0])
                idx.append(n - 1 if n > 0 else len(verts) + n)
            if len(idx) >= 3:
                faces.append(idx)
    if not verts or not faces:
        raise SolidRefused("empty_solid", "the kernel returned no geometry for this polygon")
    return {"vertices": verts, "faces": faces}


def extrude(points, holes=None, z0: float = 0.0, z1: float = 3000.0, timeout: int = 30) -> dict:
    """A plan ring (and optional holes) extruded into a solid, with the kernel's checks."""
    pts = [[float(p[0]), float(p[1])] for p in (points or [])]
    if len(pts) < 3:
        raise SolidRefused("bad_polygon", f"a plan ring needs at least three points; {len(pts)} were given")
    if float(z1) <= float(z0):
        raise SolidRefused("bad_height", f"the top ({z1}) is not above the bottom ({z0})")
    rings = [[[float(p[0]), float(p[1])] for p in ring] for ring in (holes or [])]
    for ring in rings:
        if len(ring) < 3:
            raise SolidRefused("bad_polygon", "a hole needs at least three points")

    exe = binary()
    with tempfile.TemporaryDirectory(prefix="continuum-solid-") as tmp:
        out = Path(tmp) / "part.obj"
        script = _script(pts, rings, z0, z1)
        try:
            run = subprocess.run(
                [exe, "eval", "--strict", "--critique", "--json", "--out", str(out)],
                input=script,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            raise SolidRefused("timeout", f"the geometry kernel did not answer within {timeout} s")
        except OSError as exc:
            raise SolidRefused("sculta_failed", f"the geometry kernel could not be started: {exc}")
        report = {}
        try:
            report = json.loads(run.stdout or "{}")
        except ValueError:
            report = {}
        if run.returncode != 0:
            # Exit 3 is the kernel's own rollback: a boolean that would have moved a
            # tool vertex, so no output was written. That is a refusal, not a crash.
            reason = (run.stderr or run.stdout or "").strip().splitlines()
            detail = reason[-1] if reason else "no message"
            if run.returncode == 3:
                raise SolidRefused(
                    "approximate_boolean",
                    f"the kernel rolled back rather than move a tool vertex: {detail}",
                )
            raise SolidRefused("sculta_failed", f"the geometry kernel failed ({run.returncode}): {detail}")
        if not out.exists():
            raise SolidRefused("empty_solid", "the kernel reported success and wrote no geometry")
        mesh = _read_obj(out)

    parts = report.get("parts") or {}
    part = next(iter(parts.values()), {}) if isinstance(parts, dict) else {}
    return {
        "ok": True,
        "units": "mm",
        "mesh": mesh,
        "part": {
            "volume_mm3": part.get("volume"),
            "watertight": part.get("watertight"),
            "non_manifold_edges": part.get("non_manifold_edges"),
            "genus": part.get("genus"),
            "size": part.get("size"),
        },
        "features": _features(report),
        "lint": (report.get("lint") or {}).get("findings", []),
        "warnings": report.get("warnings") or [],
        "elapsed_ms": report.get("elapsed_ms"),
    }


def _features(report: dict) -> dict:
    """The wall-thickness facts the kernel measured, read out of its own text."""
    text = report.get("text") or ""
    out = {}
    for line in text.splitlines():
        if not line.startswith("query: features("):
            continue
        for key in ("wall_min", "wall_p01", "wall_med"):
            marker = key + "="
            i = line.find(marker)
            if i >= 0:
                j = i + len(marker)
                k = j
                while k < len(line) and (line[k].isdigit() or line[k] in ".-"):
                    k += 1
                try:
                    out[key] = float(line[j:k])
                except ValueError:
                    pass
    return out
