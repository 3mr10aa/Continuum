"""Every field the reader produces has a declared fate: the model, or the report.

`hatch_fills` and `slabs` were counted by the reader and never reached the model, so a page
reading the model could not say what a fill belonged to. A value that is computed and then
dropped is not less dangerous than one that is never computed: both leave a number that looks
complete. This test is the guard - a plan field that is neither carried by the model nor named
here fails, and the person adding it has to say where it goes.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp.reader import build_model, open_drawing, recognise  # noqa: E402

DRAWING = ROOT / "continuum_mcp" / "reader" / "tests" / "data" / "room-no-openings.dxf"

#: Fields the plan produces that belong to the report and not to the model. Every one is a
#: record of a refusal, an exclusion or a note - nothing here carries an element's geometry,
#: so nothing here is a take-off the model is missing. A field that carries an element's data
#: does NOT belong in this list: it belongs in the model.
REPORT_ONLY = {
    "duplicate_walls",                     # walls merged as duplicates, with their ids
    "refused_face_pairs",                  # face pairs refused, with the reason
    "room_note",                           # a sentence about the rooms
    "thickness_excluded",                  # layers excluded from the thickness reading
    "thickness_excluded_count",            # how many
    "thickness_needs_drawing_decision",    # thicknesses the drawing has to settle
    "thickness_not_a_wall_count",          # how many layers were not walls
}


def test_a_plan_field_is_either_in_the_model_or_named_as_report_only():
    plan = recognise(open_drawing(DRAWING))
    model = build_model(DRAWING)
    missing = set(plan) - set(model)
    undeclared = missing - REPORT_ONLY
    assert not undeclared, (
        "these plan fields reach neither the model nor the report: "
        f"{sorted(undeclared)}. Carry them in the model, or name them in REPORT_ONLY with what "
        "they are, so a value the reader computes is never dropped in silence")


def test_the_two_that_were_dropped_are_in_the_model_now():
    model = build_model(DRAWING)
    assert "hatch_fills" in model
    assert "slabs" in model
    assert isinstance(model["hatch_fills"], dict)
    assert isinstance(model["slabs"], list)
