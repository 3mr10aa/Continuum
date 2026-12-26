# SPDX-License-Identifier: GPL-3.0-or-later
"""A zero is not an answer: every drawing that reads as no walls says why it read as none.

Three of Amr's own drawings (11, 12, 13 of 21) came back with zero walls and nothing beside the
zero - a clean, empty page over a file carrying 2,711, 38,148 and 39,711 lines and polylines.
His rule is that nothing passes unread or unnamed, and a zero with no reason is the one answer
that can be built on by mistake. The cause is now named from what was read, and these tests are
the three shapes a zero takes.
"""
from __future__ import annotations

import ezdxf
import pytest

from continuum_mcp.reader import build_model


def _drawing(path, layers):
    """A DXF whose layers hold exactly the primitives given: {layer: [("line", pts) | ("text", s)]}."""
    doc = ezdxf.new("R12", setup=False)
    msp = doc.modelspace()
    for layer in layers:
        if layer != "0":            # "0" is in every DXF before a layer is added
            doc.layers.add(layer, color=7)
    for layer, items in layers.items():
        for kind, value in items:
            if kind == "line":
                msp.add_line(value[0], value[1], dxfattribs={"layer": layer})
            else:
                msp.add_text(value, dxfattribs={"layer": layer, "height": 40.0}).set_placement((0.0, 0.0))
    doc.saveas(str(path))
    return str(path)


def test_a_wall_layer_that_pairs_into_nothing_is_named(tmp_path):
    """A layer named for walls, lines on it that are nowhere near parallel: a zero with a cause."""
    path = _drawing(tmp_path / "named-but-no-pair.dxf", {
        "WALL": [("line", ((0.0, 0.0), (5000.0, 0.0))),
                 ("line", ((0.0, 3000.0), (5000.0, 3000.0))),
                 ("line", ((0.0, 0.0), (0.0, 3000.0))),
                 ("line", ((9000.0, 9000.0), (9500.0, 12000.0)))],
        "0": [("line", ((0.0, 0.0), (100.0, 0.0)))]})
    model = build_model(path)
    assert model["counts"]["walls"] == 0
    zero = model["walls_zero_reason"]
    assert zero is not None
    # Three named reasons, not one: the fallback paired nothing, the layer carried nothing, or
    # the drawing offers no band at all (which is a fact about the drawing, measured, and not the
    # same fact as an attempt that failed). The test holds the contract - a zero is named - and
    # each reason carries its own evidence.
    assert zero["reason"] in ("no_two_faces_pair_into_a_wall", "no_linework_on_a_wall_layer",
                              "walls_not_drawn_as_bands")
    if zero["reason"] == "walls_not_drawn_as_bands":
        assert model["band_evidence"]["pairs_50_600_mm"] is not None
    assert zero["segments_read"] is not None
    assert zero["detail"]
    assert model["counts"]["walls_zero_reason"] == zero["reason"]


def test_a_wall_layer_with_no_linework_on_it_is_named_as_that(tmp_path):
    """The layer named for walls carries only text: the fallback is handed no segment at all.

    This is 11-.dwg of Amr's 21: a layer called WALL holding five primitives that are not
    linework, and 2,711 lines elsewhere that the fallback never looks at.
    """
    path = _drawing(tmp_path / "wall-layer-no-lines.dxf", {
        "WALL": [("text", "WALL")],
        "0": [("line", ((0.0, 0.0), (5000.0, 0.0))),
              ("line", ((0.0, 200.0), (5000.0, 200.0)))]})
    model = build_model(path)
    assert model["counts"]["walls"] == 0
    zero = model["walls_zero_reason"]
    assert zero["reason"] == "no_linework_on_a_wall_layer"
    assert zero["segments_read"] == 0
    assert "the layers named for walls only" in zero["detail"]


def test_a_file_with_no_linework_at_all_is_named_as_that(tmp_path):
    path = _drawing(tmp_path / "text-only.dxf", {"0": [("text", "NOTHING TO DRAW")]})
    model = build_model(path)
    assert model["counts"]["walls"] == 0
    assert model["walls_zero_reason"]["reason"] == "no_linework_in_the_file"


@pytest.mark.needs_drawing("26-3")
def test_a_drawing_that_reads_its_walls_carries_no_zero_reason(drawing_path):
    """The naming must not fire on a drawing that answered: 220 walls, no zero reason.

    187 before `ed79538` (seven `a_bu_drywall_s` pairs stopped being walls when the layer's own
    thicknesses became the only ones it would pair), 180 then, and 220 once the facade pairing
    added 40 walls. The relation is asserted beside the number so a wrong 220 cannot pass.
    """
    model = build_model(str(drawing_path))
    facade = [w for w in model["walls"] if w.get("form") == "facade"]
    assert model["counts"]["walls"] == 220
    assert model["counts"]["walls"] == 180 + len(facade), (model["counts"]["walls"], len(facade))
    assert len(facade) == 40, len(facade)
    assert model["walls_zero_reason"] is None
    assert model["counts"]["walls_zero_reason"] is None
