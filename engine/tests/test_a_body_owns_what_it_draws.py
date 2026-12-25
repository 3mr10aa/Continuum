"""A body owns the primitives it is drawn with, at the depth the file draws them.

Two ways a body's own geometry was counted as belonging to nothing:

* A wall is drawn as two faces and the space between them is filled. `plan._wall_hatches` ties
  that fill to the wall it sits inside, and `model` rebuilds each wall as a hand-written list of
  keys - so the tie was made and dropped one function later. `hatch_prims` is the field that
  carries it; the fill is the wall's, not geometry on no body.
* The fill is clipped at the wall's end, so its line runs from inside the wall to past the end.
  Asking for every point to fall inside the wall's axis-aligned box dropped it, and the box was
  not the wall's band at all on a wall that does not run with the axes.
* A column is drawn as one block reference and the block's primitives. A primitive's `parent`
  names the block reference by its handle, and the walk that collects descendants has to key on
  that handle: keyed on primitive ids it reached nothing, and a column owned one shape.

The fixture is a two-wall plan with one filled wall and one column drawn as a block, so both
facts are visible in a file small enough to read by hand.
"""
from pathlib import Path

from continuum_mcp.core_geometry import read_drawing

FIXTURE = Path(__file__).parent / "fixtures" / "hatched_wall_and_block_column.dxf"


def _model():
    return read_drawing(str(FIXTURE))["model"]


def test_a_wall_names_the_fill_drawn_inside_it():
    walls = _model()["walls"]
    filled = [w for w in walls if w.get("hatch_prims")]
    assert filled, ("no wall in the model names the fill drawn inside it: the plan ties the fill "
                    "to the wall and the model drops the tie")
    wall = filled[0]
    # The fixture draws two fills on this wall: one that sits inside it and one that is clipped at
    # its end. Both are the wall's. Under the axis-aligned box the clipped one fell out and the
    # wall named 1.
    assert len(wall["hatch_prims"]) == 2, wall["hatch_prims"]
    # The wall's own two faces, plus the fill between them: a body owns what it is drawn with.
    assert len(set(wall["prims"]) | set(wall["hatch_prims"])) > len(wall["prims"]), wall


def test_nothing_the_file_draws_is_left_on_no_body():
    coverage = _model()["coverage_verdict"]["geometry_coverage"]
    assert coverage["not_in_a_body"] == 0, (
        f"{coverage['not_in_a_body']} of {coverage['primitives']} geometry primitives are on no "
        f"body: {coverage['not_in_a_body_by_layer']}")
    assert coverage["in_a_body"] == coverage["primitives"], coverage
