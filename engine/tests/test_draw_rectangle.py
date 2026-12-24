"""A rectangle stated in words is drawn by a tool, not looked for in a file.

The defect this pins: the chat surface had 107 tools and none of them drew a shape from a size.
A model asked to "draw a rectangle 6x4 m in Core" tried model.build (needs a drawing) and then
dwg.inspect on "example.dwg", a file that does not exist. draw.rectangle is that missing verb:
no kernel, no thickness, no file of the person's touched.
"""
import json

from continuum_mcp.server import create_mcp_server


def _tool():
    m = create_mcp_server()
    return {t.name: t for t in m._tool_manager.list_tools()}["draw.rectangle"]


def test_six_by_four_metres_is_6000_by_4000_mm_and_says_where_it_came_from():
    got = json.loads(_tool().fn(width_mm=6000, height_mm=4000, at_mm=[0, 0],
                                unit="m", said="6x4 متر"))
    assert got["size_mm"] == [6000.0, 4000.0]
    assert got["converted_from"] == "m"
    assert got["said"] == "6x4 متر"
    assert got["area_m2"] == 24.0


def test_four_walls_are_written_as_a_closed_rectangle():
    got = json.loads(_tool().fn(width_mm=6000, height_mm=4000, at_mm=[0, 0], unit="m", said="6x4 m"))
    assert got["elements"] == ["W001", "W002", "W003", "W004"]
    model = json.load(open(got["path"], encoding="utf-8"))
    corners = [(w["start"], w["end"]) for w in model["walls"]]
    assert corners[0][0] == [0.0, 0.0] and corners[2][0] == [6000.0, 4000.0]
    # each wall ends where the next begins: a closed loop, not four loose lines
    for i in range(4):
        assert corners[i][1] == corners[(i + 1) % 4][0], corners
    assert all(w["thickness"] == 0.0 for w in model["walls"])


def test_a_side_of_zero_is_refused_by_name():
    try:
        _tool().fn(width_mm=0, height_mm=4000, at_mm=[0, 0], unit="m", said="0x4 m")
    except ValueError as refused:
        assert "size_refused" in str(refused)
    else:
        raise AssertionError("a zero side was drawn")


def test_it_is_on_the_chat_surface():
    from continuum_mcp.agent.chat_tools import CHAT_TOOL_ALLOW
    assert "draw.rectangle" in CHAT_TOOL_ALLOW
