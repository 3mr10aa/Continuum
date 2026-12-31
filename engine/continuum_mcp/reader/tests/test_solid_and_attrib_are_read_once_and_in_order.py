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
    # The drawing's own corners are 1,000 by 600 in a file that declares no unit, so the file's
    # area is 600,000 of its own units and the reader - which reads a unitless file as
    # millimetres and scales the points by 1,000 - reports 600,000 x 1,000^2 mm2. Both are stated
    # here because a bare "600,000 mm2" is the file's number wearing the reader's unit.
    file_units = 1000.0 * 600.0
    assert _area(pts) == pytest.approx(file_units * 1_000_000, rel=1e-6)
    # In outline order each corner turns the same way; a bowtie turns one way then the other.
    turns = []
    for index in range(4):
        a, b = pts[index], pts[(index + 1) % 4]
        c = pts[(index + 2) % 4]
        turns.append((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]))
    assert all(t > 0 for t in turns) or all(t < 0 for t in turns), turns


@pytest.fixture
def attributed_drawing(tmp_path):
    doc = ezdxf.new("R2000", setup=False)
    doc.layers.add("T", color=7)
    doc.layers.add("W", color=7)
    block = doc.blocks.new("DOORTAG")
    attdef = block.add_attdef("TAG", (1000, 0), dxfattribs={"height": 200})
    attdef.dxf.text = "DEFAULT-XXX"
    block.add_line((0, 0), (0, 500), dxfattribs={"layer": "W"})
    insert = doc.modelspace().add_blockref("DOORTAG", (0, 0), dxfattribs={"layer": "T", "rotation": 90})
    insert.add_attrib("TAG", "D-01", (1000, 0), dxfattribs={"height": 200, "layer": "T"})
    path = tmp_path / "attrib.dxf"
    doc.saveas(str(path))
    return str(path)


def test_one_attribute_is_one_text_and_the_template_is_not_drawn(attributed_drawing):
    """The decision on 26-3's 80 elevation marks, in miniature.

    One attribute, one text. The ATTDEF beside it is the template of the field - what the program
    offers, not what the drawing states - and drawing it put a default on the sheet beside the
    value that had been filled in.
    """
    read = dxf_reader.read_dxf(attributed_drawing)
    texts = [e for e in read["entities"] if e.get("type") == "text"]
    assert [t["text"] for t in texts] == ["D-01"], [t["text"] for t in texts]
    assert "DEFAULT-XXX" not in [t["text"] for t in texts]
    assert read["blocks"]["attribs_drawn"] == 1
    assert read["blocks"]["attdefs_not_drawn"] == 1


def test_an_attribute_is_placed_by_the_insert_it_belongs_to(attributed_drawing):
    """The insert is rotated 90 degrees; the attribute written at (1000, 0) belongs at (0, 1000).

    Placed with the parent transform instead, it landed at the insert's own position, which is
    where the attribute would be if the insert were not rotated.
    """
    read = dxf_reader.read_dxf(attributed_drawing)
    text = [e for e in read["entities"] if e.get("type") == "text"][0]
    x, y = text["pts"][0]
    # The generated file declares no unit, so the reader reads it as millimetres and the points
    # come back a thousand times larger: (1000, 0) in the block becomes (0, 1000) mm turned.
    assert (round(x), round(y)) == (0, 1_000_000), text["pts"]
