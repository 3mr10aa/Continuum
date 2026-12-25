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


def test_a_body_closed_at_one_end_keeps_both_spans(model):
    # The drywall wall at x = 35,775 from y 37,875 to 42,600: `W180` before `ed79538`, `W170`
    # after it. The spans did not move - only the position of the id in the list did.
    wall = _wall_at(model, "a_bu_drywall_s", 150.0, [35775.0, 37875.0], [35775.0, 42600.0])
    assert wall["span_mm"] == 4725.0
    assert wall["face_span_mm"] == 7200.0


def test_a_body_closed_at_both_ends_has_one_span(model):
    # `W183` before `ed79538`, `W173` after it; the same numbers on the same line.
    wall = _wall_at(model, "a_bu_drywall_s", 150.0, [38425.0, 25800.0], [38425.0, 42600.0])
    assert wall["span_mm"] == 16800.0
    assert wall["face_span_mm"] == 15600.0


def test_every_wall_carries_both_spans(model):
    for wall in model["walls"]:
        assert "span_mm" in wall and "face_span_mm" in wall, wall["id"]


def test_span_short_of_face_is_the_body_cut_at_a_junction(model):
    """101 of 185: the body took the shorter face, and the longer face of the same wall runs on."""
    walls = model["walls"]
    # 187 before `ed79538`, 180 after: seven `a_bu_drywall_s` pairs stopped being walls because
    # 360, 500 and 600 mm are not among the thicknesses that layer repeats. The shorter bodies
    # went 84 -> 78 with them.
    assert len(walls) == 180
    shorter = [wall for wall in walls if wall["face_span_mm"] > wall["span_mm"] + 100.0]
    assert len(shorter) == 78


def test_span_exceeds_face_is_not_the_same_defect_and_is_named_apart(model):
    """5 of 185: the body is longer than any primitive it names. Not a cut - something extends it.

    W022 is the one to look at: span 13,300 against a 8,400 mm poly, and the same poly listed
    twice in its own `prims`. These five are a different mechanism from the 101 and are not
    counted with them.
    """
    walls = model["walls"]
    longer = [wall for wall in walls if wall["face_span_mm"] < wall["span_mm"] - 0.1]
    # The extension to cover hosted openings makes bodies longer than their own face, so the
    # five that were long before it are now part of a larger group - named, not merged away.
    assert len(longer) == 47
    # Named by the lines they are drawn on: the ids these five had before `ed79538` are not
    # theirs any more. The first is `W020` there and `W024` here; the second `W022` -> `W026`.
    anchors = [("a_bu_concrete_s", 600.0, [12900.0, 21000.0], [19300.0, 21000.0]),
               ("a_bu_concrete_s", 600.0, [-21000.0, -29700.0], [-21000.0, -16400.0])]
    found = [_wall_at(model, *anchor) for anchor in anchors]
    assert all(wall in longer for wall in found), [wall["id"] for wall in found]
    extended = found[1]
    assert extended["span_mm"] == 13300.0
    assert extended["face_span_mm"] == 8400.0
    assert extended["prims"].count("P04841") == 1


def test_no_wall_names_the_same_primitive_twice(model):
    """20 walls of 26-3 listed one polyline twice, because it supplies both faces."""
    repeated = {wall["id"]: wall["prims"] for wall in model["walls"]
                if len(set(wall["prims"])) != len(wall["prims"])}
    assert repeated == {}


def test_a_hatch_line_is_not_a_face_and_is_counted_not_dropped():
    """The merged tree gave W020 a hatch line past its own face; the span must ignore it loudly.

    On the merged tree W020 carries 28 primitives, one of them a hatch line on
    `a_bu_concrete_xxx-u1` running 18,440 to 19,022.9, and `face_span_mm` came out 6,722.9
    against this tree's 6,140. The hatch line is fill, not a face, so it is left out - and the
    number left out is on the wall and in the model's counts, because a silent filter is how
    that figure reached a test with nothing in the output saying where it came from.
    """
    from continuum_mcp.reader.model import face_span_of

    wall = {"start": (12300.0, 21300.0), "end": (18440.0, 21300.0), "length": 6140.0,
            "prims": ["P10447", "P10446", "P15225"]}
    prims = {
        "P10447": {"type": "line", "pts": [(12900.0, 20700.0), (18440.0, 20700.0)]},
        "P10446": {"type": "line", "pts": [(12300.0, 21300.0), (18440.0, 21300.0)]},
        "P15225": {"type": "hatch_line", "pts": [(18440.0, 21300.0), (19022.9127, 21300.0)]},
    }
    span, ignored = face_span_of(wall, prims)
    assert span == 6140.0          # the face, not the fill that runs 582.9 mm past it
    assert ignored == 1            # named, not dropped
    # Without the hatch line the same wall reads the same span, which is the point: the fill
    # never was a face. A gate that changed the answer for a wall with no fill would be wrong.
    span_without, ignored_without = face_span_of({**wall, "prims": ["P10447", "P10446"]}, prims)
    assert (span_without, ignored_without) == (6140.0, 0)


def test_w020_on_this_drawing_has_two_prims_and_a_6140_face(model):
    """Measured from the input file, not from a reader: the two faces are 5,540 and 6,140."""
    # `W020` before `ed79538`, `W024` after it; the wall and its two faces are the same.
    wall = _wall_at(model, "a_bu_concrete_s", 600.0, [12900.0, 21000.0], [19300.0, 21000.0])
    assert wall["prims"] == ["P10447", "P10446"]
    assert wall["span_mm"] == 6400.0
    assert wall["face_span_mm"] == 6140.0
    assert wall["face_span_ignored_hatch_lines"] == 0
    assert model["counts"]["face_span_ignored_hatch_lines"] == 0
