# SPDX-License-Identifier: GPL-3.0-or-later
"""A station is a distance along the wall from its own start, not a coordinate in the drawing.

`station_mm` had two writers saying two things: the gap path wrote an axis coordinate (D001 read
-20,175 on a wall 8,400 mm long) while `_attach_hosts` wrote a real station. It is measured once
now, from the wall the opening is hosted on, so `0 <= station <= length` is a statement anyone can
check - and on 26-3 53 of the 71 hosted openings still fail it, because the body they are hosted
on is the overlap of two faces while the opening was measured on the longer one.
"""
from __future__ import annotations

import math

import pytest

from continuum_mcp.reader import build_model

pytestmark = pytest.mark.needs_drawing("26-3")


@pytest.fixture
def model(drawing_path):
    return build_model(str(drawing_path))


def _station(opening, wall):
    (x1, y1), (x2, y2) = wall["start"], wall["end"]
    span = math.hypot(x2 - x1, y2 - y1) or 1.0
    ux, uy = (x2 - x1) / span, (y2 - y1) / span
    ax, ay = opening["axis_point"]
    return (ax - x1) * ux + (ay - y1) * uy


def test_every_hosted_opening_reports_a_station(model):
    walls = {wall["id"]: wall for wall in model["walls"]}
    hosted = [opening for opening in model["openings"] if opening.get("host") in walls]
    # 73 before `ed79538`, 72 after: one hosted opening lost its wall when seven drywall walls
    # stopped being walls (a layer now pairs only the thicknesses it repeats).
    assert len(hosted) == 72
    for opening in hosted:
        assert isinstance(opening["station_mm"], float), opening["id"]
        # A station is measured on the wall, so it is a number in millimetres and not a
        # coordinate from elsewhere in the drawing.
        assert abs(opening["station_mm"]) < 100000.0, opening["id"]


def test_the_number_that_sit_outside_their_wall_is_stated(model):
    """After the bodies were extended to cover their openings: all 72 hosted openings are inside.

    73 before `ed79538`; the one that left is the opening whose wall stopped being a wall.
    """
    walls = {wall["id"]: wall for wall in model["walls"]}
    hosted = [opening for opening in model["openings"] if opening.get("host") in walls]
    outside = []
    for opening in hosted:
        wall = walls[opening["host"]]
        span = math.hypot(wall["end"][0] - wall["start"][0], wall["end"][1] - wall["start"][1])
        if not -0.5 <= opening["station_mm"] <= span + 0.5:
            outside.append(opening["id"])
    assert len(hosted) - len(outside) == 72
    assert outside == []
