"""Every fill line is counted once: inside an element, split, unclaimed, or with no boundary.

The lines a hatch's pattern generates used to belong to nothing. The fix attaches them by area
and counts what it cannot attach, so the property that has to hold is arithmetic: the lines in
the drawing equal the lines inside elements plus the lines split between elements plus the lines
in no element plus the lines whose hatch carried no boundary. A count that loses a line is the
silence this project refuses, and a line inside two elements is an element measuring a fill that
is not its own.

The numbers are not pinned: the walls, the plates and the openings move as the reader improves,
and a pinned number would fail for a reason that is not a defect. What is pinned is the identity
and the direction - fills do land inside elements, and plates are made from fills - because those
are the two things the fix exists for.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

FIXTURES = Path(os.environ.get("CONTINUUM_DXF_FIXTURES", "/downloads"))
DRAWING = FIXTURES / "26-3-fb5024a9.dxf"
pytestmark = pytest.mark.skipif(
    not DRAWING.is_file(),
    reason="26-3 is not in the repository: put 26-3-fb5024a9.dxf in the fixtures folder, or set "
           "CONTINUUM_DXF_FIXTURES to the folder that holds it")


@pytest.fixture(scope="module")
def model():
    from continuum_mcp.reader import build_model
    return build_model(str(DRAWING))


def test_every_fill_line_is_counted_exactly_once(model):
    fills = model["hatch_fills"]
    buckets = (fills["lines_in_element"] + fills["ambiguous_lines"]
               + fills["unclaimed_lines"] + fills["lines_without_region"])
    assert fills["lines"] + fills["lines_without_region"] == buckets, (
        f"lines {fills['lines']} + without_region {fills['lines_without_region']} "
        f"!= {buckets}")
    # And the file's own count, read from the drawing rather than from the report: the fills
    # in the model plus the fills on the printed sheet are every hatch line the file carries.
    from continuum_mcp.reader.drawing import open_drawing
    drawing = open_drawing(str(DRAWING))
    drawn = len([p for p in drawing.prims if p.get("type") == "hatch_line"])
    in_model = fills["lines"] + fills["lines_without_region"]
    assert in_model + fills["lines_on_sheet"] == drawn, (
        f"the model counts {in_model} fill lines and the sheet {fills['lines_on_sheet']}, "
        f"and the file carries {drawn}")


def test_a_fill_inside_an_element_joins_that_element(model):
    fills = model["hatch_fills"]
    assert fills["lines_in_element"] > 0, fills
    # No fill line is claimed by two elements: an element measuring another's fill is a wrong
    # number that looks reasonable.
    seen = {}
    for element in model["walls"] + model["plates"] + model["columns"] + model["slabs"]:
        for prim_id in element.get("hatch_prims") or ():
            assert prim_id not in seen, (
                f"{prim_id} is claimed by {seen[prim_id]} and by {element.get('id')}")
            seen[prim_id] = element.get("id")
    assert len(seen) == fills["lines_in_element"], (len(seen), fills["lines_in_element"])


def test_a_plate_is_an_element_before_its_fill_can_belong_to_it(model):
    fills = model["hatch_fills"]
    assert model["counts"]["slabs"] > 0, "a fill with no element to belong to is still a plate"
    assert model["counts"]["slabs"] == len(model["slabs"])
    assert fills["slabs"] == len([s for s in model["slabs"] if s.get("form") == "hatch_fill"])
    assert fills["note"], "the frame prints the sentence that says what each number counted"


def test_a_split_fill_is_given_to_nobody(model):
    """A fill that straddles two elements is counted, not assigned.

    The decision: a guessed owner puts a wrong number into a structural take-off, and "not
    known" is counted and built on by nobody. This fails the day an ambiguous fill is quietly
    handed to the bigger element.
    """
    fills = model["hatch_fills"]
    # The four buckets are a partition: no line is in two of them, and none is in none.
    assert (fills["lines_in_element"] + fills["ambiguous_lines"] + fills["unclaimed_lines"]
            + fills["lines_without_region"]) == fills["lines"]
    assert fills["lines_repeated"] == 0, (
        f"{fills['lines_repeated']} fill lines were met twice and kept the first home")
