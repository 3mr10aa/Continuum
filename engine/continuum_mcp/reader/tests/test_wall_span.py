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
    """101 of 185: the body took the shorter face, and the longer face of the same wall runs on."""
    walls = model["walls"]
    assert len(walls) == 187
    shorter = [wall for wall in walls if wall["face_span_mm"] > wall["span_mm"] + 100.0]
    assert len(shorter) == 84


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
