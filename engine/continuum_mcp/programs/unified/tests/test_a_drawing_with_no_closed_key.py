# SPDX-License-Identifier: GPL-3.0-or-later
"""A drawing the reader reports without a "closed" key is not a crash.

`eval-24.dxf` - a real drawing from the owner's Drive, 6.36 MB, 828 elements - stopped the whole
unified model with `KeyError: 'closed'`. Two places reached for the key: `_areas`, on every
polyline that could be a column, slab or room, and `_segments_of`, on every run of linework. The
reader is free not to report the key at all; the geometry says whether the shape closes - its
ends meet or they do not - and that is the answer the model needs.

The drawing itself is not in this repository (the corpus names it and the folder it lives in).
When it is not on this machine the corpus test skips by name; the two that build the shapes
themselves run everywhere.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[4]))          # engine/

from continuum_mcp.programs.unified import geometry as g  # noqa: E402
from continuum_mcp.programs.unified.model import _areas, _segments_of, build_model  # noqa: E402
from continuum_mcp.reader.tests.corpus import require  # noqa: E402


def test_a_polyline_with_no_closed_key_is_read_by_its_own_ends():
    """A square whose last point repeats its first is closed, key or no key."""
    square = {"type": "poly", "layer": "S-COLS", "handle": "1",
              "pts": [(0.0, 0.0), (600.0, 0.0), (600.0, 600.0), (0.0, 600.0), (0.0, 0.0)]}
    assert _segments_of(square) == [((0.0, 0.0), (600.0, 0.0)), ((600.0, 0.0), (600.0, 600.0)),
                                    ((600.0, 600.0), (0.0, 600.0)), ((0.0, 600.0), (0.0, 0.0))], \
        "the closing segment of a shape drawn without a closed flag is missing"
    open_shape = {"type": "poly", "layer": "S-COLS", "handle": "2",
                  "pts": [(0.0, 0.0), (600.0, 0.0), (600.0, 600.0)]}
    assert len(_segments_of(open_shape)) == 2, "an open shape was closed on its behalf"


def test_a_column_with_no_closed_key_becomes_a_column():
    """The same entity through `_areas`: it was the KeyError that stopped eval-24."""
    added = []

    def add(drawing, category, discipline, footprint, z0, z1, handle, layer, **props):
        added.append({"category": category, "footprint": footprint, "handle": handle})

    square = {"type": "poly", "layer": "S-COLS", "handle": "A1", "discipline": "struct",
              "pts": [(0.0, 0.0), (600.0, 0.0), (600.0, 600.0), (0.0, 600.0), (0.0, 0.0)]}
    _areas({"id": "d", "discipline": "struct", "level": "L01"}, {"slab_thickness": 200},
           [(square, "column", "struct")], [], 0.0, 3000.0, add)
    assert [a["category"] for a in added] == ["column"]
    assert abs(abs(g.area(added[0]["footprint"])) - 600.0 * 600.0) < 1.0, \
        "the column came out with the wrong footprint: the outline was not closed"


def test_a_real_drawing_with_no_closed_key_builds_a_model():
    """eval-24 as it is: the model is built, not stopped."""
    path = require("eval-24")
    project = {
        "name": "eval-24", "levels": [{"id": "L01", "name": "L01", "elevation": 0, "height": 3200}],
        "drawings": [{"id": "a", "path": str(path), "discipline": "arch", "level": "L01",
                      "offset": [0, 0], "rotation": 0}],
        "rules": {}, "layers": {},
        "defaults": {"wall_t_min": 75, "wall_t_max": 600, "beam_width": 250, "beam_depth": 500,
                     "column_width": 400, "column_depth": 400, "slab_thickness": 200,
                     "min_headroom": 2200, "support_reach": 100, "door_clear_depth": 600}}
    model = build_model(project)
    assert len(model["elements"]) > 0, "the drawing was read but nothing came out of it"
