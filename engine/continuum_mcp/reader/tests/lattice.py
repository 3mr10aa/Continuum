# SPDX-License-Identifier: GPL-3.0-or-later
"""A lattice, generated here rather than stored as a drawing.

The refusal this file exists to test was found on LibreDWG's example_r13.dwg, a table drawn as
evenly spaced slats. That file is GPL and this repository is public, so the drawing is not
carried: it is built from lines on the spot. What the test pins is the refusal by name, not the
count that file happened to produce - a different lattice is a different number, and the rule
being tested is "a lattice is not a building", not "603".
"""
from __future__ import annotations

import ezdxf


def build_lattice(path, slats: int = 400, length: float = 1200.0, pitch: float = 56.0) -> str:
    """Write a table of `slats` parallel lines `pitch` mm apart, with a frame and a label.

    No dimension primitive anywhere, which is the file-level fact the refusal reads. 400 slats
    is 200 walls to the fallback recogniser: two faces per wall, and the second face of one slat
    is the first face of the next.
    """
    doc = ezdxf.new("R12", setup=False)
    msp = doc.modelspace()
    for name in ("SLATS", "FRAME", "TEXT"):
        doc.layers.add(name, color=7)
    y = 0.0
    for _ in range(slats):
        msp.add_line((0.0, y), (length, y), dxfattribs={"layer": "SLATS"})
        y += pitch
    for x in (0.0, length):
        msp.add_line((x, 0.0), (x, y - pitch), dxfattribs={"layer": "FRAME"})
    msp.add_text("TABLE", dxfattribs={"layer": "TEXT", "height": 40.0}).set_placement((0.0, y + 100.0))
    doc.saveas(str(path))
    return str(path)
