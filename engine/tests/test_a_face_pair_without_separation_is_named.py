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


def test_two_faces_that_meet_a_hundred_times_are_one_pair():
    """The count is pairs of faces, not meetings between their segments.

    A face drawn as a polyline arrives as one segment per span between its vertices, so two faces
    meet once per pair of segments: this fixture has two four-vertex faces on one line, which meet
    nine times, and one pair of faces. Counting the meetings and calling it pairs is how 26-3
    reported 790 refusals for a drawing that holds far fewer pairs; the number was read as 790
    walls the reader had thrown away, and no reader could check it against the file.
    """
    fixture = Path(__file__).parent / "fixtures" / "coincident_faces_repeated.dxf"
    _built, _drawing, plan = build_model(str(fixture), keep=True)
    refused = plan["refused_face_pairs"]
    assert plan["walls"] == [], plan["walls"]
    assert refused["no_separation_comparisons"] == 15, refused
    # Three pairs: the two faces against each other, and each face against itself. A face can
    # meet itself where a polyline doubles back, and that is a refusal too, so it is not hidden.
    assert refused["no_separation"] == 3, refused
    assert refused["analyses"] == 1, refused
    named = [tuple(pair["faces"]) for pair in refused["pairs"]]
    assert ("1A1", "1A2") in named, named
    assert all(pair["layer"] == "A-WALL" for pair in refused["pairs"]), refused["pairs"]


def test_the_count_says_how_many_analyses_produced_it():
    """A pair count without the number of analyses cannot be read as a count of the drawing.

    26-3 is analysed eleven times and one of those analyses reports. If the count were a sum over
    all of them it would be eleven times the drawing; naming the number of analyses is what makes
    the pair count checkable.
    """
    _built, _drawing, plan = build_model(str(FIXTURE), keep=True)
    refused = plan["refused_face_pairs"]
    assert refused["analyses"] == 1, refused
    assert refused["no_separation"] == 1, refused
    assert refused["no_separation_comparisons"] == 1, refused
    pairs = refused["pairs"]
    assert len(pairs) == 1, pairs
    # Two entities, two names. The file carries no handles, so the reader names them itself, and
    # a name that came from the geometry alone gave two coincident lines one name between them.
    assert pairs[0]["faces"][0] != pairs[0]["faces"][1], pairs
    assert pairs[0]["layer"] == "A-WALL" and pairs[0]["offset"] == 0.0, pairs
