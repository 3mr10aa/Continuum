"""The level a drawing is of is the drawing's to say, and the reader may not invent one.

The model carried one hard-coded level called "Level 1" and 26-3 is the fourth floor: every sheet
says "Level 4_ D _ Floor Covering Plan" and every sheet code says F04. A name the reader made up
is worse than no name - an engineer reading "Level 1" on a fourth-floor plan has to doubt
everything else on the screen.
"""
from pathlib import Path

from continuum_mcp.core_geometry import read_drawing

CANONICAL = Path("/downloads/26-3.dwg")


def test_the_level_is_named_by_the_sheet_and_says_where_the_name_came_from():
    read = read_drawing(str(CANONICAL))
    model = read.get("model") or read
    levels = model["levels"]
    assert len(levels) == 1, levels
    level = levels[0]
    assert level["name"] == "Level 4", level
    assert level["name_source"] == "sheet_title", level
    assert level["name"] != "Level 1", level


def test_every_declared_level_is_named_by_its_own_source_or_says_it_has_none():
    read = read_drawing(str(CANONICAL))
    model = read.get("model") or read
    declared = model["declared_levels"]
    assert len(declared) == 6, declared
    assert len(model["level_annotations"]) > len(declared), (
        "a count of texts is not a count of levels", len(model["level_annotations"]), len(declared))
    for entry in declared:
        assert entry["name"], entry
        assert entry["name_source"] in ("stated", "none"), entry
        if entry["name_source"] == "none":
            assert entry["name"] == "unnamed_level", entry
