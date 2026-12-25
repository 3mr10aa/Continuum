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


def _persons_drawing():
    """One of Amr's own files, wherever this machine keeps it, or None.

    The test's subject is that a session tool touches none of the person's files. A machine with
    none of those files cannot ask that question, and a test that opens one fixed path stays red
    forever everywhere but his machine - a red build that returns nothing. Same convention as the
    other fixture tests: /downloads, or the folder CONTINUUM_DXF_FIXTURES names.
    """
    import os
    from pathlib import Path

    for folder in (os.environ.get("CONTINUUM_DXF_FIXTURES"), "/downloads"):
        if folder:
            candidate = Path(folder) / "26-3-fb5024a9.dxf"
            if candidate.is_file():
                return candidate
    return None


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


def test_it_is_off_the_fixed_surface_and_still_runs_by_name():
    """Off the surface is not gone.

    It is 1,134 characters - a fifth of the surface for one verb - so it left the list a small
    model is offered every message. What must not leave is the name: a sentence that states a
    size reaches it through the catalogue, and a call by that name still runs. Both halves are
    checked, because the failure mode is a tool that is removed from the surface and then
    answers `unknown_tool` for a sentence the program understands.
    """
    from continuum_mcp.agent.chat_tools import CHAT_TOOL_ALLOW, chat_catalogue
    from continuum_mcp.agent.intent import detect, run

    assert "draw.rectangle" not in CHAT_TOOL_ALLOW, "it came back onto the fixed surface"
    assert "draw.rectangle" in chat_catalogue().names(), "it left the catalogue too"

    class _App:
        def chat_tools(self):
            from continuum_mcp.agent.chat_tools import chat_registry
            return chat_registry()

        def chat_catalogue(self):
            return chat_catalogue()

    plan = detect("ارسم مستطيل 6x4 متر في Core")
    assert plan and plan.get("tool") == "draw.rectangle", plan
    out = run(_App(), plan)
    assert out.get("handled") is True, out
    result = out.get("result") or {}
    assert result.get("error") != "unknown_tool", out
    # The tool's own answer, wrapped in the envelope execute_call returns. The tool returns a
    # JSON string, so the envelope carries a string that holds a string: decoded twice here, and
    # the second decode is what the intent path does before it reads a size.
    payload = json.loads(result["content"])
    if isinstance(payload, str):
        payload = json.loads(payload)
    assert payload["size_mm"] == [6000.0, 4000.0], out
    assert payload["converted_from"] == "متر", out   # the word the sentence used, kept


def test_a_session_tool_writes_the_model_and_touches_none_of_the_persons_files():
    """The class `session` is a promise: the draft is the application's, not the person's.

    Checked on the file itself - sha256 and mtime of a person's file before and after - rather
    than on what the code says it will do.
    """
    import hashlib
    import os
    from pathlib import Path

    from continuum_mcp.agent.tool_classes import SESSION, declared

    assert declared("draw.rectangle") == (SESSION, "declared")

    person_file = _persons_drawing()
    if person_file is None:
        import pytest

        pytest.skip("26-3 is not on this machine: put 26-3-fb5024a9.dxf in /downloads, or set "
                    "CONTINUUM_DXF_FIXTURES to the folder that holds it")
    before = (hashlib.sha256(person_file.read_bytes()).hexdigest(), person_file.stat().st_mtime_ns)

    got = json.loads(_tool().fn(width_mm=6000, height_mm=4000, at_mm=[0, 0], unit="m", said="6x4 m"))

    after = (hashlib.sha256(person_file.read_bytes()).hexdigest(), person_file.stat().st_mtime_ns)
    assert before == after, "the person's file changed"

    written = Path(got["path"]).resolve()
    session_dir = Path(__file__).resolve().parent.parent / "data" / "session-models"
    assert written.parent == session_dir.resolve(), written
    assert os.path.isfile(written)
