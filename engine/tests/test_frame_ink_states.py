"""A frame with nothing in it: empty because the file has no solids, or broken.

The gate called `gate-user-drawing-hatch-3d.png` photographed while its canvas was the empty page,
because the file existed. The ink check found it (run 52262674371, step 96: `ink_px=0 of 500004`),
and the rule the user set on 28 December is that a frame may be recorded as empty - but only when
all three hold: the drawing's own counters say walls=0 and columns=0, another frame of the same
drawing drew, and the counters are not unknown. Every other empty frame is a failure. These tests
are that rule, one condition at a time.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".github" / "scripts" / "gate_photo.py"
WORKFLOW = ROOT / ".github" / "workflows" / "build-windows.yml"

spec = importlib.util.spec_from_file_location("gate_photo_under_test", SCRIPT)
gate_photo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate_photo)

REGION = 500004
PLAN = ("gate counters: walls=740 openings=335 columns=0 beams=0 stairs=0 foundations=0 "
        "rooms=9 points=97528")
SECTION = ("gate counters: walls=0 openings=0 columns=0 beams=0 stairs=0 foundations=0 "
           "rooms=0 points=0")


def test_a_frame_that_drew_is_drawn():
    assert gate_photo.classify_frame(71117, REGION, PLAN, 71117) == "DRAWN"


def test_an_empty_frame_of_a_file_with_no_solids_is_its_own_state():
    # The real numbers from run 52262674371: the section's plan view drew 11,080, its solid
    # view drew nothing, and the section has no walls or columns to show in 3D.
    assert gate_photo.classify_frame(0, REGION, SECTION, 11080) == "EMPTY-NO-SOLIDS"


def test_an_empty_frame_of_a_file_with_walls_is_blank_whatever_its_sibling_did():
    assert gate_photo.classify_frame(0, REGION, PLAN, 71117) == "BLANK"


def test_an_empty_frame_with_no_counters_is_blank_not_excused():
    assert gate_photo.classify_frame(0, REGION, "", 11080) == "BLANK"


def test_the_third_state_needs_a_frame_of_the_same_file_that_drew():
    assert gate_photo.classify_frame(0, REGION, SECTION, 0) == "BLANK"


def test_a_column_count_that_is_not_zero_keeps_the_frame_blank():
    counters = "gate counters: walls=0 openings=0 columns=4 beams=0"
    assert gate_photo.classify_frame(0, REGION, counters, 11080) == "BLANK"


def test_a_frame_with_no_baseline_is_not_measured():
    assert gate_photo.classify_frame(None, 0, PLAN, 71117) == "NOT-MEASURED"


def test_the_workflow_prints_the_third_state_and_still_throws_on_a_missing_frame():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "gate-user-frame.empty-no-solids" in text, (
        "the third state is written by gate_photo.py and nothing prints it: a state that exists "
        "only in a marker file is a state nobody reads")
    assert "gate-user-frame.missing" in text
    assert "throw $incomplete" in text, (
        "a missing frame no longer ends the step red - that is the gate that proved a picture "
        "was taken instead of a drawing drawn")
