# SPDX-License-Identifier: GPL-3.0-or-later
"""A wall names the lines it was read from, by the drawing's own handles.

`prims` is the reader's name for a primitive ("P04838") - stable, but not something a person can
search for in AutoCAD. The DXF handle (group code 5, "C0394") is. Without it a quantity row cannot
be pointed at a line on the drawing, and reviewing the model against the drawing is guesswork.
"""
from __future__ import annotations

from .corpus import require

DRAWING = require("26-3")


def test_every_wall_carries_the_handles_of_its_own_primitives():
    from continuum_mcp.reader import build_model

    model, drawing, _ = build_model(str(DRAWING), keep=True)
    by_id = {p.get("id"): p.get("handle") for p in drawing.prims}
    assert model["walls"], "the drawing has walls"
    for wall in model["walls"]:
        assert wall.get("handles"), f"{wall['id']} names no handle: a wall with no line is not traceable"
        expected = [by_id[i] for i in wall.get("prims") or [] if by_id.get(i)]
        assert wall["handles"] == expected, f"{wall['id']}: handles {wall['handles']} != {expected}"
        assert all(h and not h.startswith("P") for h in wall["handles"]), \
            f"{wall['id']}: a sequence number is not a handle: {wall['handles']}"


def test_the_handles_are_the_same_when_the_file_is_read_twice():
    from continuum_mcp.reader import build_model

    first, _, _ = build_model(str(DRAWING), keep=True)
    second, _, _ = build_model(str(DRAWING), keep=True)
    a = {w["id"]: w.get("handles") for w in first["walls"]}
    b = {w["id"]: w.get("handles") for w in second["walls"]}
    assert a == b, "the handles changed between two reads of one file: they are not the file's"
