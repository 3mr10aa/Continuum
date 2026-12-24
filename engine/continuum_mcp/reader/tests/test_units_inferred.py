# SPDX-License-Identifier: GPL-3.0-or-later
"""A file that declares no unit and whose walls decide nothing must not be read at 1 mm silently.

12-.dwg is drawn in metres and declares nothing: read at 1 mm per unit, the whole drawing is
193 mm across and every wall in it is 0.2 "mm" thick, so the 50-600 mm band could never pair one.
Nothing about that reading looks wrong on the page - 413 pairs at a median 53 mm came out of the
whole file - which is why the unit has to be named rather than assumed.

Two outcomes, both named: one unit gives the drawing a building's size and is applied with its
evidence; more than one does and no unit is applied, so the page says the unit is unknown.
"""
from __future__ import annotations

import ezdxf
import pytest

from continuum_mcp.reader import build_model, open_drawing


def _plan(path, width, height, wall_pairs=((0.0, 0.0, 0.2), (0.0, 4.0, 0.2))):
    """A DXF with no declared unit: a rectangle and `wall_pairs` of parallel lines `gap` apart."""
    doc = ezdxf.new("R12", setup=False)
    msp = doc.modelspace()
    msp.add_line((0.0, 0.0), (width, 0.0))
    msp.add_line((0.0, height), (width, height))
    msp.add_line((0.0, 0.0), (0.0, height))
    msp.add_line((width, 0.0), (width, height))
    for x, y, gap in wall_pairs:
        msp.add_line((x, y), (x + 3.0, y))
        msp.add_line((x, y + gap), (x + 3.0, y + gap))
    doc.saveas(str(path))
    return str(path)


def test_a_size_that_names_one_unit_is_read_in_that_unit(tmp_path):
    """7 units across with a 7 unit longest line: a 7 m room, and no other unit fits."""
    path = _plan(tmp_path / "seven-units.dxf", 7.0, 4.0)
    drawing = open_drawing(path)
    units = drawing.meta["units_detail"]
    assert units["source"] == "geometry_extents"
    assert units["inferred_unit"] == "metre"
    assert units["applied_mm"] == 1000.0
    assert "7 m across" in units["choice_reason"]
    # The scale is applied, not just reported: 0.2 units is a 200 mm wall only after it.
    model = build_model(path)
    assert model["counts"]["walls"] >= 2


def test_a_size_that_fits_two_units_says_the_unit_is_unknown(tmp_path):
    """193 units across: 193 m and 59 m are both a building, so the file does not say which."""
    path = _plan(tmp_path / "ambiguous.dxf", 193.0, 77.0)
    drawing = open_drawing(path)
    units = drawing.meta["units_detail"]
    assert units["source"] == "unit_unknown"
    assert units.get("inferred_unit") is None
    assert units["applied_mm"] == 1.0            # nothing was applied on a guess
    assert set(units.get("geometry_candidates") or ()) == {"foot", "metre"}
    assert any("the unit is unknown" in note for note in drawing.notes)
    # The model is still built, and what it counts is counted in the file's own units: the two
    # long sides of the 193 x 77 rectangle pair at 77 "mm" and are read as walls. That is the
    # point of naming the unit rather than refusing: the page can say "this is 77 units apart
    # and I do not know what a unit is", which a person can act on.
    model = build_model(path)
    assert model["counts"]["walls"] == 2


@pytest.mark.needs_drawing("26-3")
def test_a_declared_unit_is_never_overruled_by_the_size(drawing_path):
    """26-3 declares metres and the walls confirm it: 187 walls, source is the header."""
    drawing = open_drawing(str(drawing_path))
    units = drawing.meta["units_detail"]
    assert units["source"] == "file_header"
    assert units["applied_mm"] == 1000.0
