"""A wall the file draws twice is one wall, and the second reading is named, not deleted.

`_merge` has always dropped a body that repeats another, and dropping it in silence makes a
drawing that repeats every wall look like a drawing that repeats none: 26-3 draws the same face
four times in places, and the reader that deleted the repeats could not be told apart from a
reader that never saw them. The repeat is kept in the payload pointing at the wall it repeats,
and it is not counted in `walls`, because the drawing has one wall there.
"""
from pathlib import Path

from continuum_mcp.reader import build_model

FIXTURE = Path(__file__).parent / "fixtures" / "wall_drawn_twice.dxf"


def test_the_repeat_is_named_and_the_wall_is_counted_once():
    # `build_model` is the call `read_drawing` makes, so this is the payload the product ships.
    built, _drawing, plan = build_model(str(FIXTURE), keep=True)
    assert len(plan["walls"]) == 1, [(w["id"], w["handles"]) for w in plan["walls"]]
    wall = plan["walls"][0]
    assert wall["id"] == "W001" and wall["thickness"] == 200.0, wall
    # Four faces, two per line, so the wall can be read four ways: one wall and three repeats.
    repeats = plan["duplicate_walls"]
    assert len(repeats) == 3, repeats
    assert {r["duplicate_of"] for r in repeats} == {"W001"}, repeats
    for repeat in repeats:
        assert repeat["thickness"] == 200.0 and repeat["length"] == 5000.0, repeat
        assert len(repeat["handles"]) == 2, repeat
    # The four faces are all named, once each, across the wall and its repeats.
    named = set(wall["handles"]) | {h for r in repeats for h in r["handles"]}
    assert named == {"2B01", "2B02", "2B03", "2B04"}, named
    assert built["walls"] == plan["walls"] or len(built["walls"]) == 1


def test_the_payload_carries_both_lists_under_their_own_names():
    """Two questions, two names: what the drawing holds, and what was read and refused."""
    _built, _drawing, plan = build_model(str(FIXTURE), keep=True)
    assert "duplicate_walls" in plan and "refused_face_pairs" in plan
    # This fixture's refused pairs are the coincident duplicate faces themselves, and they are
    # named there too: two faces on the same line are a pair with no separation, not a wall.
    refused = plan["refused_face_pairs"]
    assert refused["no_separation"] == 2, refused
    assert {tuple(p["faces"]) for p in refused["pairs"]} == {("2B01", "2B02"), ("2B03", "2B04")}, refused
