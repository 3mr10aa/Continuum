"""A pair of faces with no separation between them is refused by name, not dropped in silence.

Two coincident lines on a wall layer with caps at their ends are a face pair with zero thickness.
The planner cannot call that a wall - there is nothing between the faces to be the wall - and it
has always dropped it. Dropping it in silence is the defect: the drawing carries a pair that was
read and refused, and a count that does not name the refusal cannot be told apart from a pair the
reader never saw.

The number this test guards is not a coverage number and is not expected to rise: walls stay at
zero. What changes is that the refusal has a name.
"""
from pathlib import Path

from continuum_mcp.reader import build_model

FIXTURE = Path(__file__).parent / "fixtures" / "coincident_faces.dxf"


def test_the_refusal_has_a_name_and_the_wall_is_not_invented():
    # `build_model` is the call `read_drawing` makes; the plan it returns is the one the model is
    # built from, and the refusal is recorded where it happens - in the planner.
    _built, _drawing, plan = build_model(str(FIXTURE), keep=True)
    assert plan["walls"] == [], [(w["id"], w.get("thickness")) for w in plan["walls"]]
    refused = plan["refused_face_pairs"]
    assert refused["no_separation"] == 1, refused
