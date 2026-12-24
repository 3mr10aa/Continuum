# SPDX-License-Identifier: GPL-3.0-or-later
"""Leaves and openings are two numbers, and each one closes on its own.

A leaf is a symbol on the page; an opening is a hole in a wall. A double door is one opening with
two leaves, so a drawing can honestly count 119 leaves inside 109 openings, and a reader that
prints one number under one name has said something false whichever number it picked.

What closes in any drawing, measured on 26-3 and on a generated plan:
  openings == doors + windows
  openings_with_leaves == openings        (no opening without a leaf, no leaf without a home)
  leaves_unattached == 0

Two names for two things, after one name was measured to mean neither:
  symbols_placed   = door_symbols_placed + window_symbols_placed, by definition.
  ids_on_openings  = every id an opening carries in its `symbol` list. On a generated plan with
                     one door and one window these read 4 ids and 0 symbols, which is why the
                     single name was wrong: 119 = 87 + 32 on 26-3 was two different things that
                     happened to agree.
"""
from __future__ import annotations

import ezdxf
import pytest

from continuum_mcp.reader import build_model

DOUBLE_LEAFED_ON_26_3 = ("D004", "D006", "D011", "D014", "D015", "D018", "D023", "D024",
                         "D044", "D045")


def _plan_with_a_door_and_a_window(path):
    doc = ezdxf.new("R2000", setup=False)
    msp = doc.modelspace()
    for name in ("WALL", "DOOR", "WINDOW"):
        doc.layers.add(name, color=7)
    msp.add_line((0, 0), (6000, 0), dxfattribs={"layer": "WALL"})
    msp.add_line((0, 200), (6000, 200), dxfattribs={"layer": "WALL"})
    msp.add_line((0, 0), (0, 200), dxfattribs={"layer": "WALL"})
    msp.add_line((6000, 0), (6000, 200), dxfattribs={"layer": "WALL"})
    msp.add_lwpolyline([(1000, 0), (1900, 0), (1900, 200), (1000, 200)], close=True,
                       dxfattribs={"layer": "DOOR"})
    msp.add_lwpolyline([(3000, 0), (4200, 0), (4200, 200), (3000, 200)], close=True,
                       dxfattribs={"layer": "WINDOW"})
    doc.saveas(str(path))
    return str(path)


def _assert_the_accounting_closes(counts):
    assert counts["openings"] == counts["doors"] + counts["windows"], counts
    # symbols_placed is defined as the two placed symbol counts added up, so this holds in every
    # drawing - and it did not, until the name was split: it used to count every id an opening
    # carries, which is 4 on a plan with one door and one window while both symbol counts are 0.
    assert counts["symbols_placed"] == (counts["door_symbols_placed"]
                                        + counts["window_symbols_placed"]), counts
    assert counts["ids_on_openings"] >= counts["symbols_placed"], counts
    assert counts["openings_with_leaves"] == counts["openings"], counts
    assert counts["leaves_unattached"] == 0, counts


def test_the_accounting_closes_on_a_generated_plan(tmp_path):
    """No drawing of Amr's needed: the arithmetic is the reader's, not the file's."""
    model = build_model(_plan_with_a_door_and_a_window(tmp_path / "door-and-window.dxf"))
    _assert_the_accounting_closes(model["counts"])


@pytest.mark.needs_drawing("26-3")
def test_the_accounting_closes_on_26_3_and_the_ten_double_doors_are_named(drawing_path):
    """119 leaves inside 109 openings: the ten that carry two leaves, by id."""
    model = build_model(str(drawing_path))
    counts = model["counts"]
    _assert_the_accounting_closes(counts)
    assert counts["openings"] == 109
    assert counts["doors"] == 77 and counts["windows"] == 32
    assert counts["leaves_in_openings"] == 119
    assert counts["door_symbols_placed"] == 87 and counts["window_symbols_placed"] == 32
    # symbols_placed is its own number and is pinned here as this drawing's: redefining it to
    # count openings instead of the ids an opening carries has to go red.
    assert counts["symbols_placed"] == 119
    double = sorted(opening["id"] for opening in model["openings"]
                    if len(opening.get("leaves") or ()) > 1)
    assert tuple(double) == DOUBLE_LEAFED_ON_26_3
    assert all(len(opening.get("leaves")) == 2 for opening in model["openings"]
               if opening["id"] in DOUBLE_LEAFED_ON_26_3)
    # 119 leaves in 109 openings is the same fact as 10 openings carrying two.
    assert counts["leaves_in_openings"] - counts["openings"] == len(double)
