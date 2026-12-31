# SPDX-License-Identifier: GPL-3.0-or-later
"""A wall on a turned plan reports its ends and its axis in the same space.

G03 of the 92-defect report (31 December): the pipeline turns a drawing into its own axes,
and `_turn_back` put back only `start` and `end`. `axis`, `face_left`, `face_right` and
`path` stayed in the turned space, so one wall carried two coordinate systems - on a plan
turned 30 degrees the same wall read 3414 mm one way and 4000 mm the other. Anything that
uses the axis (drawing, export, a door placed on its wall) put the element somewhere else.

The choice, made once and written here: every coordinate is reported in the FILE's own
space, and only `rotation` says the drawing was turned at all. That is what `_turn_back`
already said it did; it now does it for every field it reports.
"""
from __future__ import annotations

import math

import ezdxf
import pytest

from continuum_mcp.reader import build_model


def _turned_room(path, deg=30.0):
    doc = ezdxf.new("R12", setup=False)
    msp = doc.modelspace()
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    pts = [(x * c - y * s, x * s + y * c) for x, y in ((0, 0), (4000, 0), (4000, 3000), (0, 3000))]
    for i in range(4):
        (x1, y1), (x2, y2) = pts[i], pts[(i + 1) % 4]
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy)
        nx, ny = -dy / length * 200.0, dx / length * 200.0
        msp.add_line((x1, y1), (x2, y2), dxfattribs={"layer": "A-WALL"})
        msp.add_line((x1 + nx, y1 + ny), (x2 + nx, y2 + ny), dxfattribs={"layer": "A-WALL"})
    doc.saveas(str(path))
    return str(path)


def _distance(point, other):
    return math.hypot(point[0] - other[0], point[1] - other[1])


def test_a_walls_ends_lie_on_its_own_axis(tmp_path):
    model = build_model(_turned_room(tmp_path / "turned.dxf"))
    walls = model["walls"]
    assert len(walls) == 4
    for wall in walls:
        # The axis runs between the two ends: an end is at most one wall thickness from it.
        assert _distance(wall["start"], wall["axis"][0]) < 400, wall
        assert _distance(wall["end"], wall["axis"][1]) < 400, wall
        # And the length the wall reports is the distance between the two ends it reports.
        span = _distance(wall["start"], wall["end"])
        assert abs(span - wall["length"]) < 1.0, (span, wall["length"])
        # The two faces sit one thickness either side of the axis, in the same space.
        assert _distance(wall["face_left"][0], wall["face_right"][0]) > 0.0
        assert _distance(wall["face_left"][0], wall["start"]) < 400, wall
