"""A fill's area is never rounded into being absent.

The area was rounded to one decimal, so 27 of 26-3's fills read as a measured 0.0: a 0.0093 unit
fill became no fill at all. That is an absent value written as a measured one, and the sum could not
see it because the exact value was still in the record.

The area is carried at three decimals, and a loop that truly encloses nothing says so rather than
carrying a zero. The test is on the smallest fill the drawing has, because that is the one the
rounding could erase.
"""

import pytest

pytestmark = pytest.mark.needs_drawing("26-3")


@pytest.fixture
def areas(drawing_path):
    from continuum_mcp.reader.drawing import open_drawing
    from continuum_mcp.reader.plan import _concrete_areas

    return _concrete_areas(open_drawing(str(drawing_path)))


def test_no_fill_is_rounded_into_being_absent(areas):
    assert len(areas) == 217
    assert [a for a in areas if a["area"] == 0] == [], "a rounded zero is not a measurement"
    assert [a for a in areas if a["area"] is None] == [], "this drawing has no degenerate loop"
    smallest = min(a["area"] for a in areas)
    # 0.008 in the file's own units, and at one decimal it was 0.0.
    assert smallest == pytest.approx(0.008, abs=1e-6)
    assert all(a["area_absent_reason"] is None for a in areas)


def test_a_loop_that_encloses_nothing_has_no_area(drawing_path):
    """A collinear loop is 0 in the measurement and absent in the record, with the reason."""
    from continuum_mcp.reader.plan import _loop_area

    collinear = [[(0.0, 0.0), (1.0, 0.0), (2.0, 0.0), (3.0, 0.0)]]
    assert _loop_area(collinear) == 0.0
    # The record turns that into null and a reason rather than a measured zero.
    from continuum_mcp.reader.drawing import open_drawing
    from continuum_mcp.reader.plan import _concrete_areas

    for area in _concrete_areas(open_drawing(str(drawing_path))):
        assert (area["area"] is None) == (area["area_exact"] == 0.0)


def test_the_total_is_summed_from_the_exact_areas(areas):
    """Rounding happens at the display, not in the sum."""
    exact = sum(a["area_exact"] for a in areas)
    rounded_sum = sum(a["area"] for a in areas)
    assert exact == pytest.approx(997.0075, abs=1e-3)
    assert exact != rounded_sum, "the sum of rounded rows is not the sum, and the payload carries both"
