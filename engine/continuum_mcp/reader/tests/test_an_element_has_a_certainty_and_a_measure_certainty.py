"""One field answers one question: is it there, and how much of its size does the drawing state.

`certainty` was carrying both questions, so a symbol drawn inside a wall could only be called
observed or derived, never both - and whichever word was chosen, the other question was answered
wrong in silence. On eval2-13 that is 172 openings whose existence is observed and whose width is
derived, on 13 walls.

The two fields are separate: `certainty` for existence, `measure_certainty` for the size. Neither
is promoted from the other, and a measure the drawing does not state is named `unknown` with its
reason instead of being left as a number nobody read.
"""

import pytest

pytestmark = pytest.mark.needs_drawing("26-3")


@pytest.fixture
def model(drawing_path):
    from continuum_mcp.reader.model import build_model

    return build_model(str(drawing_path))


def test_every_opening_carries_both_answers(model):
    assert model["openings"], "the fixture drawing has openings"
    for opening in model["openings"]:
        assert opening["certainty"] in ("observed", "derived", "inferred", "assumed"), opening["id"]
        measure = opening["measure_certainty"]
        assert set(measure) == {"width", "height", "height_reason"}, opening["id"]


def test_a_gap_the_walls_state_measures_its_own_width_and_a_symbol_does_not(model):
    # 26-3: 83 openings are the gap between two wall bodies - the walls state the width - and 26
    # are a symbol drawn inside a wall, which states that it is there and nothing about its width.
    by_existence = {}
    for opening in model["openings"]:
        by_existence.setdefault(opening["certainty"], set()).add(
            opening["measure_certainty"]["width"])
    assert by_existence["observed"] == {"measured", "derived"}, by_existence
    widths = [opening["measure_certainty"]["width"] for opening in model["openings"]]
    assert widths.count("measured") == 83, widths.count("measured")
    assert widths.count("derived") == 26


def test_a_height_no_one_drew_is_unknown_and_says_so(model):
    for opening in model["openings"]:
        assert opening["measure_certainty"]["height"] == "unknown"
        assert "no height is drawn" in opening["measure_certainty"]["height_reason"]


def test_a_wall_states_its_thickness_and_the_basis_travels_with_it(model):
    assert model["walls"]
    for wall in model["walls"]:
        measure = wall["measure_certainty"]
        assert measure["thickness"] in ("measured", "assumed"), wall["id"]
        assert measure["thickness_basis"], wall["id"]
