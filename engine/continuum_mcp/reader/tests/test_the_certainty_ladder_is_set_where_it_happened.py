"""The certainty ladder is set where the reading happened, and nothing is promoted.

`observed / derived / inferred / assumed / approved` was a name in the payload and nothing else: every
opening said `observed`, and no number ever said it was inferred. A ladder that exists as a word is
decoration; a ladder that is set at the point of reading says how much each number is worth.

On 26-3: a wall is derived (it exists because two faces were paired, not because the file says
"wall"), 83 openings are observed (a gap the walls state) and 26 are derived, the level's name is
inferred from the sheet's title, the unit is observed because the file declares it, and nothing is
approved - approval is a person's act and no reading can reach it.
"""

import pytest

pytestmark = pytest.mark.needs_drawing("26-3")


@pytest.fixture
def certainty(drawing_path):
    from continuum_mcp.reader.model import build_model

    return build_model(str(drawing_path))["counts"]["certainty"]


def test_the_ladder_is_the_five_rungs(certainty):
    assert certainty["ladder"] == ["observed", "derived", "inferred", "assumed", "approved"]
    assert certainty["rule"].startswith("a rung is set where the reading happened")
    assert certainty["approved"] == 0


def test_each_number_sits_on_the_rung_the_reading_put_it_on(certainty):
    # A wall is derived: two faces were paired, the file does not say "wall".
    assert certainty["walls"] == {"derived": 220}
    # Openings: 83 gaps the walls state, 26 read through their symbols.
    assert certainty["openings"] == {"observed": 83, "derived": 26}
    # The level's name comes off the sheet's title, so it is inferred and says so.
    assert certainty["levels"] == {"inferred": 1}
    # The unit is declared by the file, so it is observed.
    assert certainty["unit"] == {"observed": 1}


def test_the_rungs_add_up_to_the_numbers_they_describe(certainty):
    assert sum(certainty["openings"].values()) == 109
    assert sum(certainty["walls"].values()) == 220
