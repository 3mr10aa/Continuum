"""A flight is linked to the levels drawn beside it, and never given a rise it was not told.

A stair's bbox is planar, so there is no top of it to match to an elevation; the drawing's own
level marks beside the flight are the evidence. The rise is taken only when exactly two levels
sit beside it and the step over its treads is a riser a stair can have - and a flight that cannot
be linked is named in `stairs_unlinked`, not dropped and not given 175 mm.
"""
from pathlib import Path

from continuum_mcp.core_geometry import read_drawing

TWO = Path(__file__).parent / "fixtures" / "stair_with_two_levels.dxf"
THREE = Path(__file__).parent / "fixtures" / "stair_with_three_levels.dxf"


def test_two_levels_beside_the_flight_give_it_a_rise():
    # `read_drawing` is the call the product makes; the model is the payload the renderer reads.
    model = read_drawing(str(TWO))["model"]
    assert len(model["stairs"]) == 1, model["stairs"]
    stair = model["stairs"][0]
    assert stair["treads"] == 12, stair
    assert stair["levels_beside_mm"] == [0.0, 2880.0], stair
    assert stair["rise_mm"] == 2880.0, stair
    assert stair["to_level_mm"] == 2880.0, stair
    assert stair["rise_source"] == "drawing", stair
    assert model["stairs_unlinked"] == [], model["stairs_unlinked"]


def test_three_marks_do_not_say_which_two_are_the_ends():
    model = read_drawing(str(THREE))["model"]
    stair = model["stairs"][0]
    assert len(stair["levels_beside_mm"]) == 3, stair
    assert stair["rise_mm"] is None, stair
    assert stair["rise_source"] == "absent", stair
    assert "3 level mark" in stair["rise_reason"], stair["rise_reason"]
    assert [row["id"] for row in model["stairs_unlinked"]] == [stair["id"]], model["stairs_unlinked"]


def test_the_canonical_drawing_says_which_flights_it_cannot_place():
    """26-3 draws four flights and marks six levels beside every one of them.

    None of the six is a pair of ends: 18,000 mm over 31 treads is a 581 mm riser and 1,500 mm is
    48 mm. So all four are named in `stairs_unlinked` with the reason, and none is given a rise.
    """
    import os
    from pathlib import Path as _Path

    canonical = _Path(os.environ.get("CONTINUUM_CANONICAL_DWG", "/downloads/26-3.dwg"))
    if not canonical.exists():
        import pytest

        pytest.skip(f"no canonical drawing at {canonical}: set CONTINUUM_CANONICAL_DWG")
    model = read_drawing(str(canonical))["model"]
    assert len(model["stairs"]) == 4, len(model["stairs"])
    for stair in model["stairs"]:
        assert stair["treads"] == 31, stair
        assert stair["levels_beside_mm"] == [-200.0, 0.0, 16430.0, 16500.0, 17930.0, 18000.0], stair
        assert stair["rise_mm"] is None and stair["to_level_mm"] is None, stair
        assert stair["rise_source"] == "absent", stair
    assert [row["id"] for row in model["stairs_unlinked"]] == ["S001", "S002", "S003", "S004"]
