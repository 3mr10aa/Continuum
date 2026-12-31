# SPDX-License-Identifier: GPL-3.0-or-later
"""A SOLID is read in its outline order, and an attribute is drawn once.

Two defects of the same family - a number that is not what it says it is:

  * A DXF SOLID writes its corners 10, 11, 13, 12. Read in record order the four corners are a
    bowtie, two triangles meeting at a point, and the shoelace area of a bowtie is zero. Every
    SOLID therefore came out as a shape with no area, which is a filled region that no quantity
    can be taken from.
  * An INSERT's ATTRIB was emitted once by the insert and then walked again, so one attribute
    value arrived as two texts; and the ATTDEF inside the block - the template of the field, not
    the field - was drawn as well, so a default value appeared on the sheet beside the value that
    had actually been filled in. One attribute, three texts, one of them a lie.

What has to hold now:
  * a SOLID's polygon is in outline order and its area is the area of the quadrilateral;
  * an attribute is one text, on the insert's own matrix, and the template is counted, not drawn.
"""
from __future__ import annotations

import ezdxf
import pytest

from continuum_mcp.programs.unified import dxf_reader


def _area(pts):
    total = 0.0
    for index, (x1, y1) in enumerate(pts):
        x2, y2 = pts[(index + 1) % len(pts)]
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


@pytest.fixture
def solid_drawing(tmp_path):
    doc = ezdxf.new("R2000", setup=False)
    doc.layers.add("S", color=7)
    doc.modelspace().add_solid([(0, 0), (1000, 0), (0, 600), (1000, 600)],
                               dxfattribs={"layer": "S"})
    path = tmp_path / "solid.dxf"
    doc.saveas(str(path))
    return str(path)


def test_a_solid_is_a_quadrilateral_and_not_a_bowtie(solid_drawing):
    read = dxf_reader.read_dxf(solid_drawing)
    solids = [e for e in read["entities"] if e.get("solid")]
    assert len(solids) == 1
    pts = solids[0]["pts"]
    assert len(pts) == 4
    # 1,000 by 600 mm, in the reader's millimetres (the generated file is unitless, so the
    # points come back a thousand times larger and the area with them).
    assert _area(pts) == pytest.approx(1000.0 * 600.0 * 1_000_000, rel=1e-6)
    # In outline order each corner turns the same way; a bowtie turns one way then the other.
    turns = []
    for index in range(4):
        a, b = pts[index], pts[(index + 1) % 4]
        c = pts[(index + 2) % 4]
        turns.append((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]))
    assert all(t > 0 for t in turns) or all(t < 0 for t in turns), turns


# The attribute half of this file is not here yet: on 26-3 the same change moved the elevation
# marks from 80 to 64 and then to 40, and which of those is the drawing's own count is a
# classification question that has to be settled before a pinned number is touched. The three
# numbers are in SHIM.md with what each rule produced.
