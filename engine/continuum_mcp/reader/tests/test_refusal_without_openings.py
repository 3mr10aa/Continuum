# SPDX-License-Identifier: GPL-3.0-or-later
"""Hundreds of walls and not one opening is not a building.

LibreDWG's example_r13 is a table drawn as evenly spaced slats. Its differences are regular, so
`_thickness_band` finds a real range in them and pairs every two slats into a wall: 603 walls out
of 1,547 primitives, with no opening, no room and no dimension anywhere. The drawing is refused by
name rather than drawn, because a wrong wall is invisible on the page and a refusal is not.
"""
from __future__ import annotations

import pytest

from continuum_mcp.reader import build_model


@pytest.mark.needs_drawing("r13")
def test_a_table_of_slats_is_refused_by_name(drawing_path):
    model = build_model(str(drawing_path))
    rejected = model["recogniser_rejected"]
    assert rejected is not None
    assert rejected["reason"] == "walls_without_a_single_opening"
    assert rejected["walls"] > 50
    assert model["counts"]["walls"] == 0
    assert model["walls"] == []


@pytest.mark.needs_drawing("26-3")
def test_a_real_plan_is_not_refused(drawing_path):
    """The rule must not cost the drawing it was written for: 26-3 has 187 walls and 109 openings."""
    model = build_model(str(drawing_path))
    assert model["recogniser_rejected"] is None
    assert model["counts"]["walls"] == 187
    assert model["counts"]["openings"] == 109
