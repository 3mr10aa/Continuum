"""A sentence is read the same way whatever is on the screen behind it.

Two sentences share the verb «ارسم»: one asks for a picture and one asks for a model. The
Core page having a drawing open is what tells the second one what to build; it must not turn
the first one into a build. That is the whole of this file.
"""
from continuum_mcp.agent.intent import detect
from continuum_mcp.core_geometry import _drop_far_walls

DRAWING = "/downloads/26-3.dwg"


def test_a_picture_is_a_picture_even_with_a_drawing_open():
    assert detect("ارسم صورة قطة", open_drawing=DRAWING) is None


def test_a_build_uses_the_drawing_the_core_page_has_open():
    plan = detect("ارسم موديل", open_drawing=DRAWING)
    assert plan is not None
    assert plan["intent"] == "build"
    assert plan["path"] == DRAWING
    assert plan["open_drawing"] is True


def test_a_build_with_nothing_open_asks_which_drawing():
    plan = detect("ارسم موديل")
    assert plan is not None and plan["kind"] == "ask"
    assert plan["path"] == ""


def test_a_path_the_person_typed_wins_over_the_open_drawing():
    plan = detect("ارسم موديل من /downloads/other.dxf", open_drawing=DRAWING)
    assert plan["path"] == "/downloads/other.dxf"


def _model(walls):
    return {"walls": walls, "openings": []}


def _wall(i, x, y):
    return {"id": "W%d" % i, "layer": "A-WALL", "start": [x, y], "end": [x + 3000, y],
            "thickness": 200.0, "height": 3000.0}


def test_one_wall_outside_the_rest_is_kept():
    # A site boundary or a fence: one wall far from the building is still a wall.
    walls = [_wall(i, i * 3000, 0) for i in range(30)] + [_wall(99, 150000, 0)]
    model = _model(walls)
    assert _drop_far_walls(model)["count"] == 0
    assert len(model["walls"]) == 31


def test_a_handful_parked_far_away_is_left_out():
    # Two lines off a drawing of sixty: under 5%, so a legend or a detail, not a building.
    walls = [_wall(i, i * 3000, 0) for i in range(60)] + [_wall(90, 1700000, 0), _wall(91, 1700000, 4000)]
    model = _model(walls)
    assert _drop_far_walls(model)["count"] == 2
    assert len(model["walls"]) == 60
