"""The certainty ladder is set where the reading happened, and nothing is promoted.

`observed / derived / inferred / assumed / approved` was a name in the payload and nothing else: every
opening said `observed`, and no number ever said it was inferred. A ladder that exists as a word is
decoration; a ladder that is set at the point of reading says how much each number is worth.

On 26-3: a wall is derived (it exists because two faces were paired, not because the file says
"wall"), all 109 openings are observed - 83 are a gap the walls state and 26 are a symbol the file
draws inside a wall - the level's name is inferred from the sheet's title, the unit is observed
because the file declares it, and nothing is approved - approval is a person's act and no reading
can reach it.

The 26 used to be counted derived. The table that turned a reading's word into a rung did not carry
the word "observed", so an opening whose reading said observed fell to the default and was counted
derived - the count said derived about a reading that said observed. The table now carries every
rung the readings use, and the payload and the count read it from the same place.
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
    # Openings: 83 gaps the walls state, 26 symbols the file draws inside a wall. Both are read
    # off the file, so both are observed; the count used to call the 26 derived because its table
    # had no entry for the word their reading used.
    assert certainty["openings"] == {"observed": 109}
    # The level's rung lives on the level, where the name was decided: the sheet's title is
    # inferred, and the plan cannot see it, so a rung in the counts would be one entry point
    # computing what the other cannot.
    assert "levels" not in certainty
    # The unit is declared by the file, so it is observed.
    assert certainty["unit"] == {"observed": 1}


def test_the_levels_name_is_inferred_because_it_came_off_the_sheet(drawing_path):
    from continuum_mcp.reader.model import build_model

    levels = build_model(str(drawing_path))["levels"]
    assert len(levels) == 1
    assert levels[0]["name_source"] == "sheet_title"
    assert levels[0]["certainty"] == "inferred"


def test_the_rungs_add_up_to_the_numbers_they_describe(certainty):
    assert sum(certainty["openings"].values()) == 109
    assert sum(certainty["walls"].values()) == 220
