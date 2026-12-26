"""A wrong unit is not a size, and a small drawing is not a wrong unit.

museum-1 declares inches and reads 3.13 m across with 51,945 line entities in it: a museum three
metres wide, reported as a size. The unit was read from the header, so nothing in the resolution
looked wrong - the number only becomes impossible when it is compared with what it describes.

The guard is on the output, and it has to leave a real small drawing alone: column_placement is
4.93 m across and that is what a column detail is.
"""

import pytest


@pytest.mark.needs_drawing("museum")
def test_a_three_metre_museum_is_not_reported_as_a_size(drawing_path):
    from continuum_mcp.reader import open_drawing

    meta = open_drawing(str(drawing_path)).meta
    assert meta["span_m"] is None
    assert "unit_unresolved" in meta["unit_unresolved"]
    assert "3.13 m" in meta["unit_unresolved"]
    assert meta["span_m_if_the_unit_were_right"] == pytest.approx(3.13, abs=0.01)
    assert meta["span_all_primitives_m"] is not None


@pytest.mark.needs_drawing("column-placement")
def test_a_column_detail_stays_a_column_detail(drawing_path):
    from continuum_mcp.reader import open_drawing

    meta = open_drawing(str(drawing_path)).meta
    assert meta["unit_unresolved"] is None
    assert meta["span_m"] == pytest.approx(4.93, abs=0.01)
