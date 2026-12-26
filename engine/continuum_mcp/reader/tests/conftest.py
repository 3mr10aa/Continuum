# SPDX-License-Identifier: GPL-3.0-or-later
"""Drawings a test needs, in one place, so a skip can never be silent again.

The reader's tests that need a real drawing used to call pytest.skip where the drawing was
missing, and a skipped test is a green tick over a test that never ran - which is how 38 kernel
tests skipped while the suite read clean. The drawing is now data on the test
(`@pytest.mark.needs_drawing("26-3")`), one hook reads it, and CI reports every skip by name.
A full local run sets CONTINUUM_DRAWINGS_REQUIRED=1 and a missing drawing is a failure.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

DRAWINGS = {
    "26-3": Path("/downloads/26-3-fb5024a9.dxf"),
    "FLOOR": Path("/downloads/FLOOR-835be3c5.dxf"),
    "museum": Path("/downloads/museum-1-ascii-81b8247a.dxf"),
    "museum-binary": Path("/downloads/museum-1-binary-457d2bd8.dxf"),
    "hall": Path("/downloads/multipurpose-hall-plan-1-100-24-x-15-m-with-stage-and-courts-3e02c603.dxf"),
    "hotel-room": Path("/downloads/hotel-room-plan-1-50-twin-9d5d0a2b.dxf"),
    "sample-electrical": Path("/downloads/sample-electrical-layout-apartment-1-50-b795a7e1.dxf"),
    "column-placement": Path("/downloads/column_placement.dwg"),
    "floor-03": Path("/downloads/03-FLOOR-6b1f0a2c.dxf"),
    "holdout": Path(os.environ["HOLDOUT_DIR"]) if os.environ.get("HOLDOUT_DIR") else None,
}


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
        where = str(path) if path else f"${name.upper()}_DIR"
        if os.environ.get("CONTINUUM_DRAWINGS_REQUIRED"):
            pytest.fail(f"{item.nodeid}: the {name} drawing is required on this machine and is "
                        f"not there ({where})")
        pytest.skip(f"the {name} drawing is not on this machine ({where})")
