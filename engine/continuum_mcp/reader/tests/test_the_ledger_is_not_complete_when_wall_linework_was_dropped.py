# SPDX-License-Identifier: GPL-3.0-or-later
"""A ledger that says `complete: true` while a wall is missing is the defect, not the wall.

G06 of the 92-defect report (31 December): a drawing whose wall linework was dropped on the
way to a wall reported `complete: true`, so the number that follows was trusted and wrong.
`complete` counted only primitives whose type had no handler; linework on a wall layer that
no wall rule could use is a different failure and it was not counted at all.

The two fixtures are the same room, once with four axis-aligned walls and once with a
45-degree wall added on the wall layer. The second is G01 as well: a slanted wall is still
not read, and now the ledger says so instead of saying everything is fine.
"""
from __future__ import annotations

import math

import ezdxf
import pytest

from continuum_mcp.reader import build_model


def _room(msp, width=4000.0, height=3000.0):
    pts = [(0.0, 0.0), (width, 0.0), (width, height), (0.0, height)]
    for i in range(4):
        (x1, y1), (x2, y2) = pts[i], pts[(i + 1) % 4]
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy)
        nx, ny = -dy / length * 200.0, dx / length * 200.0
        msp.add_line((x1, y1), (x2, y2), dxfattribs={"layer": "A-WALL"})
        msp.add_line((x1 + nx, y1 + ny), (x2 + nx, y2 + ny), dxfattribs={"layer": "A-WALL"})


def _plan(path, slanted):
    doc = ezdxf.new("R12", setup=False)
    msp = doc.modelspace()
    _room(msp)
    if slanted:
        msp.add_line((6000.0, 0.0), (6000.0 + 2121.0, 2121.0), dxfattribs={"layer": "A-WALL"})
        msp.add_line((6200.0, 0.0), (6200.0 + 2121.0, 2121.0), dxfattribs={"layer": "A-WALL"})
    doc.saveas(str(path))
    return str(path)


def test_a_room_of_axis_aligned_walls_is_a_complete_reading(tmp_path):
    model = build_model(_plan(tmp_path / "straight.dxf", slanted=False))
    assert model["counts"]["walls"] == 4
    assert model["ledger"]["complete"] is True


def test_a_dropped_wall_face_makes_the_ledger_say_so(tmp_path):
    model = build_model(_plan(tmp_path / "slanted.dxf", slanted=True))
    ledger = model["ledger"]
    # The slanted wall is still not read - that is G01 and it is not this fix.
    assert model["counts"]["walls"] == 4
    # But the ledger no longer says the reading is complete while a wall face was dropped.
    assert ledger["lost_linework"], "a dropped wall face is not reported"
    assert ledger["lost_linework"].get("dropped_off_axis") == 2
    assert ledger["complete"] is False
