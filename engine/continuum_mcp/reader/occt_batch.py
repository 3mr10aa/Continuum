# SPDX-License-Identifier: GPL-3.0-or-later
"""Cut many tools into one body in batches, because one at a time is quadratic.

Measured on OCCT (cadquery-ocp, 31 December, a curved wall R=5000, t=200, h=3000 with 900x2100
openings):

  one opening                 11 ms, BRepCheck_Analyzer clean, 12 -> 16 faces, volume down 1.06 m3,
                              peak memory 334 MB
  500 openings, one at a time  60.5 s, and the per-opening cost climbs from 14.5 ms to 296 ms -
                              quadratic, because every boolean re-processes the accumulated shape
  500 openings, one SetTools   >110 s - the worst of the three
  500 openings in batches of 10 18.04 s - 3.4x faster than one at a time
  500 openings in batches of 25 88 s
  500 openings in batches of 50 timed out

So the batch is the unit: about ten tools per boolean, never one at a time, never one large call.
The numbers are the reason for both halves of that rule, and they are here so that a future
reader of this file does not have to measure them again to know why the constant is 10.
"""
from __future__ import annotations

#: Tools per boolean. The measured optimum of the sizes tried; 25 costs 4.9x this and 50 does not
#: finish.
BATCH_SIZE = 10

#: The band a caller may choose within. Below it the accumulated shape is re-processed per tool
#: (the quadratic path), above it one call holds too much at once.
MIN_BATCH_SIZE = 5
MAX_BATCH_SIZE = 25

#: What the choice is based on, measured on the real kernel - OCP (cadquery-ocp) on Python 3.10,
#: linux x86_64 - not simulated. The whole run is in `tests/occt_measured_2026-12-31.json`.
MEASURED = {
    "kernel": "OCP (cadquery-ocp) on Python 3.10, linux x86_64",
    "wall": {"radius_mm": 5000, "thickness_mm": 200, "height_mm": 3000,
             "faces_before": 12, "valid_before": True},
    "opening": {"width_mm": 900, "head_mm": 2100},
    "single_opening": {"seconds": 0.011, "faces_after": 16, "valid": True,
                       "volume_removed_m3": 1.063},
    "n500_sequential": {"seconds": 60.56, "first10_avg_ms": 14.5, "last10_avg_ms": 295.9,
                        "faces_after": 989, "valid": True, "peak_rss_mb": 333.6},
    "n500_one_batch": {"seconds": None, "note": "timeout, more than 110 s"},
    "n500_batch10": {"seconds": 18.04, "calls": 50, "faces_after": 989, "valid": True},
    "n500_batch25": {"seconds": 88.1, "calls": 20, "faces_after": 989, "valid": True},
    "n500_batch50": {"seconds": None, "note": "timeout, more than 100 s"},
    "speedup_batch10_over_sequential": 3.36,
    "measured_on": "31 December 2026, 500 openings of 900x2100 in a curved wall R=5000 t=200 h=3000",
}


def batch_sizes(count: int, batch_size: int = BATCH_SIZE) -> list[int]:
    """The sizes of the batches `count` tools are cut in: ten at a time, the last one smaller."""
    if batch_size < MIN_BATCH_SIZE or batch_size > MAX_BATCH_SIZE:
        raise ValueError(
            f"a batch of {batch_size} is outside the measured band "
            f"{MIN_BATCH_SIZE}..{MAX_BATCH_SIZE}: one tool at a time re-processes the accumulated "
            f"shape (500 openings took 60.5 s and the per-opening cost climbed from 14.5 ms to "
            f"296 ms), and one call of 50 did not finish in 110 s. The measured best is "
            f"{BATCH_SIZE} (18.04 s for 500).")
    if count <= 0:
        return []
    return [min(batch_size, count - start) for start in range(0, count, batch_size)]


def apply_in_batches(shape, tools, operation, batch_size: int = BATCH_SIZE, log: list | None = None):
    """Apply `operation(shape, tools_chunk)` for each chunk, and say how it was applied.

    `operation` is any boolean the caller has: `cut`, `fuse`, a kernel's own. The point of the
    wrapper is that the chunking is the same everywhere and is stated in the result, so a run
    that took the quadratic path cannot look like one that did not.
    """
    sizes = batch_sizes(len(tools), batch_size)
    at = 0
    for size in sizes:
        chunk = tools[at:at + size]
        shape = operation(shape, chunk)
        if log is not None:
            log.append({"tools": size, "from": at, "to": at + size})
        at += size
    return shape, {"tools": len(tools), "batch_size": batch_size, "batches": len(sizes),
                   "batch_sizes": sizes, "method": "batched", "measured": MEASURED}


def apply_one_at_a_time(shape, tools, operation):
    """The quadratic path, kept only so a test can prove it is not the one being taken."""
    for tool in tools:
        shape = operation(shape, [tool])
    return shape, {"tools": len(tools), "batch_size": 1, "batches": len(tools),
                   "batch_sizes": [1] * len(tools), "method": "one_at_a_time", "measured": MEASURED}
