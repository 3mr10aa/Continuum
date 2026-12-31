"""The frame taken during the read, when there was no read left to be inside.

Run 52956278952, step 98, failed with two lines from the same second:

    12:02:25 gate user drawing: Overall_Plan.dwg 302233 bytes sha256=8b470d9f... -> out\\gate-user-drawing.png
    12:02:25 gate frame ink: gate-user-drawing.png ink_px=71117 of 500004 - DRAWN
    12:02:25 GATE INCOMPLETE - gate-user-drawing.png is the loading frame byte for byte

The page had the drawing. The second file was the same picture, because the read was answered
before the eight-second frame and `core_shot.py` wrote the finished page under the loading name.
The gate was right to refuse two names for one picture and wrong about what it proved.

So the shot now looks at the log at the moment of the picture: a drawing already on screen means
there is no loading frame, and it says so instead of writing one. These tests are that rule, on
both sides of it - the shot that decides, and the gate that reads the decision.
"""
from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / ".github" / "scripts"
# core_shot.py draws with Pillow and grabs the screen. Pillow is an extra of the engine, not a
# dependency of this suite, and this suite is where the rule has to hold: the rule under test
# compares a log line with a name, and a missing picture library must not be able to turn that
# into "no test ran". The stand-in is only for the import; nothing here draws.
if "PIL" not in sys.modules:
    _pil = types.ModuleType("PIL")
    for _name in ("Image", "ImageDraw", "ImageGrab"):
        setattr(_pil, _name, types.SimpleNamespace())
    sys.modules["PIL"] = _pil
# core_shot.py imports its sibling gate_log the way the workflow runs it, with the script's own
# directory on the path. The test has to give it the same.
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def load(name):
    spec = importlib.util.spec_from_file_location(
        name + "_under_test", SCRIPTS / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


core_shot = load("core_shot")
gate_photo = load("gate_photo")

# The app's own line, the one the wait in core_shot.py watches for.
LOADED = ("app: page: opening C:\\d\\Overall_Plan.dwg\n"
          "app: page: applied \"نموذج\" path C:\\d\\Overall_Plan.dwg\n"
          "app: page: has_drawing=true\n")
READING = ("app: page: opening C:\\d\\Overall_Plan.dwg\n"
           "app: page: stage reading entities 12%\n")


def test_a_drawing_already_on_screen_means_no_loading_frame():
    # The fast case: the read landed before the picture, so there is nothing loading to record.
    assert core_shot.loading_frame_verdict(LOADED) == "skipped"


def test_a_drawing_still_being_read_is_a_loading_frame():
    # The slow case: the log has no has_drawing line yet, so the frame is of the read itself.
    assert core_shot.loading_frame_verdict(READING) == "taken"


def test_an_empty_log_is_a_loading_frame_not_a_skip():
    # A skip has to be observed. Nothing in the log is not the drawing being in.
    assert core_shot.loading_frame_verdict("") == "taken"


def test_the_shot_skipping_is_not_a_gate_failure():
    # Skipped, with the marker the shot writes, and no loading picture on disk.
    assert gate_photo.loading_frame_state(False, True, "", "8b470d9f") == "skipped"


def test_a_loading_frame_that_differs_is_the_evidence_it_claims_to_be():
    assert gate_photo.loading_frame_state(True, False, "aaaa", "bbbb") == "distinct"


def test_two_names_for_one_picture_is_the_failure():
    # Run 52956278952: the same sha256 on both sides. Not a pass, and not a loading frame.
    assert gate_photo.loading_frame_state(True, False, "8b470d9f", "8b470d9f") == "same"


def test_no_frame_and_no_reason_is_not_measured():
    assert gate_photo.loading_frame_state(False, False, "", "8b470d9f") == "missing"


def test_a_skipped_shot_and_a_written_frame_never_both_hold():
    # The shot either writes the picture or writes the marker; a state that claims both would
    # let a stale loading frame from an earlier run pass as this run's.
    assert gate_photo.loading_frame_state(True, True, "aaaa", "bbbb") == "distinct"
