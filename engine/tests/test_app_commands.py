"""The command table: one place, and the properties that make it safe to hand to a model.

What these hold: every row is well formed, the catalogue answers with all of them, a name
nobody has comes back with the closest one instead of a stack trace, the values that reach the
window are checked against lists written in the table (never a number or a path from a model),
a write does not run from a sentence, and the tool surface stays under its ceiling.
"""
from __future__ import annotations

import json

import pytest


def test_every_row_is_well_formed_and_unique():
    from continuum_mcp.agent import actions

    seen = set()
    for name, args, write, ui, said in actions.TABLE:
        assert name and name not in seen, name
        seen.add(name)
        assert isinstance(args, tuple) and all(isinstance(a, str) and a for a in args), name
        assert isinstance(write, bool), name
        assert isinstance(ui, str), name
        assert isinstance(said, str), name
        # A read that the window performs has to say what it did; an engine-only row may have
        # no sentence, and only the one honest gap does.
        if ui and name != "diag.selfcheck":
            assert said, name


def test_the_catalogue_is_the_table_and_the_count_is_the_one_we_agreed():
    from continuum_mcp.agent import actions

    listed = actions.command("list")
    assert listed["status"] == "ok"
    assert listed["count"] == len(actions.TABLE) == 75
    assert {row["action"] for row in listed["actions"]} == set(actions.names())


def test_a_name_nobody_has_comes_back_with_the_closest_one():
    from continuum_mcp.agent import actions

    out = actions.command("core.zom")
    assert out["status"] == "refused"
    assert out["code"] == "NO_SUCH_ACTION"
    assert "core.zoom" in out["said"], out["said"]

    far = actions.command("xyzzy")
    assert far["status"] == "refused"
    assert "list" in far["said"]


def test_a_screen_or_a_language_outside_the_list_is_refused_with_the_list():
    from continuum_mcp.agent import actions

    bad_screen = actions.command("screen.show", {"screen": "root"})
    assert bad_screen["status"] == "refused"
    assert "settings" in bad_screen["said"]

    bad_lang = actions.command("lang.set", {"lang": "fr"})
    assert bad_lang["status"] == "refused"

    ok = actions.command("screen.show", {"screen": "core"})
    assert ok["status"] == "ok"
    assert ok["ui"] == {"action": "screen", "args": {"screen": "core"}}
    assert "النواة" in ok["said"]


def test_a_path_that_leaves_the_working_folder_never_reaches_the_window():
    from continuum_mcp.agent import actions

    for path in ("../../etc/passwd.dxf", "/etc/shadow", "", "notes.txt"):
        out = actions.command("core.open", {"path": path})
        assert out["status"] == "refused", path
        assert "ui" not in out, path

    ok = actions.command("core.open", {"path": "/home/someone/plan.dxf"})
    assert ok["status"] == "ok"
    assert ok["ui"]["action"] == "core.open"


def test_a_write_does_not_run_from_one_sentence():
    from continuum_mcp.agent import actions

    # Valid arguments, so the only thing that can stop a write is the gate itself and not a
    # value check standing in front of it.
    valid = {"screen": "core", "lang": "en", "path": "/home/someone/plan.dxf",
             "url": "https://example.com"}
    for name, args, write, _ui, _said in actions.TABLE:
        if not write:
            continue
        given = {a: valid.get(a, "x") for a in args}
        out = actions.command(name, given)
        assert out["status"] == "needs_approval", (name, out)
        assert "ui" not in out, name


def test_the_selfcheck_row_says_it_is_not_in_this_build():
    from continuum_mcp.agent import actions

    out = actions.command("diag.selfcheck")
    assert out["status"] == "refused"
    assert out["code"] == "NOT_IN_THIS_BUILD"
    assert "مش متاح" in out["said"]


def test_the_tool_surface_stays_under_its_ceiling():
    """The number a small model can afford. It was 5,234 when app.command landed, and the
    ceiling is what leaves a 4,096-token model room to answer.

    5,200 = ten tools at 520 characters; the catalogue's own average is 472 a tool. The
    per-tool ceiling lives beside this one in test_chat_tools.py, where the table is printed.
    """
    from continuum_mcp.agent.chat_tools import chat_registry, tool_specs

    total = sum(len(json.dumps(spec, ensure_ascii=False)) for spec in tool_specs(chat_registry()))
    assert total <= 5200, total


def test_the_one_tool_is_offered_and_lists_the_rest():
    from continuum_mcp.agent.chat_tools import chat_registry, tool_specs

    names = {spec["function"]["name"] for spec in tool_specs(chat_registry())}
    assert "app.command" in names
    spec = next(s for s in tool_specs(chat_registry()) if s["function"]["name"] == "app.command")
    assert "action" in spec["function"]["parameters"]["properties"]
    assert len(spec["function"]["description"]) <= 800
