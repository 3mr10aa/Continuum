"""The bays are the facade's own arithmetic.

A facade read as a list of bays is only a facade if the panels between them plus the openings they
leave add up to the extent, end to end. 26-3's 36 bays are 32 glazed and 4 with nothing drawn, and
the 4 are the corner zones where two facades meet: a bay that says "nothing_drawn" and nothing else
reads like a gap in the reading, so each one states why nothing is drawn in it.

The count is kept honest by the relation, not by the number: a bay dropped or double counted moves
`opening_sum_mm` and the extent stops agreeing with the panels.
"""

import pytest

pytestmark = pytest.mark.needs_drawing("26-3")


@pytest.fixture
def counts(drawing_path):
    from continuum_mcp.reader.model import build_model

    return build_model(str(drawing_path))["counts"]


def test_the_bays_add_up_to_the_facade_they_were_read_from(counts):
    bays = counts["facade_bays"]
    assert bays["count"] == 36
    assert bays["by_kind"] == {"glazed": 32, "nothing_drawn": 4}
    assert bays["opening_sum_mm"] == 115440.0
    assert counts["facade_solid_mm"] == 256720.0
    assert counts["facade_extent_mm"] == 372160.0
    # Panels plus openings is the extent: the relation a wrong number cannot satisfy.
    assert counts["facade_solid_mm"] + bays["opening_sum_mm"] == counts["facade_extent_mm"]


def test_every_bay_says_where_it_is_and_why_it_has_no_window(counts):
    bays = counts["facade_bays"]["named"]
    assert len(bays) == 36
    for bay in bays:
        assert bay["line"] and bay["pitch_mm"] > 0
        assert bay["opening_kind_reason"]
        assert bay["roles"], "a bay names the layers it was read from"
    unglazed = [bay for bay in bays if bay["opening_kind"] == "nothing_drawn"]
    assert len(unglazed) == 4
    # The four are the corner zones, and their length is the corner's own 6,940 mm.
    assert all(bay["opening_mm"] == 6940.0 for bay in unglazed)
    assert all("corner" in bay["opening_kind_reason"] for bay in unglazed)
    # One bay per side per corner: four sides, one corner each.
    assert len({bay["line"] for bay in unglazed}) == 4
