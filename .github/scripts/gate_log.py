"""The app's own gate failures, read from the log it writes.

Kept in a module of its own so the reading can be tested anywhere: `core_shot.py` is a Windows
script that touches `ctypes.windll` the moment it is imported, and a rule that can only be tested
on the machine it runs on is a rule that is tested once.
"""
from __future__ import annotations


def gate_failures_in(lines):
    """The app's own gate failures, read from its log.

    The app prints `GATE FAIL: ...` from `display_gate` and `strip_fits` and then carries on, so
    a frame can carry the app's own verdict that something on it is wrong and still come back
    with a zero. A frame whose app said GATE FAIL is not a frame this gate can pass: the line is
    the app's own sentence about what it drew, and a gate that reads the picture and not that
    sentence is reading half the evidence.
    """
    return [line.strip() for line in lines if "GATE FAIL" in line]


def gate_failure_count(lines):
    """The number the app prints at the end of a run: `gate failures: N`.

    Read as a number rather than by matching the failure text: the sentence can be reworded
    tomorrow, and a gate that greps for words goes quiet the day it does.
    """
    count = None
    for line in lines:
        text = line.strip()
        if "gate failures:" not in text:
            continue
        try:
            count = int(text.split("gate failures:", 1)[1].strip())
        except ValueError:
            return None
    return count


def gate_verdict_failures(lines):
    """How many gate failures a run left behind, from the count or, failing that, the lines.

    The count is the better evidence: it is one number the app prints on its way out. But a shot
    harness terminates the app instead of closing it, so the last line is never printed - and a
    gate that then read "no count" as "no failures" would be green on every frame. When there is
    no count, the lines the app printed while it ran are the evidence.
    """
    count = gate_failure_count(lines)
    seen = len(gate_failures_in(lines))
    if count is None:
        return seen
    # The count is the app's last word and the lines are what it printed while it ran. They can
    # only disagree when the wiring between them is broken - a gate that counted one thing and
    # printed another - and a broken wire is a failure, not a tie to settle in favour of the
    # nicer number. The larger of the two is the one that keeps the frame refused.
    return max(count, seen)
