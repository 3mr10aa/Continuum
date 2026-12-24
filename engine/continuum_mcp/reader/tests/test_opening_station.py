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


def test_every_hosted_opening_reports_a_station_measured_on_its_own_wall(model):
    walls = {wall["id"]: wall for wall in model["walls"]}
    hosted = [opening for opening in model["openings"] if opening.get("host") in walls]
    assert len(hosted) == 71
    for opening in hosted:
        assert opening["station_mm"] == pytest.approx(
            _station(opening, walls[opening["host"]]), abs=0.2), opening["id"]


def test_the_number_that_sit_outside_their_wall_is_stated(model):
    """53 of 71 hosted openings fall outside the body they are hosted on - named, not hidden."""
    walls = {wall["id"]: wall for wall in model["walls"]}
    hosted = [opening for opening in model["openings"] if opening.get("host") in walls]
    outside = []
    for opening in hosted:
        wall = walls[opening["host"]]
        span = math.hypot(wall["end"][0] - wall["start"][0], wall["end"][1] - wall["start"][1])
        if not -0.5 <= opening["station_mm"] <= span + 0.5:
            outside.append(opening["id"])
    assert len(hosted) - len(outside) == 18
    assert len(outside) == 53
