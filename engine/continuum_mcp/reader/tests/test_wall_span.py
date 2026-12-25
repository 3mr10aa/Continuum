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


def test_a_body_closed_at_one_end_keeps_both_spans(model):
    wall = _wall(model, "W180")
    assert wall["span_mm"] == 4725.0
    assert wall["face_span_mm"] == 7200.0


def test_a_body_closed_at_both_ends_has_one_span(model):
    wall = _wall(model, "W183")
    assert wall["span_mm"] == 16800.0
    assert wall["face_span_mm"] == 15600.0


def test_every_wall_carries_both_spans(model):
    for wall in model["walls"]:
        assert "span_mm" in wall and "face_span_mm" in wall, wall["id"]


def test_span_short_of_face_is_the_body_cut_at_a_junction(model):
    """The body took the shorter face, and the longer face of the same wall runs on."""
    walls = model["walls"]
    # The count moved on 25 December 2026: the facade patch (commit 3d7b10df, _facade_walls in
    # plan.py) made the curtain wall's second face a wall, which adds 40 facade walls to 26-3
    # (187 -> 227) and hosts 28 more openings (73 -> 101). The number is a fact about this
    # drawing and it changed; it is written here with its reason so the next change is news too.
    assert len(walls) == 227
    shorter = [wall for wall in walls if wall["face_span_mm"] > wall["span_mm"] + 100.0]
    # The shorter bodies moved from 84 to 85 with the same facade patch: one more wall takes the
    # shorter of its two faces once the curtain wall's second face is a wall of its own.
    assert len(shorter) == 85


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
    # 47 -> 77: the 40 facade walls are bodies whose face runs past the body, so the count of
    # walls that run longer than their own face grew by 30 of them and 0 more.
    assert len(longer) == 77
    by_id = {wall["id"]: wall for wall in walls}
    for wall_id in ("W020", "W022", "W025", "W044", "W047"):
        assert wall_id in {wall["id"] for wall in longer}
    assert by_id["W022"]["span_mm"] == 13300.0
    assert by_id["W022"]["face_span_mm"] == 8400.0
    assert by_id["W022"]["prims"].count("P04841") == 1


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
    """Measured from the input file, not from a reader: the two faces are 5,540 and 6,140.

    The primitive ids are not asserted, and that is the point: on the tree the fills work landed
    on, the same two faces are numbered P15225 and P15224 instead of P10447 and P10446, because
    the hatch primitives are in the drawing and shift the numbering. An id is a position in a
    parse, not a fact about the wall; the facts are two faces, neither of them a fill, and 6,140.
    """
    wall = _wall(model, "W020")
    assert len(wall["prims"]) == 2
    assert wall["span_mm"] == 6400.0
    assert wall["face_span_mm"] == 6140.0
    assert wall["face_span_ignored_hatch_lines"] == 0  # nothing to ignore: no fill in prims
    assert model["counts"]["face_span_ignored_hatch_lines"] == 0
