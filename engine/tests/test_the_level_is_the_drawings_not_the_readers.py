"""The level a drawing is of is the drawing's to say, and the reader may not invent one.

The model carried a hard-coded level called "Level 1" and 26-3 is the fourth floor: every sheet
says "Level 4_ D _ Floor Covering Plan" and every sheet code says F04. A name the reader made up
is worse than no name - an engineer reading "Level 1" on a fourth-floor plan has to doubt
everything else on the screen.

The fixture is a DXF in the repository, not a DWG on a downloads folder: a test that needs a
converter the repository does not carry is an environment check, not a test.
"""
from pathlib import Path

from continuum_mcp.core_geometry import read_drawing

FIXTURE = Path(__file__).parent / "fixtures" / "level-4-plan.dxf"


def _model():
    read = read_drawing(str(FIXTURE))
    return read.get("model") or read


def test_the_level_is_named_by_the_sheet_and_says_where_the_name_came_from():
    levels = _model()["levels"]
    assert len(levels) == 1, levels
    level = levels[0]
    assert level["name"] == "Level 4", level
    assert level["name_source"] == "sheet_title", level
    assert level["name"] != "Level 1", level


def test_every_declared_level_is_named_by_its_own_source_or_says_it_has_none():
    model = _model()
    declared = model["declared_levels"]
    assert len(declared) == 6, declared
    assert len(model["level_annotations"]) >= len(declared), (
        "a count of texts is not a count of levels",
        len(model["level_annotations"]), len(declared))
    for entry in declared:
        assert entry["name"], entry
        assert entry["name_source"] in ("stated", "none"), entry
        if entry["name_source"] == "none":
            assert entry["name"] == "unnamed_level", entry
    assert sorted(entry["elevation_mm"] for entry in declared) == [
        -200.0, 0.0, 16430.0, 16500.0, 17930.0, 18000.0], declared


def test_the_fixture_needs_nothing_this_repository_does_not_carry():
    # A DWG fixture would need LibreDWG's dwg2dxf on the machine, and a test that only runs where
    # that converter is installed is a test of the machine. The fixture is plain DXF text.
    assert FIXTURE.exists(), FIXTURE
    assert FIXTURE.read_text().lstrip().startswith("0"), "the fixture is not DXF text"
    assert "SECTION" in FIXTURE.read_text()
