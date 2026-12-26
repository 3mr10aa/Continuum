# SPDX-License-Identifier: GPL-3.0-or-later
"""One id names one body, on every drawing this machine has.

On 24 December the merged tree drew 441 bodies under 437 ids: S001 to S004 were a stair and a
floor plate each, because the stair's counter (model.py) and the slab's counter (plan.py) both
started at 1 behind the same letter. Nothing on the page looked wrong - the drawing drew, the
table counted, the totals agreed - and the two disagreed about what an id names: a click on
S001 selected two bodies in two places.

The case that failed is not the check. The map in conftest.py is walked in full, so a second
collision on a drawing nobody was looking at fails here too, and the failure names the id and
the bodies it is drawn as. A drawing that is not on this machine is skipped by name by the
hook in conftest.py - it is not a pass, and CONTINUUM_DRAWINGS_REQUIRED=1 turns it into one.

What this does not check: that the bodies are in the right place. An id that names one body
says nothing about where that body is drawn.
"""
from __future__ import annotations

import collections

import pytest

from continuum_mcp.reader import build_model

from .conftest import DRAWINGS


def pytest_generate_tests(metafunc):
    """One case per drawing in the map, each carrying its own needs_drawing marker.

    Parametrising the drawing and marking it in the same place is what keeps the two from
    drifting: a test that names one drawing in a marker and reads another skips under the
    wrong name, and a skip under the wrong name is a green tick over the wrong file.
    """
    if "drawing_name" in metafunc.fixturenames:
        metafunc.parametrize("drawing_name", [
            pytest.param(name, marks=pytest.mark.needs_drawing(name)) for name in sorted(DRAWINGS)
        ])


def test_one_id_names_one_body(drawing_name, drawing_path):
    model = build_model(str(drawing_path))
    elements = model["elements"]
    counted = collections.Counter(element["id"] for element in elements)
    twice = {name: times for name, times in counted.items() if times > 1}
    if twice:
        lines = []
        for name in sorted(twice):
            bodies = [(element["category"], element.get("footprint_reason"))
                      for element in elements if element["id"] == name]
            lines.append("%s names %d bodies: %s" % (name, twice[name], bodies))
        pytest.fail("%s: an id names one body, and these do not:\n  %s"
                    % (drawing_path.name, "\n  ".join(lines)))
    # And the ids are the bodies that were counted: nothing counted is drawn without an id,
    # and nothing is drawn that the counts do not know about.
    total = (len(model["walls"]) + len(model["piers"]) + len(model["openings"])
             + len(model["columns"]) + len(model["stairs"]) + len(model["rooms"])
             + len(model.get("slabs") or []))
    assert len(elements) == total, (len(elements), total, dict(counted.most_common(3)))
