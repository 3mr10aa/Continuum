# SPDX-License-Identifier: GPL-3.0-or-later
"""The plot scale is about model space. The sheet is at print size and stays there.

A sheet laid out at 1:100 is drawn at the size it is printed: its title block is 851 mm wide
because the paper is 851 mm wide, not because the building is 85,100 mm wide. Scaling paper space
by the plot factor turns an 851 mm title into an 85 m one, and every number measured off the
sheet comes out wrong by the factor squared.

Two locks: the wrapper itself leaves paper primitives alone, and `recognise` run at a real 1:100
factor scales the model and not the sheet.
"""
from __future__ import annotations

import ezdxf
import pytest

from continuum_mcp.reader import open_drawing
from continuum_mcp.reader import plan as plan_module
from continuum_mcp.reader.plan import _Scaled, recognise


class _Stub:
    """The least a drawing has to be for the wrapper: primitives, and nothing else asked for."""

    def __init__(self, prims):
        self.prims = prims


def test_the_wrapper_scales_model_space_and_leaves_the_sheet_alone():
    drawing = _Stub([
        {"id": "M1", "space": "model", "type": "line", "layer": "A-WALL",
         "pts": [[0.0, 0.0], [600.0, 0.0]]},
        {"id": "P1", "space": "paper", "type": "line", "layer": "0",
         "pts": [[0.0, 0.0], [851.0, 0.0]]},
    ])
    scaled = _Scaled(drawing, 100.0)
    assert scaled.prims[0]["pts"][1][0] == 60000.0     # 600 mm on paper is 60 m at 1:100
    assert scaled.prims[1]["pts"][1][0] == 851.0       # the sheet is 851 mm because the paper is
    assert scaled.paper_prims_left_alone == 1


def _sheet_and_plan(path):
    doc = ezdxf.new("R12", setup=False)
    msp = doc.modelspace()
    doc.layers.add("WALL", color=7)
    # Two parallel faces 200 mm apart on a layer the reader names for walls: a wall it pairs.
    msp.add_line((0.0, 0.0), (600.0, 0.0), dxfattribs={"layer": "WALL"})
    msp.add_line((0.0, 200.0), (600.0, 200.0), dxfattribs={"layer": "WALL"})
    psp = doc.layout("Layout1")
    psp.add_line((0.0, 0.0), (851.0, 0.0))
    psp.add_line((0.0, 594.0), (851.0, 594.0))
    doc.saveas(str(path))
    return str(path)


def test_the_scaler_is_never_handed_a_sheet_primitive(tmp_path, monkeypatch):
    """At a real 1:100 factor the scaler sees model space only - no paper primitive reaches it.

    The paper split runs before the scale, and this locks that order: the scaler records what it
    was given, and every primitive in it is model space. A sheet reaching the scaler is how an
    851 mm title block becomes 85 m.
    """
    path = _sheet_and_plan(tmp_path / "one-to-100.dxf")
    drawing = open_drawing(path)
    assert [p for p in drawing.prims if p.get("space") == "paper"], \
        "the fixture must carry a sheet for this to prove anything"

    seen = []
    real_scaled = plan_module._Scaled

    class Recording(real_scaled):
        def __init__(self, inner, factor):
            seen.append([prim.get("space") for prim in inner.prims])
            super().__init__(inner, factor)

    monkeypatch.setattr(plan_module, "_plot_scale",
                        lambda d: {"factor": 100.0, "source": "test", "signals": {},
                                   "units_source": "file_header", "units_applied_mm": 1.0,
                                   "units_declared_mm": 1.0})
    monkeypatch.setattr(plan_module, "_Scaled", Recording)
    result = recognise(drawing)
    assert seen, "the fixture must reach the scaler for this to prove anything"
    for prims in seen:
        assert "paper" not in prims, "a sheet primitive reached the plot scaler"
    assert result["counts"]["sheet_only_primitives"] == 2
