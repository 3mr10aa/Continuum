# SPDX-License-Identifier: GPL-3.0-or-later
"""Drawings a test needs, in one place, so a skip can never be silent again.

The reader's tests that need a real drawing used to call pytest.skip where the drawing was
missing, and a skipped test is a green tick over a test that never ran - which is how 38 kernel
tests skipped while the suite read clean. The drawing is now data on the test
(`@pytest.mark.needs_drawing("26-3")`), one hook reads it, and CI reports every skip by name.
A full local run sets CONTINUUM_DRAWINGS_REQUIRED=1 and a missing drawing is a failure.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

# The corpus lives in one declared place, and this file says where: ci/drawings/corpus.json names
# the folder variable and every drawing in it, with the sha256 each file must have. It used to be a
# list of /downloads paths written in here - and /downloads is a sandbox that gets emptied, so four
# of the seven drawings stopped existing, every test that needed them skipped by name, and the
# suite read green. A path that names a place nobody declared is a path that disappears.
CORPUS_FILE = Path(__file__).resolve().parents[4] / "ci" / "drawings" / "corpus.json"


def _corpus():
    data = json.loads(CORPUS_FILE.read_text(encoding="utf-8"))
    root = os.environ.get(data["root_env"]) or None
    paths = {}
    for entry in data["drawings"]:
        if entry.get("env"):
            value = os.environ.get(entry["env"]) or None
            paths[entry["name"]] = Path(value) if value else None
        else:
            paths[entry["name"]] = (Path(root) / entry["file"]) if root else None
    return data, paths


CORPUS, DRAWINGS = _corpus()


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "needs_drawing(name): the test needs a drawing that may not be on this machine")


@pytest.fixture
def drawing_path(request):
    """The file for this test's own needs_drawing marker, so the marker and the file cannot drift.

    A test that names one drawing in a marker and reads another skips under the wrong name: the
    hall test carried a 26-3 marker and the skip said 26-3 was missing while the hall file was
    the one it needed. Reading the path from the marker makes that mismatch impossible.
    """
    for mark in request.node.iter_markers(name="needs_drawing"):
        name = mark.args[0] if mark.args else "?"
        path = DRAWINGS.get(name)
        if path is not None:
            return path
    raise LookupError("this test carries no needs_drawing marker, so there is no drawing to hand it")


def pytest_runtest_setup(item):
    for mark in item.iter_markers(name="needs_drawing"):
        name = mark.args[0] if mark.args else "?"
        path = DRAWINGS.get(name)
        if path is not None and path.exists():
            continue
        entry = next((one for one in CORPUS["drawings"] if one["name"] == name), {})
        if path is not None:
            why = f"the {name} drawing is not there ({path})"
        elif entry.get("env"):
            why = (f"the corpus is not declared: set {entry['env']} to the holdout folder "
                   f"(ci/drawings/corpus.json)")
        else:
            why = (f"the corpus is not declared: set {CORPUS['root_env']} to the folder that "
                   f"holds the drawings (ci/drawings/corpus.json)")
        if os.environ.get("CONTINUUM_DRAWINGS_REQUIRED"):
            pytest.fail(f"{item.nodeid}: {why}")
        pytest.skip(why)
