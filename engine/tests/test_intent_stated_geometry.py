"""A sentence that states its own shape and size is a build, and the numbers it read are shown.

The defect this pins: «ارسم مستطيل 6x4 متر في Core» came back as {"kind": "ask"} asking which
drawing to build from - a question about a drawing the sentence does not need, because the
geometry is in the words. And the size has to carry its unit: 6x4 read as millimetres is a
thousand times smaller than 6x4 m, and both draw a rectangle that looks right on screen.
"""
from continuum_mcp.agent.intent import detect, stated_geometry


def test_metres_become_millimetres_and_the_words_are_kept():
    plan = detect("ارسم مستطيل 6x4 متر في Core")
    assert plan["kind"] == "words", plan
    assert plan["geometry"]["size_mm"] == [6000.0, 4000.0]
    assert plan["geometry"]["said"] == "6x4 متر"
    assert plan["said_mm"] == "6000 x 4000 mm"


def test_the_same_size_in_millimetres_is_a_thousand_times_smaller():
    assert stated_geometry("مستطيل 6x4 مم")["size_mm"] == [6.0, 4.0]
    assert stated_geometry("مستطيل 6x4 متر")["size_mm"] == [6000.0, 4000.0]


def test_no_unit_is_asked_about_not_assumed():
    plan = detect("ارسم مستطيل 6x4")
    assert plan["kind"] == "ask", plan
    assert "متر" in plan["question"] and "مم" in plan["question"]
    assert stated_geometry("ارسم مستطيل 6x4") is None


def test_a_square_is_one_size_on_both_sides():
    assert stated_geometry("اعمل مربع 3 متر")["size_mm"] == [3000.0, 3000.0]


def test_the_ring_closes_on_the_stated_size():
    ring = detect("ارسم مستطيل 6x4 متر")["ring"]
    assert ring[0] == ring[-1]
    assert max(p[0] for p in ring) == 6000.0 and max(p[1] for p in ring) == 4000.0


def test_a_picture_is_still_a_picture():
    assert detect("ارسم صورة قطة") is None


def test_a_tool_name_is_a_preference_resolved_against_the_registry():
    """A name written in this file is not a fact about the registry.

    Measured on 24 December: intent.py named "core_geometry", the registry has
    "geometry_to_model", and a build the person had already confirmed died on unknown_tool.
    """
    from continuum_mcp.agent.intent import resolve_tool

    assert resolve_tool("build", "file", ["geometry_to_model", "dwg.inspect"]) == "geometry_to_model"
    # the same verb under its other name is still found
    assert resolve_tool("build", "file", ["core_geometry"]) == "core_geometry"
    # neither name present: refused here, before anything is called
    assert resolve_tool("build", "file", ["dwg.inspect", "products"]) is None
    assert resolve_tool("build", "words", ["draw.rectangle"]) == "draw.rectangle"
    assert resolve_tool("build", "words", ["solid_extrude"]) is None
