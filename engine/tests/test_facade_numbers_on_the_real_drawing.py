"""The envelope numbers on Amr's own drawing, guarded instead of quoted in a message.

The rule is tested on a synthetic stack; these are the figures the rule produces on 26-3, the
file the Core page is judged on. A number that lives only in a report can drift with the next
change and nobody notices; a number in the suite cannot.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# The same drawing the reader's own suite reads, by the same variable: 26-3 is Amr's file, it is
# not in this repository, and the numbers below were measured on it. The path used to be
# /home/sandbox/26-3-b.dxf - one machine's home - so the test could not run anywhere and the skip
# said "not on this machine", which hid that it was on no machine at all.
FIXTURES = Path(os.environ.get("CONTINUUM_DXF_FIXTURES", "/downloads"))
DRAWING = FIXTURES / "26-3-fb5024a9.dxf"
pytestmark = pytest.mark.skipif(
    not DRAWING.is_file(),
    reason="26-3 is not in the repository and these are its numbers: this needs a drawing from "
           f"Amr's set. Put 26-3-fb5024a9.dxf in {FIXTURES}, or set CONTINUUM_DXF_FIXTURES to "
           "the folder that holds it")


@pytest.fixture(scope="module")
def model():
    from continuum_mcp.reader import build_model
    return build_model(str(DRAWING))


def test_the_envelope_is_the_four_sides_and_nothing_else(model):
    envelope = [f for f in model["facades"] if f["form"] == "curtain_wall"]
    assert len(envelope) == 4, f"four sides of one building, got {len(envelope)}"
    assert all(round(f["length"]) == 93440 for f in envelope), \
        [round(f["length"]) for f in envelope]
    assert round(sum(f["length"] for f in envelope)) == 373760


def test_opposite_sides_of_one_building_are_one_assembly(model):
    # 1,030 mm on two sides and 230 mm on the other two was the stack swallowing an extra line
    # on half the building: opposite sides cannot differ by 800 mm.
    envelope = [f for f in model["facades"] if f["form"] == "curtain_wall"]
    assert {round(f["thickness"]) for f in envelope} == {1030}, \
        [round(f["thickness"]) for f in envelope]


def test_the_window_assemblies_are_not_called_sides(model):
    details = [f for f in model["facades"] if f["form"] == "facade_detail"]
    assert len(details) == 7, f"seven assemblies standing in the plan, got {len(details)}"
    assert all(f["length"] < 5000 for f in details), [f["length"] for f in details]
    assert round(sum(f["length"] for f in details)) == 14685


def test_the_curtain_primitives_are_either_in_a_surface_or_counted_as_left_over(model):
    counts = model["counts"]
    assert counts["curtain_prims"] == 3944
    assert counts["facade_prims"] == 2947
    assert counts["curtain_prims"] - counts["facade_prims"] == 997
