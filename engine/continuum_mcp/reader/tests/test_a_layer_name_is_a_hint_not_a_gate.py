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


def test_the_named_layer_does_not_stop_the_geometry_being_asked(tmp_path):
    """Four walls on A-WALL used to end the search: the layer 0 room was never looked at.

    The names are a candidate, not a verdict. A drawing with one room on a layer named for
    walls and a second room on layer 0 has two rooms, and the reading has to find both.
    """
    path = os.path.join(str(tmp_path), "two-rooms.dxf")
    document = ezdxf.new("R2000", setup=False)
    document.header["$INSUNITS"] = 4
    space = document.modelspace()
    _room(space, "A-WALL", 6000.0, 4000.0, 230.0)
    inner = [(8000.0, 0.0), (14000.0, 0.0), (14000.0, 4000.0), (8000.0, 4000.0)]
    for index in range(4):
        x1, y1 = inner[index]
        x2, y2 = inner[(index + 1) % 4]
        _pair(space, "0", x1, y1, x2, y2, 230.0)
    document.saveas(path)

    from continuum_mcp.reader import build_model

    model = build_model(path)
    assert model["counts"]["walls"] == 8, (
        "four walls on A-WALL and four on layer 0; the reading found "
        f"{model['counts']['walls']}. A named wall layer answers for itself, not for the "
        "rest of the drawing.")


def test_a_floor_covering_is_not_asked_whether_it_is_a_wall(tmp_path):
    """The geometry claimed a carpet's edges on 26-3 and the drawing went from 220 to 484.

    A floor covering is drawn as long parallel lines and pairs exactly like a wall. The layer's
    own role says it is not structure, so it is not asked, and it is recorded by name.
    """
    path = os.path.join(str(tmp_path), "floor-covering.dxf")
    document = ezdxf.new("R2000", setup=False)
    document.header["$INSUNITS"] = 4
    space = document.modelspace()
    _room(space, "A-WALL", 6000.0, 4000.0, 230.0)
    _room(space, "A-FLOR-FINISH", 4000.0, 3000.0, 120.0)
    document.saveas(path)

    from continuum_mcp.reader import build_model

    model = build_model(path)
    assert model["counts"]["walls"] == 4, (
        "one room on A-WALL and a floor covering inside it; the reading found "
        f"{model['counts']['walls']} walls")
    refused = ((model["ledger"].get("lost_linework") or {})
               .get("layers_refused_by_geometry") or {})
    assert refused.get("A-FLOR-FINISH", {}).get("reason") == "layer_is_not_structure", refused


def test_a_claim_much_thinner_than_the_files_own_walls_is_refused(tmp_path):
    """The reference is the drawing's own walls, never a millimetre figure written in the code.

    A file whose walls are 200 mm and an unnamed layer claiming 80 mm pairs: half the file's own
    thickness. A partition drawing whose walls are all 100 mm keeps its walls, because 100 is
    the reference there.
    """
    path = os.path.join(str(tmp_path), "thin-claim.dxf")
    document = ezdxf.new("R2000", setup=False)
    document.header["$INSUNITS"] = 4
    space = document.modelspace()
    _room(space, "A-WALL", 6000.0, 4000.0, 200.0)
    # 4,000 x 3,000: big enough that only the thickness can refuse it, so the test measures
    # the reference rule and not the span floor.
    inner = [(1000.0, 1000.0), (5000.0, 1000.0), (5000.0, 4000.0), (1000.0, 4000.0)]
    for index in range(4):
        x1, y1 = inner[index]
        x2, y2 = inner[(index + 1) % 4]
        _pair(space, "SYMBOLS", x1, y1, x2, y2, 80.0)
    document.saveas(path)

    from continuum_mcp.reader import build_model

    model = build_model(path)
    assert model["counts"]["walls"] == 4, (
        f"four 200 mm walls and a 80 mm claim; the reading found {model['counts']['walls']}")
    refused = ((model["ledger"].get("lost_linework") or {})
               .get("layers_refused_by_geometry") or {})
    assert refused.get("SYMBOLS", {}).get("reason") == "thinner_than_the_drawings_own_walls", refused
