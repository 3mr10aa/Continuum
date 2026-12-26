# SPDX-License-Identifier: GPL-3.0-or-later
"""The coverage verdict answers two questions, not one.

On 25 December the verdict said "19,900 of 20,669 primitives are on no body" and read as a
failure. The ledger said what they were: hatch fill, dimension linework, facade surfaces,
references, floor covering, block content. That is a drawing's ink, not geometry that failed. The
verdict is split: `geometry_coverage` for the primitives that should become a body, and
`annotation_share` for the rest, named by role.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from continuum_mcp.reader.drawing import Drawing
from continuum_mcp.reader.model import _coverage_verdict


def _drawing(prims: list) -> Drawing:
    return Drawing(Path("split.dxf"), prims,
                   {"WALL": {"role": "wall"}, "DIMS": {"role": "dimension"},
                    "HATCH": {"role": "fill"}}, {}, [])


def test_a_wall_layer_is_geometry_and_a_dimension_layer_is_ink():
    prims = [
        {"id": "w1", "type": "line", "layer": "WALL", "pts": [[0, 0], [100, 0]]},
        {"id": "w2", "type": "line", "layer": "WALL", "pts": [[0, 10], [100, 10]]},
        {"id": "d1", "type": "line", "layer": "DIMS", "pts": [[0, 0], [0, 100]]},
        {"id": "d2", "type": "text", "layer": "DIMS", "pts": [[5, 5]]},
        {"id": "h1", "type": "hatch_line", "layer": "HATCH", "pts": [[0, 0], [1, 1]]},
    ]
    verdict = _coverage_verdict(_drawing(prims), [{"prims": ["w1"]}], [], [], [], [], [])
    assert verdict["primitives"] == 5, verdict
    geometry, ink = verdict["geometry_coverage"], verdict["annotation_share"]
    assert (geometry["primitives"], geometry["in_a_body"], geometry["not_in_a_body"]) == (2, 1, 1), geometry
    # The number to report travels with its denominator: 0.5 alone is a reading of no population.
    assert geometry["ratio"] == 0.5, geometry
    assert geometry["of_model_space"] == 5, geometry
    assert geometry["complete"] is False, geometry
    assert "1 of 2 primitives" in geometry["reason"], geometry
    assert geometry["not_in_a_body_by_layer"] == [
        {"layer": "WALL", "primitives": 1, "types": {"line": 1}}], geometry
    assert (ink["primitives"], ink["of"], ink["share"]) == (3, 5, 0.6), ink
    assert ink["by_role"] == {"dimension": 2, "fill": 1}, ink
    assert "not geometry that failed" in ink["note"], ink


def test_ink_on_no_body_is_not_a_failure_verdict_at_the_top():
    """The old top-level `complete` said the whole file failed. Ink is not geometry."""
    prims = [{"id": "d1", "type": "line", "layer": "DIMS", "pts": [[0, 0], [0, 100]]}]
    verdict = _coverage_verdict(_drawing(prims), [], [], [], [], [], [])
    assert "complete" not in verdict, verdict
    assert "not_in_a_body" not in verdict, verdict
    assert verdict["geometry_coverage"]["primitives"] == 0, verdict
    assert verdict["geometry_coverage"]["complete"] is True, verdict
    assert verdict["annotation_share"]["primitives"] == 1, verdict


@pytest.mark.needs_drawing("26-3")
def test_on_26_3_the_two_parts_add_up_to_the_whole():
    """The DXF, not the DWG: this test is about the split, and a DWG needs a converter the test
    machine may not have. The DWG is read where the numbers are reported."""
    from continuum_mcp.core_geometry import read_drawing

    verdict = read_drawing("/downloads/26-3-fb5024a9.dxf")["model"]["coverage_verdict"]
    geometry, ink = verdict["geometry_coverage"], verdict["annotation_share"]
    assert geometry["primitives"] + ink["primitives"] == verdict["primitives"], verdict
    assert geometry["of_model_space"] == verdict["primitives"], geometry
    assert geometry["ratio"] == round(geometry["in_a_body"] / geometry["primitives"], 3), geometry
    # A share, not a threshold: the number that matters is that the two parts are the whole and
    # that each part is named. What the share is depends on the drawing, not on this test.
    assert ink["share"] is not None and 0.0 < ink["share"] < 1.0, ink
    assert "dimension" in ink["by_role"], ink
