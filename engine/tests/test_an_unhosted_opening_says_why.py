"""An opening with no wall says so in the payload, not only in a report.

26-3 has eight unhosted doors and a reader of the model can see the empty host and not the reason.
Four are drawn where the file has no wall line at all and four stand 602-1,540 mm from a wall too
short to hold them, so the count of 8 has two causes and each door carries its own.
"""
import os
from pathlib import Path

import pytest

from continuum_mcp.core_geometry import read_drawing

CANONICAL = Path(os.environ.get("CONTINUUM_CANONICAL_DWG", "/downloads/26-3.dwg"))


@pytest.mark.skipif(not CANONICAL.exists(),
                    reason=f"no canonical drawing at {CANONICAL}: set CONTINUUM_CANONICAL_DWG")
def test_every_unhosted_opening_names_the_wall_it_missed_and_why():
    model = read_drawing(str(CANONICAL))["model"]
    unhosted = [o for o in model["openings"] if not o.get("host")]
    # 11, not 8: the eight that never had a wall, plus three (D006, D011, D100) that named a
    # wall the final wall list does not have. A host pointing at nothing read as hosted to every
    # counter that trusted it, and the three were never checked for a reason because they were
    # not counted as unhosted at all.
    assert len(unhosted) == 11, [(o["id"], o.get("host")) for o in unhosted]
    for opening in unhosted:
        assert opening["host_absent_reason"], opening["id"]
    # The eight that never had a wall also carry the wall they missed and how far it is. The
    # three that named a wall that is not there cannot: the wall they named is not in the list,
    # and a nearest wall would be a different wall than the one they meant.
    for opening in unhosted:
        if opening["wall_linework_nearby"] is None:
            continue
        assert opening["nearest_wall"], opening["id"]
        assert opening["nearest_wall_distance_mm"] > 0, opening["id"]
    # Two causes, and the payload separates them: the four furthest have no wall line within
    # reach, the four nearest stand beside a wall that does not hold them.
    # The eight that never had a wall, by the id the payload gives them now: the ids moved when
    # the wall list moved, so the ids are the payload's, not the ones an older run printed.
    never_had_a_wall = [o for o in unhosted if o["wall_linework_nearby"] is not None]
    assert [o["id"] for o in never_had_a_wall] == ["D102", "D103", "D104", "D105",
                                                   "D106", "D107", "D108", "D109"], never_had_a_wall
    without_linework = [o for o in never_had_a_wall if o["wall_linework_nearby"] == 0]
    assert [o["id"] for o in without_linework] == ["D102", "D103", "D104", "D105"], without_linework
    beside = [o for o in never_had_a_wall if o["wall_linework_nearby"] > 0]
    assert [o["id"] for o in beside] == ["D106", "D107", "D108", "D109"], beside
    assert [o["nearest_wall_distance_mm"] for o in beside] == [1540.0, 1540.0, 602.1, 602.1], beside
    # And the three that named a wall that is not there, named here so they cannot go quiet.
    named_a_missing_wall = [o for o in unhosted if o["wall_linework_nearby"] is None]
    assert [o["id"] for o in named_a_missing_wall] == ["D006", "D011", "D100"], named_a_missing_wall


@pytest.mark.skipif(not CANONICAL.exists(),
                    reason=f"no canonical drawing at {CANONICAL}: set CONTINUUM_CANONICAL_DWG")
def test_a_hosted_opening_carries_no_absent_reason():
    """A reason for having no wall beside a wall is worse than no reason at all."""
    model = read_drawing(str(CANONICAL))["model"]
    hosted = [o for o in model["openings"] if o.get("host")]
    assert hosted, "no hosted openings: the drawing was not read"
    assert [o["id"] for o in hosted if o.get("host_absent_reason")] == []
