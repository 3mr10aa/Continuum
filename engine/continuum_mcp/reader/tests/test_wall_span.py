# SPDX-License-Identifier: GPL-3.0-or-later
"""A wall record carries the span it was measured at, and the span of the line it came from.

`_cap_length` ends a wall body where a perpendicular line closes it. The primitive the body was
read from keeps the whole line, which runs past that closing line at a junction. On 26-3 the two
numbers disagree by more than 100 mm on 106 of 185 walls, and by more than half on 54 of them.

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
    assert wall["span_mm"] == 3525.0
    assert wall["face_span_mm"] == 7200.0


def test_a_body_closed_at_both_ends_has_one_span(model):
    wall = _wall(model, "W183")
    assert wall["span_mm"] == 15600.0
    assert wall["face_span_mm"] == 15600.0


def test_every_wall_carries_both_spans(model):
    for wall in model["walls"]:
        assert "span_mm" in wall and "face_span_mm" in wall, wall["id"]


def test_the_two_numbers_are_stated_for_the_whole_drawing(model):
    """The numbers behind the rule, in both directions, named rather than hidden."""
    walls = model["walls"]
    assert len(walls) == 185
    # The body is shorter than the line it was read from: the closing line cut it.
    shorter = [wall for wall in walls if wall["face_span_mm"] > wall["span_mm"] + 100.0]
    assert len(shorter) == 101
    # And five go the other way: the body runs past the line it names, which is its own defect
    # and is not fixed by hiding it.
    longer = [wall for wall in walls if wall["face_span_mm"] < wall["span_mm"] - 0.1]
    assert len(longer) == 5
    assert sorted(wall["id"] for wall in longer) == ["W020", "W022", "W025", "W044", "W047"]
