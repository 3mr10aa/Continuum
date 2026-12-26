# SPDX-License-Identifier: GPL-3.0-or-later
"""A solid is not built from an opening height the drawing does not state.

`solid.py` carried `2100.0 if door else 1200.0` after `model.py` lost it, so the 3D solid was
still cut at a height nobody read while the model said `height_source: unstated`. The rule is
the shell's rule: an opening with no stated height is cut to the wall's own body height, and a
wall with no stated height is not built at all.
"""
from __future__ import annotations

from continuum_mcp.reader.solid import _wall_pieces

WALL = {"id": "W1", "start": (0.0, 0.0), "end": (6000.0, 0.0), "thickness": 200.0}


def test_no_stated_height_is_cut_to_the_wall_body_and_not_to_2100():
    opening = {"id": "D1", "kind": "door", "host": "W1", "station_mm": 3000.0,
               "width": 1000.0, "height": None, "sill": None}
    pieces = _wall_pieces(WALL, [opening], 16500.0)
    # A hole from the floor to the body height leaves the two walls either side and nothing
    # above: no lintel at 2,100 mm, because no 2,100 was ever read.
    assert (0.0, 2500.0, 0.0, 16500.0) in pieces
    assert (3500.0, 6000.0, 0.0, 16500.0) in pieces
    assert not any(abs(z1 - 2100.0) < 1e-6 for _, _, _, z1 in pieces), pieces


def test_a_stated_height_is_used_as_stated():
    opening = {"id": "D1", "kind": "door", "host": "W1", "station_mm": 3000.0,
               "width": 1000.0, "height": 2400.0, "sill": 0.0}
    pieces = _wall_pieces(WALL, [opening], 16500.0)
    assert (2500.0, 3500.0, 2400.0, 16500.0) in pieces  # the lintel, at the stated head
