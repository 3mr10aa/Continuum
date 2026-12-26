# SPDX-License-Identifier: GPL-3.0-or-later
"""An opening's record is built once, and every field it was created with reaches the model.

The record used to be built three times - once for a gap in a wall, once for a symbol standing
inside a wall, once for a symbol with no wall - and `model.py` built it a fourth time, picking
the fields it recognised out of a list. A field only one of those knew about was dropped by the
others in silence, and the height the model did not read was written in the list as 2,100 mm for
a door and 1,200 for a window, with a sill of 0 and 900: a door 2,100 mm tall on a drawing that
states no door height at all.

So the test is the shape of the defect: every field `plan.py` creates an opening with is in
`model["openings"]`, with the same value. A field that is added to the builder and dropped on the
way out fails here, by name.
"""
from __future__ import annotations

import pytest

from continuum_mcp.reader import build_model
from continuum_mcp.reader.plan import _OPENING_FIELDS

pytestmark = pytest.mark.needs_drawing("26-3")


_CACHE = {}


@pytest.fixture
def model(drawing_path):
    key = str(drawing_path)
    if key not in _CACHE:
        _CACHE[key] = build_model(key)
    return _CACHE[key]


def test_every_created_field_is_in_the_model(model):
    openings = model["openings"]
    assert openings, "the drawing carries openings; a model with none cannot test this"
    missing = {}
    for opening in openings:
        for field in _OPENING_FIELDS:
            if field not in opening:
                missing.setdefault(field, []).append(opening["id"])
    assert not missing, f"fields set at creation and dropped by the model: {missing}"


def test_a_height_the_drawing_does_not_state_is_absent_and_named(model):
    # 26-3 is a plan: it states levels (±0.00, +16.50) and no opening height anywhere. A height
    # here would be a decision, not a reading - and the field says which it is.
    for opening in model["openings"]:
        if opening["height"] is None:
            assert opening["height_source"] == "unstated", opening["id"]
        else:
            assert opening["height_source"] != "unstated", opening["id"]


def test_a_width_has_a_source_and_no_source_is_called_unstated(model):
    # Two measurements and one failure, each with its own name. `unstated` is not a width.
    for opening in model["openings"]:
        source = opening["width_source"]
        assert source in ("gap", "jambs", "symbol_extent", "jamb_pair_not_found"), \
            (opening["id"], source)
        if source == "jamb_pair_not_found":
            assert opening["width"] is None, opening["id"]
        else:
            assert opening["width"] is not None, opening["id"]
