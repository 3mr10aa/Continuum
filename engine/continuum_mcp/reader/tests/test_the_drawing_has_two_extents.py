"""Two extents, two questions, two names.

The primitives' box is where the expanded blocks ended up. The drawing's box is how big the drawing
is. On 26-3 one stray primitive sits 9.4 km from the header's centre, so the primitives' box is
9,472,727.6 x 1,179,236.9 mm while the drawing is 131,780.3 x 151,426.2 mm - a 131.8 x 151.4 m
building. The first was printed as the building's size, and a reader had no way to tell that the
number was about where the blocks sit rather than about the building.

The two are asserted as different numbers, and the stray is named: a box that large has to say what
made it large.
"""

import pytest

pytestmark = pytest.mark.needs_drawing("26-3")


@pytest.fixture
def meta(drawing_path):
    from continuum_mcp.reader import open_drawing

    return open_drawing(str(drawing_path)).meta


def test_the_drawing_and_its_primitives_have_different_extents(meta):
    drawing = meta["extent_of_the_drawing_mm"]
    primitives = meta["extent_of_primitives_mm"]
    # 131.8 x 151.4 m, which is what the header states in metres.
    assert drawing[0] == pytest.approx(131780.3, abs=1.0)
    assert drawing[1] == pytest.approx(151426.2, abs=1.0)
    # The primitives' box is 9.4 km across, and it is not the building.
    assert max(primitives) > 1_000_000.0
    assert max(drawing) < 200_000.0


def test_the_stray_that_makes_the_primitives_box_that_large_is_named(meta):
    outliers = meta["extent_outliers"]
    assert outliers["count"] == 1
    assert outliers["of_primitives"] == 11029
    furthest = outliers["furthest"][0]
    assert furthest["handle"] == "BD7D1"
    assert furthest["distance_from_header_centre"] > 9_000_000.0


def test_every_extent_says_where_it_came_from(meta):
    region_from = meta["extent_region_from"]
    assert "$EXTMIN" in region_from["header"]
    assert "primitives" in region_from["geometry"]
    assert "header's box" in region_from["drawing"]
