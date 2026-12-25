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
    assert len(unhosted) == 8, [(o["id"], o.get("host")) for o in unhosted]
    for opening in unhosted:
        assert opening["host_absent_reason"], opening["id"]
        assert opening["nearest_wall"], opening["id"]
        assert opening["nearest_wall_distance_mm"] > 0, opening["id"]
        assert opening["wall_linework_nearby"] is not None, opening["id"]
    # Two causes, and the payload separates them: the four furthest have no wall line within
    # reach, the four nearest stand beside a wall that does not hold them.
    without_linework = [o for o in unhosted if o["wall_linework_nearby"] == 0]
    assert [o["id"] for o in without_linework] == ["D074", "D075", "D076", "D077"], without_linework
    beside = [o for o in unhosted if o["wall_linework_nearby"] > 0]
    assert [o["id"] for o in beside] == ["D078", "D079", "D080", "D081"], beside
    assert [o["nearest_wall_distance_mm"] for o in beside] == [1540.0, 1540.0, 602.1, 602.1], beside


@pytest.mark.skipif(not CANONICAL.exists(),
                    reason=f"no canonical drawing at {CANONICAL}: set CONTINUUM_CANONICAL_DWG")
def test_a_hosted_opening_carries_no_absent_reason():
    """A reason for having no wall beside a wall is worse than no reason at all."""
    model = read_drawing(str(CANONICAL))["model"]
    hosted = [o for o in model["openings"] if o.get("host")]
    assert hosted, "no hosted openings: the drawing was not read"
    assert [o["id"] for o in hosted if o.get("host_absent_reason")] == []
