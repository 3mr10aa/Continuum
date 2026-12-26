# SPDX-License-Identifier: GPL-3.0-or-later
"""Hundreds of walls and not one opening is not a building.

A table drawn as evenly spaced slats has regular differences, so `_thickness_band` finds a real
range in them and pairs every two slats into a wall: 200 walls out of a lattice `lattice.py`
builds on the spot, with no opening, no room and no dimension anywhere. The drawing is refused by
name rather than drawn, because a wrong wall is invisible on the page and a refusal is not.

The drawing used to be LibreDWG's example_r13.dwg, converted and stored: 603 walls, 1,547
primitives. That file is GPL and this repository is public, so it is no longer carried. The
number moved with the drawing (603 to 200); the refusal by name did not.
"""
from __future__ import annotations

import pytest

from continuum_mcp.reader import build_model
from continuum_mcp.reader.tests.lattice import build_lattice


@pytest.fixture
def lattice_path(tmp_path):
    return build_lattice(tmp_path / "lattice.dxf")


def test_a_table_of_slats_is_refused_by_name(lattice_path):
    model = build_model(str(lattice_path))
    rejected = model["recogniser_rejected"]
    assert rejected is not None
    # The second recogniser read 200 walls off the lattice; the file carries no dimension anywhere,
    # so its answer is refused before it is adopted - and the reader's own paths use the same
    # test, so the walls-without-an-opening gate behind it never has to fire here.
    assert rejected["reason"] == "walls_without_a_dimension_anywhere"
    assert rejected["recogniser"] == "programs/autodesk/tools/model.py"
    assert rejected["walls"] == 200
    assert model["counts"]["walls"] == 0
    assert model["walls"] == []


@pytest.mark.needs_drawing("26-3")
def test_a_real_plan_is_not_refused(drawing_path):
    """The rule must not cost the drawing it was written for: 180 interior walls, 40 facade, 109 openings.

    187 before `ed79538`, when a layer's thickness band still fell back to a fixed range; the
    openings did not move (109 either way). The total moved 180 -> 220 with the facade work in
    `53db8b7`, and the split is asserted rather than the total: a number that is the sum of two
    others cannot say which of them moved, and swapping them would read as no change at all.
    """
    model = build_model(str(drawing_path))
    assert model["recogniser_rejected"] is None
    interior = model["counts"]["walls"] - model["counts"]["facade_walls"]["count"]
    facade = model["counts"]["facade_walls"]["count"]
    assert (interior, facade, model["counts"]["walls"]) == (180, 40, 220)
    assert model["counts"]["openings"] == 109


@pytest.mark.needs_drawing("26-3")
def test_where_the_walls_came_from_is_on_the_page(drawing_path):
    """All 180 walls come from a band the layer itself supports, none from the fixed fallback.

    Before `ed79538` this was 16 derived and 171 from the fallback: three layers named their
    thicknesses and the rest leaned on the fixed 80-610 mm range. A layer now pairs only the
    thicknesses it repeats, so the fallback contributes nothing here and the count is 180 + 0.
    """
    counts = build_model(str(drawing_path))["counts"]
    # 180 interior + 40 facade = 220, every one of them from a band its own layer supports.
    assert counts["walls_from_a_derived_band"] == 220
    assert counts["walls_from_the_fallback_band"] == 0
    assert counts["walls"] == 220
    assert counts["facade_walls"]["count"] == 40


def test_a_refused_drawing_still_says_which_layers_it_saw(lattice_path):
    counts = build_model(str(lattice_path))["counts"]
    assert counts["walls"] == 0
    assert counts["walls_from_a_derived_band"] == 0
    assert counts["walls_from_the_fallback_band"] == 0
    assert counts["walls"] == 0
    assert sorted(counts["layers_seen"]) == ["FRAME", "SLATS", "TEXT"]
