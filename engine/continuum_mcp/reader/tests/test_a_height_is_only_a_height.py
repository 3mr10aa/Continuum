# SPDX-License-Identifier: GPL-3.0-or-later
"""A number on a drawing is not a height because it is a number.

The first version of the height pass read `300 x 600 x 20` in "granite … 300 x 600 x 20" as a
door height and wrote 600 mm, with the slab's own words as the source. Twelve doors on one
drawing came out at 600, 700 and 1,500 mm that way. The number before that was 2,100 mm for
every door - wrong, but visibly a default. A wrong number that names where it came from is
worse, because nothing about it looks invented.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from continuum_mcp.reader.plan import _opening_heights  # noqa: E402


def opening():
    return {"axis_point": [0.0, 0.0], "center": [0.0, 0.0], "width": 900.0,
            "height": None, "height_source": "unstated",
            "sill": None, "sill_source": "unstated"}


def text(words, tid="P1"):
    return {"id": tid, "role": "", "at": [0.0, 0.0], "text": words}


def test_a_material_specification_is_not_a_height():
    """Both shapes: the slab's own dimensions, and a door whose text names its material.

    The second is the one the guard exists for. Without it the number beside the word "door"
    is read as the door's height, and the record says the drawing stated it.
    """
    slab = opening()
    _opening_heights([slab], [text("granite kitchen top 300 x 600 x 20")])
    assert slab["height"] is None, f"a slab became a door {slab['height']} mm tall"
    assert slab["height_source"] == "unstated"

    stone_door = opening()
    _opening_heights([stone_door], [text("door granite 600 mm")])
    assert stone_door["height"] is None, f"a material's size became a door {stone_door['height']}"
    assert stone_door["height_source"] == "unstated"


def test_a_stated_height_is_read_and_says_which_text_it_came_from():
    door = opening()
    _opening_heights([door], [text("ارتفاع الباب 2100")])
    assert door["height"] == 2100.0, door
    assert door["height_source"].startswith("text P1:"), door["height_source"]
