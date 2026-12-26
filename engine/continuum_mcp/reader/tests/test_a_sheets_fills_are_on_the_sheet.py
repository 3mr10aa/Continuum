"""A fill drawn on a sheet belongs to that sheet.

Sheet A01 draws six fills and read as drawing none of them: a HATCH record in this file carries no
layout name (410), so every fill in the drawing said it belonged to no sheet while the boundary
primitive it emitted knew the sheet it was drawn on. The fill takes the place of its own boundary -
the same chain that places a primitive, not a second rule.

Nothing counted wrong: `records` read 262 and `with_a_boundary` read 230 either way. What was
missing was the sheet, so a per-sheet quantities table had nothing to put on A01.
"""

import pytest

pytestmark = pytest.mark.needs_drawing("26-3")

A01 = "AA4-F04-A01_100"


def _regions(drawing):
    hatch = getattr(drawing, "hatch", None) or (drawing.meta or {}).get("hatch") or {}
    return hatch.get("regions") or []


def test_a01s_six_fills_are_on_a01(drawing_path):
    from continuum_mcp.reader.drawing import open_drawing

    on_a01 = [region for region in _regions(open_drawing(str(drawing_path)))
              if region.get("layout") == A01]
    assert len(on_a01) == 6
    assert all(region.get("loops") for region in on_a01), "a fill on the sheet states its boundary"
    # A fill placed by its own boundary is placed by the boundary's handle, not by a second rule.
    assert {region.get("handle") for region in on_a01} == {
        handle.split("/")[0] for region in on_a01
        for handle in region.get("boundary_handles") or ()}


def test_the_areas_carry_the_sheet_they_are_drawn_on(drawing_path):
    from continuum_mcp.reader.drawing import open_drawing
    from continuum_mcp.reader.plan import _concrete_areas

    drawing = open_drawing(str(drawing_path))
    by_handle = {region.get("handle"): region for region in _regions(drawing)}
    on_a01 = [area for area in _concrete_areas(drawing) if area.get("sheet") == A01]
    assert len(on_a01) == 6
    # The sheet is the record's own, not one looked up for it afterwards: an area that only knows
    # its sheet because something else found it is a sheet the record does not have.
    assert all(by_handle[area["hatch"]].get("layout") == A01 for area in on_a01)
    # Six fills on A01 are a number; the same six on another sheet are not this number.
    assert sum(area["area_exact"] for area in on_a01) == pytest.approx(158.8591, abs=1e-3)
    assert all(area.get("space") == "paper" for area in on_a01)
