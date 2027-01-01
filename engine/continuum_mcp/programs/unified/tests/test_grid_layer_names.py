# SPDX-License-Identifier: GPL-3.0-or-later
"""A grid layer is a grid layer whatever the drafter called it - and a dimension layer is not one.

`LAYER_RULES` knew `GRID`, `محاور` and `محور`. On the owner's own drawings the grid lines sit on
layers called `AXIS`, `AXES`, `SD-Axes` and `a_ad_axis_2ndrank_U2`: 338 lines on 26-3 alone, with
93 short labels beside them, and none of it reached the model - so `GRID_MISMATCH` had nothing to
compare and stayed silent on a drawing full of grids.

The other half of this file is the guard: widening a rule is only safe if it does not swallow the
layers beside it. A dimension layer is not a grid line, and neither is a hatch or a text layer.

Two identical copies of a drawing must still report no conflict: a rule that reaches more lines
must not make the check cry on a pair that is registered.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[4]))          # engine/

from continuum_mcp.programs.unified.checks import run_checks  # noqa: E402
from continuum_mcp.programs.unified.model import DEFAULTS, _classifier, build_model, load_project  # noqa: E402
from continuum_mcp.reader.tests.corpus import require  # noqa: E402

LEVELS = [{"id": "L01", "name": "L01", "elevation": 0, "height": 3200}]


def project_with(path, offset=(0, 0), second=False):
    """A project the model itself accepts: `load_project` is what fills every default it reads."""
    drawings = [{"file": str(path), "id": "a", "discipline": "arch", "level": "L01",
                 "offset": [0, 0], "rotation": 0}]
    if second:
        drawings.append({"file": str(path), "id": "b", "discipline": "struct", "level": "L01",
                         "offset": list(offset), "rotation": 0})
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "project.json"
        file.write_text(json.dumps({"name": "a-drawing", "levels": LEVELS, "drawings": drawings,
                                    "defaults": {}, "rules": {}}), encoding="utf-8")
        return load_project(file)


def test_the_names_a_grid_line_is_drawn_under_are_all_read_as_grids():
    classify = _classifier({})
    for layer in ("A-GRID", "S-GRID", "S-GRID-IDEN", "AXIS", "AXES", "SD-Axes",
                  "a_ad_axis_2ndrank", "a_ad_axis_2ndrank_U2", "محور", "محاور", "grid-lines"):
        category, discipline, _rule = classify(layer)
        assert category == "grid", f"{layer} is a grid layer and was read as {category}"
        assert discipline == "G"


def test_a_dimension_layer_is_not_a_grid_layer():
    """The rule that was widened must not reach the layers beside it."""
    classify = _classifier({})
    for layer in ("A-ANNO-DIMS", "DIM", "DIMS", "S-DIM", "A-ANNO-TEXT", "HATCH", "A-WALL"):
        category, _discipline, _rule = classify(layer)
        assert category != "grid", f"{layer} was read as a grid layer"


def test_26_3_grids_are_read_and_a_misregistration_is_caught():
    """The drawing whose 338 axis lines were invisible: its grids are read, and two copies agree."""
    path = require("26-3")
    registered = build_model(project_with(path, second=True, offset=(0, 0)))
    assert registered["grids"], "no grid was read from a drawing whose axis layers carry hundreds of lines"
    assert [c for c in (registered.get("grid_conflicts") or [])] == [], \
        "two identical copies of the same sheet reported a misregistration"
    assert [r for r in run_checks(registered) if r["rule"] == "GRID_MISMATCH"] == []

    moved = build_model(project_with(path, second=True, offset=(2000, 0)))
    conflicts = moved.get("grid_conflicts") or []
    assert conflicts, "a sheet moved 2000 mm reported nothing"
    assert all(c["distance_mm"] > 50.0 for c in conflicts)
