# SPDX-License-Identifier: GPL-3.0-or-later
"""Every entity type ezdxf can hand over is converted, or counted with a reason.

A converter that drops what it does not know reads a drawing as smaller than it is, and the
numbers after it are numbers about the converter rather than about the file. This test writes a
drawing that carries the types a plan uses - lines, polylines, arcs, circles, an ellipse, a
spline, points, a SOLID, a 3DFACE, a hatch, text, mtext, a block reference with an attribute, a
dimension, a leader - and one type that cannot be geometry (a wipeout), and then checks:

  * every one of them arrives as a primitive of the right type;
  * the SOLID's corners are in outline order (ezdxf's order, not the group codes');
  * the attribute is one text and the field template is not drawn;
  * the wipeout is counted with its reason instead of disappearing;
  * the unit comes from the file and says where it came from.
"""
from __future__ import annotations

import ezdxf
import pytest

from continuum_mcp.reader import ezdxf_convert


@pytest.fixture
def drawing(tmp_path):
    doc = ezdxf.new("R2000", setup=True)
    doc.header["$INSUNITS"] = 4  # millimetres
    for name in ("WALL", "TEXT", "HATCH", "MASK"):
        doc.layers.add(name, color=7)
    msp = doc.modelspace()
    msp.add_line((0, 0), (5000, 0), dxfattribs={"layer": "WALL"})
    msp.add_lwpolyline([(0, 0), (0, 3000), (5000, 3000)], dxfattribs={"layer": "WALL"})
    msp.add_arc((1000, 1000), 500, 0, 90)
    msp.add_circle((2000, 2000), 250)
    msp.add_ellipse((3000, 1000), major_axis=(500, 0), ratio=0.5)
    msp.add_spline([(0, 4000), (1000, 4500), (2000, 4000)])
    msp.add_point((100, 100))
    msp.add_solid([(0, 0), (1000, 0), (0, 600), (1000, 600)])
    msp.add_3dface([(0, 0, 0), (100, 0, 0), (100, 100, 0), (0, 100, 0)])
    hatch = msp.add_hatch(color=7, dxfattribs={"layer": "HATCH"})
    hatch.paths.add_polyline_path([(0, 0), (2000, 0), (2000, 2000), (0, 2000)], is_closed=True)
    msp.add_text("GROUND FLOOR", dxfattribs={"layer": "TEXT", "height": 200})
    msp.add_mtext("NOTE ONE", dxfattribs={"layer": "TEXT"})
    block = doc.blocks.new("DOORTAG")
    attdef = block.add_attdef("TAG", (0, 0), dxfattribs={"height": 200})
    attdef.dxf.text = "TEMPLATE"
    block.add_line((0, 0), (0, 900))
    insert = msp.add_blockref("DOORTAG", (3000, 3000))
    insert.add_attrib("TAG", "D-01", (0, 0), dxfattribs={"height": 200})
    msp.add_linear_dim(base=(0, -500), p1=(0, 0), p2=(5000, 0)).render()
    msp.add_leader([(0, 0), (500, 500), (1000, 500)])
    msp.add_wipeout([(0, 0), (100, 0), (100, 100)], dxfattribs={"layer": "MASK"})
    path = tmp_path / "everything.dxf"
    doc.saveas(str(path))
    return str(path)


def test_every_type_that_was_drawn_arrives(drawing):
    read = ezdxf_convert.read_with_ezdxf(drawing)
    types = set(read["counts"]["types"])
    for expected in ("line", "poly", "arc", "circle", "point", "text", "insert", "dimension",
                     "leader", "face"):
        assert expected in types, (expected, sorted(types))
    assert read["counts"]["types"]["line"] >= 2  # the line, and the block's line
    assert read["counts"]["types"]["poly"] >= 4  # the polyline, the ellipse, the spline, the hatch
    assert read["counts"]["types"]["text"] == 3  # TEXT, MTEXT, and the one attribute


def test_the_solid_is_a_quadrilateral_and_not_a_bowtie(drawing):
    read = ezdxf_convert.read_with_ezdxf(drawing)
    solid = [e for e in read["entities"] if e.get("solid")][0]
    assert len(solid["pts"]) == 4
    total = 0.0
    for index, (x1, y1) in enumerate(solid["pts"]):
        x2, y2 = solid["pts"][(index + 1) % 4]
        total += x1 * y2 - x2 * y1
    assert abs(total) / 2.0 == pytest.approx(1000.0 * 600.0, rel=1e-6)


def test_the_field_template_is_not_drawn_and_the_filled_value_is(drawing):
    read = ezdxf_convert.read_with_ezdxf(drawing)
    texts = [e["text"] for e in read["entities"] if e["type"] == "text"]
    assert "D-01" in texts
    assert "TEMPLATE" not in texts, "the ATTDEF default is a template, not a value"


def test_what_cannot_be_geometry_is_counted_with_its_reason(drawing):
    read = ezdxf_convert.read_with_ezdxf(drawing)
    assert read["unsupported"].get("WIPEOUT") == 1
    assert "mask" in read["unsupported_reasons"]["WIPEOUT"]
    assert read["counts"]["unsupported_total"] == sum(read["unsupported"].values())


def test_the_unit_comes_from_the_file_and_says_so(drawing):
    read = ezdxf_convert.read_with_ezdxf(drawing)
    assert read["units"]["factor_to_mm"] == 1.0
    assert read["units"]["source"].startswith("$INSUNITS=4"), read["units"]["source"]


def test_an_approximated_curve_says_it_is_approximated(drawing):
    read = ezdxf_convert.read_with_ezdxf(drawing)
    approximated = [e for e in read["entities"] if e.get("approximated")]
    assert approximated, "the ellipse and the spline are approximations and must say so"
    assert all("tolerance" in e["approximated"] or "flattened" in e["approximated"]
               for e in approximated)
