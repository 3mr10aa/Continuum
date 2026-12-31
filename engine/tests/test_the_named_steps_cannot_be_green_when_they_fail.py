"""The steps that were made gates stay gates.

Five steps in the Windows workflow carried `continue-on-error: true` while their own comments
said the opposite - "a missing frame is a real failure", "a red would block a release", "it
reports, it does not gate" - and a flag that says a failure is not a failure turns a gate into
a decoration. Each script behind them already throws; the flag was the only thing between that
throw and a red run.

A comment cannot hold a rule that a one-line edit can undo. This test reads the workflow and
fails if any of the five gets the flag back.
"""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "build-windows.yml"

GATES = [
    "The frames, uploaded as soon as they exist",
    "The chat frames, uploaded as soon as they exist",
    "The glossary on his own clips - term recall with it and without it",
    "Every failure says what failed, in one sentence",
    "The update's third case - a stored pick the new build no longer has",
]


def steps():
    document = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return document["jobs"]["windows"]["steps"]


def step_named(name):
    for step in steps():
        if step.get("name") == name:
            return step
    raise AssertionError(f"no step called {name!r} in the Windows workflow - it was renamed, and "
                         "a renamed gate is a gate nobody is watching")


def test_each_gate_can_fail_the_run():
    for name in GATES:
        step = step_named(name)
        assert not step.get("continue-on-error"), (
            f"{name!r} carries continue-on-error: {step.get('continue-on-error')!r} - the step "
            "cannot fail the run, so whatever it measures is decoration")


def test_the_frame_uploads_fail_when_they_carry_nothing():
    # The flag and the action's own rule were saying opposite things: `if-no-files-found: error`
    # is the gate, and it only bites when the step is allowed to fail.
    for name in GATES[:2]:
        step = step_named(name)
        assert step.get("with", {}).get("if-no-files-found") == "error", (
            f"{name!r} no longer asks for a missing frame to be an error")


def test_no_other_step_gains_the_flag_quietly():
    # Not a count: a count is a number to update. This names the ones that still carry it, so a
    # new one has to be added here on purpose, with a reason, instead of appearing in a diff.
    carrying = {step.get("name") for step in steps() if step.get("continue-on-error")}
    assert carrying == {
        "The Settings screen, photographed with no mouse",
        "The keys page, photographed with no mouse",
        "The Core page, its plan and its solid view, photographed with no mouse",
        "The About page, photographed with no mouse, and checked where it must have ink",
        "The head row, closed and open, photographed with no mouse",
        "The chat transcript on Windows, day and night, photographed with no mouse",
        "The update prompt, over a real waiting state file, with no mouse",
        "The arena, open and after the swap, photographed with no mouse",
        "The terms list reaches the decoder - the same clip, with it and without it",
        "The installed app's Settings screen, photographed with no mouse",
        "The storage card with the wipe list open, photographed",
        "The installed app answers the microphone with the words in the clip",
        "Frames in the log as base64",
        "The gate's own frames, uploaded even when the gate is red",
    }
