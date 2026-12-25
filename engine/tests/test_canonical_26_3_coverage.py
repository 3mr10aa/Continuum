"""The canonical drawing's coverage, measured every run: a floor, not a frozen number.

The fixture tests prove the rules on files small enough to read by hand. This one proves them on
the drawing the work is about, and it is written so that an improvement cannot break it: the
number may rise, and only a fall below the floor is red. Freezing today's number would teach
everyone to ignore a red, which is the same failure as a test that passes when its subject is
removed.

Two things are checked on every run: the identity - every geometry primitive is either on a body
or not, so the two must add up to the population - and the floor. A count that does not add up is
wrong whatever its size.

No file, no test: a drawing that is not on this machine is a skip that names the path, never a
pass. The three numbers are warned on every run, because a number that only lives in a report is
a number nobody reads twice.
"""
import os
import warnings
from pathlib import Path

import pytest

from continuum_mcp.core_geometry import read_drawing

CANONICAL = Path(os.environ.get("CONTINUUM_CANONICAL_DWG", "/downloads/26-3.dwg"))

# The floor is the reading on 25 December, after a HATCH record became a region that owns the fill
# it drew: 2,609 before that, 5,890 after, 670 before any of the ties were carried. It may rise.
#
# It came down by 4 once, and the 4 are named: a layer now supplies the thicknesses it repeats
# instead of falling back to a fixed range, seven walls that only the fallback could justify stopped
# being walls, and the four primitives they alone carried - P00377, P00459, P04160, P04161 - moved
# from `in_a_body` to `not_in_a_body`. `primitives` did not move (10,735 before and after) and the
# identity held (5,890 + 4,845 = 5,886 + 4,849 = 10,735), so nothing was lost and nothing was
# invented: four primitives changed owner to nobody. A floor that is lowered without that account
# is a number that follows the work instead of guarding it.
FLOOR = 5886


@pytest.mark.skipif(not CANONICAL.exists(),
                    reason=f"no canonical drawing at {CANONICAL}: set CONTINUUM_CANONICAL_DWG")
def test_the_canonical_drawing_reads_at_least_as_much_geometry_as_the_floor():
    coverage = read_drawing(str(CANONICAL))["model"]["coverage_verdict"]["geometry_coverage"]
    warnings.warn(f"{CANONICAL.name}: in_a_body={coverage['in_a_body']} "
                  f"not_in_a_body={coverage['not_in_a_body']} "
                  f"primitives={coverage['primitives']} ratio={coverage['ratio']}", stacklevel=2)
    # The identity first: two counts that do not add up are two wrong counts.
    assert coverage["in_a_body"] + coverage["not_in_a_body"] == coverage["primitives"], coverage
    assert coverage["in_a_body"] >= FLOOR, (
        f"in_a_body fell to {coverage['in_a_body']}, below the floor of {FLOOR}")
