# SPDX-License-Identifier: GPL-3.0-or-later
"""A wall record carries the span it was measured at, and the span of the line it came from.

A wall body takes one face's extent - the shorter of the two - while the other face of the same
wall runs past it. On 26-3 the two numbers disagree by more than 100 mm on 101 of 185 walls, and
by more than half on 54 of them. (An earlier note blamed `_cap_length` for this: that function is
defined in plan.py and never called, so it cuts nothing.)

Neither number is dropped. `span_mm` is the body the record measured; `face_span_mm` is the line
it was read from. W183 is closed at both ends and the two agree exactly; W180 is closed at one end
only, and its line runs 3,675 mm past where the body starts.
"""
from __future__ import annotations

import pytest

from continuum_mcp.reader import build_model

pytestmark = pytest.mark.needs_drawing("26-3")


_CACHE = {}


@pytest.fixture
def model(drawing_path):
    key = str(drawing_path)
    if key not in _CACHE:
        _CACHE[key] = build_model(key)
    return _CACHE[key]


def _wall(model, wall_id):
    return next(wall for wall in model["walls"] if wall["id"] == wall_id)


def _wall_at(model, layer, thickness, start, end):
    """The wall drawn between these two points, whatever this reading calls it.

    `W001..W180` are positions in a list, not names: when `ed79538` stopped seven drywall walls
    being walls (a layer now names the thicknesses it repeats, and 360, 500 and 600 are not among
    `a_bu_drywall_s`'s 120/150/200/330/400), every id after the first casualty shifted. A test
    that asked for `W180` was asking about a different wall the next day, so these tests name the
    wall by the line it is drawn on and take the id from the reading.
    """
    for wall in model["walls"]:
        if wall["layer"] != layer or abs(wall["thickness"] - thickness) > 0.1:
            continue
        ends = {tuple(round(v, 1) for v in wall["start"]), tuple(round(v, 1) for v in wall["end"])}
        if ends == {tuple(round(v, 1) for v in start), tuple(round(v, 1) for v in end)}:
            return wall
    raise AssertionError(f"no wall drawn {start} -> {end} on {layer} at {thickness} mm")


def _walls_on(model, layer, thickness, offset, vertical, span=None):
    """Every wall on one drawn line, whatever this reading calls them.

    A line, not an id and not a pair of endpoints: a wall drawn in pieces is several walls, and
    a piece that grew to cover an opening no longer ends where the drawing ends it. Layer,
    thickness and the line's own offset are what the drawing says; the rest is this reading's
    opinion of the day.
    """
    found = []
    for wall in model["walls"]:
        if wall["layer"] != layer or abs(wall["thickness"] - thickness) > 0.1:
            continue
        (ax, ay), (bx, by) = wall["start"], wall["end"]
        if vertical and abs(ax - bx) > 1.0:
            continue
        if not vertical and abs(ay - by) > 1.0:
            continue
        line = ax if vertical else ay
        if abs(line - offset) > 1.0:
            continue
        if span is not None and abs(wall["span_mm"] - span) > 1.0:
            continue
        found.append(wall)
    assert found, f"no wall on {layer} at {thickness} mm, line {offset}"
    return found


def test_a_body_closed_at_one_end_keeps_both_spans(model):
    """The drywall line at x = 35,775 is drawn in pieces, and every piece's face covers it."""
    pieces = _walls_on(model, "a_bu_drywall_s", 150.0, 35775.0, vertical=True)
    # A face is what the piece was read from. A face shorter than the piece is a wall standing on
    # less than itself, so the relation holds for every piece on the line, not for one of them.
    short = [(w["id"], w["span_mm"], w["face_span_mm"]) for w in pieces
             if w["face_span_mm"] < w["span_mm"] - 0.1]
    assert short == [], short
    # And the run-on this line was chosen for is still there: a 3,525 mm body under a 7,200 mm
    # face, twice, because the face runs through the junction the body stops at.
    assert sum(1 for w in pieces if w["face_span_mm"] - w["span_mm"] == 3675.0) == 2, \
        [(w["id"], w["span_mm"], w["face_span_mm"]) for w in pieces]


def test_a_body_closed_at_both_ends_has_one_span(model):
    """The same line at x = 38,425: a piece whose face and body are the same 15,600 mm."""
    pieces = _walls_on(model, "a_bu_drywall_s", 150.0, 38425.0, vertical=True)
    equal = [w for w in pieces if abs(w["face_span_mm"] - w["span_mm"]) <= 0.1]
    assert equal, [(w["id"], w["span_mm"], w["face_span_mm"]) for w in pieces]
    assert any(abs(w["span_mm"] - 15600.0) <= 0.1 for w in equal), \
        [(w["id"], w["span_mm"]) for w in equal]


def test_every_wall_carries_both_spans(model):
    for wall in model["walls"]:
        assert "span_mm" in wall and "face_span_mm" in wall, wall["id"]


