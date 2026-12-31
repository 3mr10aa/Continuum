"""A wall whose thickness the drawing does not settle is built and counted as assumed.

A layer whose pairs are a network of walls but whose thicknesses disagree was refused whole, and
a drawing that had walls came back with none. A wall of uncertain thickness is handled by its
certainty, not dropped with the drawing: it is built with the thickness it shows, marked
assumed, and counted apart from the measured ones.

Measured on eval-28.dxf (a reinforcement detail with two such layers, Renforcement and TABLE):
0 walls before, 88 assumed after, 0 measured. 26-3 stays at 220 measured and 0 assumed, which is
the guard: a drawing that reads its walls is not touched.
"""

import math
import os

import ezdxf


def _pair(msp, layer, x1, y1, x2, y2, thickness):
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy)
    nx, ny = -dy / length * thickness, dx / length * thickness
    msp.add_line((x1, y1), (x2, y2), dxfattribs={"layer": layer})
    msp.add_line((x1 + nx, y1 + ny), (x2 + nx, y2 + ny), dxfattribs={"layer": layer})


def _room(msp, layer, thickness):
    inner = [(0.0, 0.0), (6000.0, 0.0), (6000.0, 4000.0), (0.0, 4000.0)]
    for index in range(4):
        x1, y1 = inner[index]
        x2, y2 = inner[(index + 1) % 4]
        _pair(msp, layer, x1, y1, x2, y2, thickness)


def _drawing(tmp_path, name, second_thickness):
    path = os.path.join(str(tmp_path), name + ".dxf")
    document = ezdxf.new("R2000", setup=False)
    document.header["$INSUNITS"] = 4
    space = document.modelspace()
    # One layer, one room, two thicknesses: the pairs are a network, the thicknesses disagree.
    _room(space, "STRUCT", 200.0)
    _room(space, "STRUCT", second_thickness)
    document.saveas(path)
    return path


def test_walls_of_disagreeing_thickness_are_built_and_counted_assumed(tmp_path):
    from continuum_mcp.reader import build_model

    model = build_model(_drawing(tmp_path, "disagree", 520.0))
    counts = model["counts"]
    assert counts["walls_measured"] == 0, (
        "no thickness agrees here, so nothing is measured: " + str(counts))
    assert counts["walls_assumed"] > 0, (
        "the pairs are walls whatever their thickness; the reading found none: " + str(counts))
    assert counts["walls"] == counts["walls_measured"] + counts["walls_assumed"], counts
    assumed = [wall for wall in (model.get("walls") or [])
               if wall.get("certainty") == "assumed"]
    assert assumed, "every wall of uncertain thickness says so on the wall itself"
    assert {wall.get("thickness_source") for wall in assumed} == {"thicknesses_disagree"}


def test_a_drawing_whose_walls_agree_is_not_given_assumed_ones(tmp_path):
    from continuum_mcp.reader import build_model

    model = build_model(_drawing(tmp_path, "agree", 200.0))
    counts = model["counts"]
    assert counts["walls_measured"] > 0, counts
    assert counts["walls_assumed"] == 0, (
        "a drawing that reads its walls must not gain assumed ones beside them: " + str(counts))
