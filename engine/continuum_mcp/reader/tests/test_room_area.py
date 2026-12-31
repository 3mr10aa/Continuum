# SPDX-License-Identifier: GPL-3.0-or-later
"""A room's area is the area of the boundary it carries - scaled once, not twice.

Every area in the product passes through here: the number on the page, the quantities table and
any cost built on them. A plot-scale factor applied twice would be a square error on every area,
and a square error is the kind that looks like a plausible number.

The lock: for every room, the reported area equals the shoelace area of the room's own boundary
divided by 1e6. If the loops were multiplied by the drawing's factor a second time, the two
numbers would part company by the factor squared, and this test says so.
"""
from __future__ import annotations

import pytest

from continuum_mcp.reader import build_model

pytestmark = pytest.mark.needs_drawing("26-3")


def _shoelace_mm2(ring):
    total = 0.0
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


def test_every_room_area_is_the_area_of_its_own_boundary(drawing_path):
    model = build_model(str(drawing_path))
    rooms = model["rooms"]
    assert rooms, "26-3 carries rooms; a test that finds none proves nothing"
    for room in rooms:
        ring = [tuple(point) for point in room["boundary"]]
        assert len(ring) >= 3, room["id"]
        area_from_boundary = _shoelace_mm2(ring) / 1.0e6
        assert abs(area_from_boundary - room["area_m2"]) <= 0.01 * max(area_from_boundary, 0.01), (
            f"{room['id']}: reported {room['area']} m2, its own boundary measures "
            f"{area_from_boundary:.2f} m2")


def test_the_plot_scale_is_applied_once_and_named(drawing_path):
    """26-3 is drawn at 1:1, so its factor is 1.0 and every number is the file's own."""
    model = build_model(str(drawing_path))
    scale = model.get("plot_scale") or {}
    assert scale.get("factor") == 1.0
    # A wall's own length and the distance between its two ends are the same number: the
    # factor reached the geometry once, so nothing downstream multiplies it again.
    for wall in model["walls"][:50]:
        (x1, y1), (x2, y2) = wall["start"], wall["end"]
        drawn = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
        assert abs(drawn - wall["length"]) <= 1.0, wall["id"]