def _three_ways_a_body_and_its_face_can_disagree(walls):
    """Every wall is in exactly one of three groups, and the three add up to the whole.

    The counts are not pinned to literals: a test that says "78" fails on the next change to a
    wall count without saying anything about spans. What is pinned is the relation, and the
    numbers are printed with the group they belong to.
    """
    shorter = [w for w in walls if w["face_span_mm"] > w["span_mm"] + 100.0]
    longer = [w for w in walls if w["face_span_mm"] < w["span_mm"] - 0.1]
    agree = [w for w in walls if w not in shorter and w not in longer]
    return shorter, longer, agree


def test_the_three_ways_a_body_and_its_face_disagree_cover_every_wall(model):
    walls = model["walls"]
    shorter, longer, agree = _three_ways_a_body_and_its_face_can_disagree(walls)
    assert len(shorter) + len(longer) + len(agree) == len(walls), (
        len(shorter), len(longer), len(agree), len(walls))
    # A body cut at a junction keeps the shorter face and the longer face of the same wall runs
    # on: this is the common case on 26-3, and it is not a defect.
    assert shorter, "no wall keeps a face longer than its body: the rule stopped firing"
    # A body longer than any face it names is the other mechanism, and it is the one that was a
    # defect: 47 walls when the extension to cover hosted openings outran their own primitives.
    # It is measured here, whatever the number is, and it must not come back.
    assert longer == [], [(w["id"], w["span_mm"], w["face_span_mm"]) for w in longer][:5]


def test_a_body_that_still_exceeds_its_face_would_be_named(model):
    """The wall the 47 were named by, and the relation that keeps it honest.

    The concrete line at x = -21,000 carries the wall whose body was 13,300 against an 8,400
    face and whose own prim was listed twice. It is found by its line, and what is asserted is
    that its face now covers its body and that no primitive is counted twice on it.
    """
    wall = _walls_on(model, "a_bu_concrete_s", 600.0, -21000.0, vertical=True, span=13300.0)[0]
    assert wall["face_span_mm"] >= wall["span_mm"] - 0.1, (wall["id"], wall["span_mm"], wall["face_span_mm"])
    assert len(wall["prims"]) == len(set(wall["prims"])), wall["prims"]


def test_no_wall_names_the_same_primitive_twice(model):
    repeated = {}
    for wall in model["walls"]:
        prims = list(wall.get("prims") or [])
        if len(prims) != len(set(prims)):
            repeated[wall["id"]] = prims
    assert repeated == {}


def test_a_hatch_line_is_not_a_face_and_is_counted_not_dropped():
    """A fill line running past a face is not part of the face, and is named, not dropped."""
    from continuum_mcp.reader.model import face_span_of

    wall = {"start": [0.0, 0.0], "end": [6140.0, 0.0], "thickness": 600.0,
            "f1": -300.0, "f2": 300.0, "o": "H", "off": 0.0,
            "prims": ["P1", "P2"], "faces": ["P1", "P2"]}
    prims = {"P1": {"pts": [[0.0, -300.0], [6140.0, -300.0]], "layer": "a_bu_concrete_s"},
             # A fill line the reader generated from a HATCH, not a face: it runs 582.9 mm past
             # the wall's own line and must not stretch the face span.
             "P2": {"pts": [[0.0, 300.0], [6722.9, 300.0]], "layer": "a_bu_concrete_s",
                    "type": "hatch_line"}}
    span, ignored = face_span_of(wall, prims)
    assert span == 6140.0          # the face, not the fill that runs 582.9 mm past it
    assert ignored == 1            # named, not dropped


def test_the_wall_on_the_concrete_line_at_y_21000_names_each_primitive_once(model):
    wall = _walls_on(model, "a_bu_concrete_s", 600.0, 21000.0, vertical=False, span=6400.0)[0]
    assert len(wall["prims"]) == len(set(wall["prims"]))
    assert wall["face_span_mm"] >= wall["span_mm"] - 0.1, (wall["id"], wall["span_mm"], wall["face_span_mm"])
    assert wall["face_span_ignored_hatch_lines"] == 0
    assert model["counts"]["face_span_ignored_hatch_lines"] == 0


def test_the_walls_are_found_by_their_line_and_not_by_their_id(model):
    """Renaming every wall changes nothing these tests measure.

    An id is a position in a list. If a test finds its wall by id, the next reading renames the
    wall and the test asks about a different one - which is how five of these tests failed twice
    in one day. The wall is found by the line it is drawn on, so the same line answers after
    every id in the model has been replaced.
    """
    import copy

    renamed = copy.deepcopy(model)
    for index, wall in enumerate(renamed["walls"], start=1):
        wall["id"] = f"X{index:04d}"
    for opening in renamed.get("openings") or []:
        opening["host"] = "gone"
        opening["host_pair"] = None
    before = _walls_on(model, "a_bu_drywall_s", 150.0, 35775.0, vertical=True)
    after = _walls_on(renamed, "a_bu_drywall_s", 150.0, 35775.0, vertical=True)
    assert len(before) == len(after)
    assert [w["span_mm"] for w in before] == [w["span_mm"] for w in after]
    assert all(w["id"].startswith("X") for w in after)
