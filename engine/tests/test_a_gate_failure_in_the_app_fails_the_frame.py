# SPDX-License-Identifier: GPL-3.0-or-later
"""The app's own gate failures are read as a number, and a frame that carries one is refused.

The shell prints `GATE FAIL: ...` from `display_gate` and `strip_fits` and carries on, so a run
can end green while the app said its own gate failed. The shot script reads the count the app
prints at the end (`gate failures: N`) and refuses the frame when it is not zero. The count is
read as a number: a check that greps for the failure sentence goes quiet the day the sentence is
reworded, which is the same defect wearing a different coat.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / ".github/scripts/gate_log.py"


def _script():
    spec = importlib.util.spec_from_file_location("gate_log_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_count_is_read_from_the_line_the_app_prints():
    script = _script()
    assert script.gate_failure_count(["app: gate failures: 0"]) == 0
    assert script.gate_failure_count(["app: gate failures: 3"]) == 3
    assert script.gate_failure_count(["app: core open: 12 ms"]) is None


def test_a_frame_with_a_gate_failure_is_not_a_frame_this_gate_passes():
    script = _script()
    lines = ["app: GATE FAIL: رقم في سطر عربي من غير عزل: 12.2 م",
             "app: gate failures: 1"]
    assert script.gate_failures_in(lines) == [lines[0]]
    assert script.gate_failure_count(lines) == 1


def test_the_count_that_matters_is_the_last_one_printed():
    script = _script()
    # a run that prints the line twice is read as it ended, not as it started
    assert script.gate_failure_count(["gate failures: 0", "gate failures: 2"]) == 2


def test_a_run_that_was_terminated_still_reports_its_failures():
    # A shot harness terminates the app, so the count line is never printed. Reading "no count"
    # as "no failures" would make every frame green, which is the defect this exists to catch.
    script = _script()
    lines = ["app: GATE FAIL: رقم في سطر عربي من غير عزل: 12.2 م",
             "app: GATE FAIL: حيطة W001"]
    assert script.gate_verdict_failures(lines) == 2
    assert script.gate_verdict_failures(["app: gate failures: 4"]) == 4
    # The count and the lines disagreeing is a broken wire, not a tie. A count of zero over a
    # line that says a gate failed used to pass, which made the counter able to hide its own
    # evidence: the larger of the two keeps the frame refused.
    assert script.gate_verdict_failures(["app: gate failures: 0", "app: GATE FAIL: x"]) == 1
    assert script.gate_verdict_failures(["app: gate failures: 5", "app: GATE FAIL: x"]) == 5


def test_a_frame_without_its_log_is_refused_rather_than_read_as_clean(tmp_path):
    # Absence of evidence is not zero: an app that never wrote a log may have died before it
    # drew anything, and a frame it left behind is not a photograph of a drawing.
    import sys
    if str(SCRIPT.parent) not in sys.path:
        sys.path.insert(0, str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location(
        "gate_photo_under_test", SCRIPT.parent / "gate_photo.py")
    photo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(photo)
    import pytest

    runner_temp = tmp_path / "runner-temp"
    runner_temp.mkdir()
    with pytest.raises(photo.Failure):
        photo.app_gate_failures(str(runner_temp), 0)

    # The app writes its log into a directory of its own under the runner's temp, one per shot -
    # not into the directory the frames are copied to. Reading the wrong path refused every frame
    # on run 52928922510, so this test writes it where `core_shot.py` writes it.
    shot = runner_temp / "tmp-shot-1"
    shot.mkdir()
    (shot / "app.log").write_text("app: starting\n", encoding="utf-8")
    with pytest.raises(photo.Failure):
        photo.app_gate_failures(str(runner_temp), 0)

    # A log that drew and reported no failures passes, and the count is read from it.
    (shot / "app.log").write_text(
        "app: page: applied \"نموذج\" path C:/d/a.dwg\napp: gate failures: 0\n", encoding="utf-8")
    assert photo.app_gate_failures(str(runner_temp), 0) == 0

    # A second shot that failed its own gate is not hidden by the first one that did not.
    other = runner_temp / "tmp-shot-2"
    other.mkdir()
    (other / "app.log").write_text(
        "app: page: applied \"نموذج\" path C:/d/b.dwg\n"
        "app: GATE FAIL: رقم في سطر عربي من غير عزل: 12.2 م\napp: gate failures: 0\n",
        encoding="utf-8")
    assert photo.app_gate_failures(str(runner_temp), 0) == 1
