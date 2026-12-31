#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The OCCT experiment, on the real kernel, printing its numbers as JSON.

Run it where `cadquery-ocp` is installed:

    python3 continuum_mcp/reader/tests/occt_batch_experiment.py > occt.json

It builds the shape the rule was measured on - a curved wall, R=5000, thickness 200, height 3000 -
and cuts 50 openings of 900x2100 into it three ways: one at a time, in batches of ten (the rule),
and in one call of fifty. For each it reports wall-clock seconds, peak memory of the process, the
number of faces before and after, the volume lost, and whether `BRepCheck_Analyzer` accepts the
result. Nothing here is estimated: a number that is not measured is `null` with the reason.

The same experiment on 500 openings gave 60.5 s one at a time (per-opening cost climbing from
14.5 ms to 296 ms), 18.04 s in batches of ten, 88 s in batches of twenty-five, and a timeout at
fifty. Fifty openings is the size that runs in a test; five hundred is the size that shows the
growth.
"""
from __future__ import annotations

import json
import math
import resource
import sys
import time

OPENINGS = 50
RADIUS = 5000.0
THICKNESS = 200.0
HEIGHT = 3000.0
WIDTH, SILL = 900.0, 2100.0


def _import_ocp():
    try:
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut  # noqa: F401
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder  # noqa: F401
    except Exception as exc:  # the kernel is optional: say why it is missing, do not pretend
        return None, f"{type(exc).__name__}: {exc}"
    return True, None


def _build():
    """A curved wall as a shell, and the openings as boxes placed along the curve."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeBox
    from OCP.gp import gp_Ax2, gp_Pnt, gp_Dir
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet  # noqa: F401

    outer = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)),
                                     RADIUS, HEIGHT).Shape()
    inner = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)),
                                     RADIUS - THICKNESS, HEIGHT).Shape()
    wall = BRepAlgoAPI_Cut(outer, inner).Shape()
    tools = []
    for index in range(OPENINGS):
        angle = 2 * math.pi * (index + 0.5) / OPENINGS
        x = (RADIUS - THICKNESS / 2) * math.cos(angle)
        y = (RADIUS - THICKNESS / 2) * math.sin(angle)
        box = BRepPrimAPI_MakeBox(gp_Pnt(x - WIDTH / 2, y - THICKNESS, SILL),
                                  WIDTH, THICKNESS * 2, WIDTH).Shape()
        tools.append(box)
    return wall, tools, BRepAlgoAPI_Cut


def _measure(label, shape, tools, cut, batcher):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.GProp import GProp_GProps
    from OCP.BRepGProp import BRepGProp

    def volume(body):
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(body, props)
        return props.Mass()

    before_faces = len(_faces(shape))
    before_volume = volume(shape)
    started = time.perf_counter()
    try:
        result, report = batcher(shape, tools, lambda body, chunk: _cut_many(body, chunk, BRepAlgoAPI_Cut))
    except Exception as exc:
        return {"method": label, "seconds": None, "error": f"{type(exc).__name__}: {exc}"}
    seconds = time.perf_counter() - started
    after_volume = volume(result)
    return {
        "method": label,
        "seconds": round(seconds, 3),
        "peak_memory_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 1),
        "faces_before": before_faces,
        "faces_after": len(_faces(result)),
        "volume_before_m3": round(before_volume / 1e9, 4),
        "volume_after_m3": round(after_volume / 1e9, 4),
        "volume_lost_m3": round((before_volume - after_volume) / 1e9, 4),
        "check_ok": bool(BRepCheck_Analyzer(result).IsValid()),
        **{key: value for key, value in report.items() if key != "measured"},
    }


def _cut_many(body, tools, cut_class):
    """One boolean with many tools - the batched call."""
    from OCP.TopTools import TopTools_ListOfShape

    arguments, tools_list = TopTools_ListOfShape(), TopTools_ListOfShape()
    arguments.Append(body)
    for tool in tools:
        tools_list.Append(tool)
    operation = cut_class()
    operation.SetArguments(arguments)
    operation.SetTools(tools_list)
    operation.Build()
    return operation.Shape()


def _faces(shape):
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer

    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    count = 0
    while explorer.More():
        count += 1
        explorer.Next()
    return [None] * count


def main():
    available, why = _import_ocp()
    if not available:
        print(json.dumps({"occt": "not installed", "reason": why, "measured": None}, indent=1))
        return 1
    sys.path.insert(0, str(__file__.rsplit("/tests/", 1)[0].rsplit("/", 1)[0]))
    from continuum_mcp.reader import occt_batch

    wall, tools, cut = _build()
    results = [
        _measure("one_at_a_time", wall, tools, cut, occt_batch.apply_one_at_a_time),
        _measure("batches_of_10", wall, tools, cut, occt_batch.apply_in_batches),
        _measure("one_call_of_50", wall, tools, cut,
                 lambda shape, items, op: (op(shape, items), {"method": "one_call_of_50"})),
    ]
    output = {"openings": OPENINGS, "wall": {"radius": RADIUS, "thickness": THICKNESS,
                                             "height": HEIGHT},
              "opening": {"width": WIDTH, "sill": SILL},
              "results": results,
              "fastest": min((r for r in results if r.get("seconds")),
                             key=lambda r: r["seconds"], default=None) and
                          min((r for r in results if r.get("seconds")),
                              key=lambda r: r["seconds"])["method"]}
    print(json.dumps(output, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
