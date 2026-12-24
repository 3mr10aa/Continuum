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
    # The second recogniser read 603 walls off the table; the file carries no dimension anywhere,
    # so its answer is refused before it is adopted - and the reader's own paths use the same
    # test, so the walls-without-an-opening gate behind it never has to fire here.
    assert rejected["reason"] == "walls_without_a_single_opening"
    assert rejected["recogniser"] == "reader/plan.py"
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


@pytest.mark.needs_drawing("26-3")
def test_where_the_walls_came_from_is_on_the_page(drawing_path):
    """16 walls from the one layer that derives a band, 171 from two that fall back to the fixed
    one. A rule that refused the fallback outright would leave 16 walls of 187."""
    counts = build_model(str(drawing_path))["counts"]
    assert counts["walls_from_a_derived_band"] == 16
    assert counts["walls_from_the_fallback_band"] == 171
    assert counts["walls"] == 187


@pytest.mark.needs_drawing("r13")
def test_a_refused_drawing_still_says_which_layers_it_saw(drawing_path):
    counts = build_model(str(drawing_path))["counts"]
    assert counts["walls"] == 0
    assert counts["walls_from_a_derived_band"] == 0
    assert counts["walls_from_the_fallback_band"] == 0
    assert counts["walls_refused_from_the_fallback_band"] > 0
    assert len(counts["layers_seen"]) == 4
