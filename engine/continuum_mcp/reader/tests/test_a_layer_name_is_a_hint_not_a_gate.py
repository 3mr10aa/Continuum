"""A layer's name is a hint, not a gate.

Amr's own drawing puts its walls on layer `0`, the layer every export leaves them on, and the
reading gave zero walls and `complete: true`. The cause was not the geometry rule: the rule
looked for a pair of faces that "joined" another pair, and it counted two parallel pairs lying
on the same line as joined while skipping the perpendicular pair at a corner. A room's four
walls therefore joined nothing, the layer was written off as furniture, and the drawing came back
empty with a clean bill of health.

The three cases below are the ones Amr named, and they are checked together because a fix that
wins one and loses another is not a fix:

  - walls on layer `0` read as walls;
  - walls on a layer named for walls read exactly as they did before;
  - a bed drawn with a double border beside the room is not a fifth wall, and its lines are
    recorded by layer as linework that entered nothing.

The bed is the guard. A rule that makes the layer-0 room readable by loosening the join test
also makes every double-line piece of furniture a wall, and the count would go from zero to
eight with nobody the wiser.
"""

import math
import os

import ezdxf


def _pair(msp, layer, x1, y1, x2, y2, thickness):
    """One wall as the drawing draws it: two faces, `thickness` apart."""
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy)
    nx, ny = -dy / length * thickness, dx / length * thickness
    msp.add_line((x1, y1), (x2, y2), dxfattribs={"layer": layer})
    msp.add_line((x1 + nx, y1 + ny), (x2 + nx, y2 + ny), dxfattribs={"layer": layer})


def _room(msp, layer, width, height, thickness):
    inner = [(0.0, 0.0), (width, 0.0), (width, height), (0.0, height)]
    for index in range(4):
        x1, y1 = inner[index]
        x2, y2 = inner[(index + 1) % 4]
        _pair(msp, layer, x1, y1, x2, y2, thickness)


def _bed(msp, layer):
    """2,000 x 1,600 with a 100 mm border: furniture drawn exactly like a small room."""
    x0, y0, width, height, thickness = 1000.0, 1000.0, 2000.0, 1600.0, 100.0
    inner = [(x0, y0), (x0 + width, y0), (x0 + width, y0 + height), (x0, y0 + height)]
    for index in range(4):
        x1, y1 = inner[index]
        x2, y2 = inner[(index + 1) % 4]
        _pair(msp, layer, x1, y1, x2, y2, thickness)


def _drawing(tmp_path, name, layer, bed=False):
    path = os.path.join(str(tmp_path), name + ".dxf")
    document = ezdxf.new("R2000", setup=False)
    document.header["$INSUNITS"] = 4  # millimetres
    space = document.modelspace()
    _room(space, layer, 6000.0, 4000.0, 230.0)
    if bed:
        _bed(space, layer)
    document.saveas(path)
    return path


def _read(tmp_path, name, layer, bed=False):
    from continuum_mcp.reader import build_model

    return build_model(_drawing(tmp_path, name, layer, bed))


def test_a_room_on_layer_zero_is_walls(tmp_path):
    model = _read(tmp_path, "room-on-zero", "0")
    assert model["counts"]["walls"] == 4, (
        "the drawing draws four 230 mm walls in a 6,000 x 4,000 room; the reading found "
        f"{model['counts']['walls']}. Walls on layer `0` are still walls.")
    assert model["ledger"]["complete"] is True, model["ledger"].get("lost_linework")


def test_a_layer_named_for_walls_reads_as_before(tmp_path):
    model = _read(tmp_path, "room-named", "A-WALL")
    assert model["counts"]["walls"] == 4
    assert model["ledger"]["complete"] is True, model["ledger"].get("lost_linework")


def test_a_bed_beside_the_room_is_not_a_fifth_wall(tmp_path):
    model = _read(tmp_path, "room-and-bed", "0", bed=True)
    assert model["counts"]["walls"] == 4, (
        "four walls and one bed on layer `0`; the reading found "
        f"{model['counts']['walls']} walls. The bed's double border joins at its own corners "
        "exactly as a room's walls do, and only its size separates it from a room.")
    lost = (model["ledger"].get("lost_linework") or {})
    assert lost.get("no_wall_layer_by_name", {}).get("0") == 8, (
        "the bed's eight lines entered nothing and the ledger has to say so by layer; "
        f"it says {lost}")
    assert model["ledger"]["complete"] is False, (
        "a drawing with eight unclaimed lines is not a complete reading")
