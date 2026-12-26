# SPDX-License-Identifier: GPL-3.0-or-later
"""Two entry points, one number: the model and the plan count a drawing the same way.

`build_model(path)` and `open_drawing(path)` + `recognise(drawing)` are both public, and on 26-3
they answered differently on 16 of 65 count keys - every one of them a sheet primitive counted
as the building: grid lines 250 against 50, level annotations 96 against 48, storeys 8 against
6, storeys_on_paper 0 against 4, primitives 22,910 against 20,549. The sheet is read and drawn,
but it is not the building, and the split now lives in `recognise`, the one path both entry
points take. A number nobody can reproduce from the other door is not a number.
"""
from __future__ import annotations

import pytest

from continuum_mcp.reader import build_model, open_drawing
from continuum_mcp.reader.plan import recognise

pytestmark = pytest.mark.needs_drawing("26-3")

# The keys only the model computes: the page's own products, which the plan never builds. They
# are listed rather than ignored, because a model-only key is a number the other entry point
# cannot answer - and a test that quietly skips them would pass over a real disagreement.
MODEL_ONLY = {
    "dropped", "lines", "prims_total", "solids", "texts", "wall_faces",
    "walls_including_curved", "openings_inside_wall_body",
    "openings_station_beyond_body", "openings_station_beyond_body_ids",
    "openings_hosted_on_facade", "openings_host_missing", "openings_with_no_host",
    "walls_from_a_derived_band", "walls_from_the_fallback_band", "layers_seen",
    "walls_refused_from_the_fallback_band", "face_span_ignored_hatch_lines",
    "walls_zero_reason",
    # Lengths and the named curved walls: the plan counts walls and their faces, and the model
    # adds the totals a page prints from them. They are model-only products, listed rather than
    # skipped, so a key that stops being answered still shows up as a disagreement.
    "total_length_mm", "walls_length_mm", "curved_walls_named", "curved_length_mm",
}


def test_both_entry_points_count_the_same_drawing_the_same_way(drawing_path):
    """Every shared count key, key by key - not two numbers chosen to agree."""
    model_counts = build_model(str(drawing_path))["counts"]
    plan_counts = recognise(open_drawing(str(drawing_path)))["counts"]
    shared = set(model_counts) & set(plan_counts)
    disagreements = {key: (model_counts[key], plan_counts[key])
                     for key in sorted(shared) if model_counts[key] != plan_counts[key]}
    assert disagreements == {}
    assert set(model_counts) - set(plan_counts) == MODEL_ONLY


def test_the_sheet_is_counted_apart_and_never_as_the_building(drawing_path):
    """26-3 prints a sheet inside itself; its copies of the plan are the sheet's, not the plan's."""
    drawing = open_drawing(str(drawing_path))
    on_sheet = [prim for prim in drawing.prims if prim.get("space") == "paper"]
    assert on_sheet, "26-3 carries a printed sheet; a test that finds none proves nothing"
    counts = recognise(drawing)["counts"]
    assert counts["sheet_only_primitives"] == len(on_sheet)
    # The sheet's own grid and elevations are not the building's, and the reader that counted
    # them said 8 storeys for a 6-storey building.
    assert counts["storeys"] == 6
    assert counts["storeys_on_paper"] == 4
    assert counts["grid_lines"] == 50
    assert counts["grid_axes_on_paper"] == 200
    assert counts["level_annotations"] == 48
    assert counts["level_annotations_on_paper"] == 48
