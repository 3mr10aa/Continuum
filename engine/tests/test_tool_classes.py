"""Every tool the chat can offer says what it would do, and a new one cannot be born a read.

The bug: the chat classed a tool by looking for write/create/save inside its name. model.build
builds a model and drawing.export writes an export; neither name contains those words, so both
were reads - and a read is not refused and asks for no ticket, so two tools that change
something ran with no approval at all. The class is now declared per tool, in the table beside
the tools it describes, and these tests go red when a tool is added without one.
"""
import json
from pathlib import Path

import pytest

from continuum_mcp.agent import tool_classes
from continuum_mcp.agent.chat_tools import (CHAT_TOOL_ALLOW, chat_catalogue, chat_registry,
                                            execute_call,
                                            registry_with_drawing)
from continuum_mcp.agent.registry import ToolRegistry, ToolSpec
from continuum_mcp.drawing import DRAWING_TOOLS, drawing_tool_table


def test_every_drawing_tool_declares_its_class():
    names = [str(row.get("name") or "") for row in drawing_tool_table()]
    missing = [n for n in names if n and n not in DRAWING_TOOLS]
    assert not missing, f"drawing tools with no declared class: {missing}"
    extra = [n for n in DRAWING_TOOLS if n not in names]
    assert not extra, f"classes for tools the table no longer has: {extra}"


def test_every_autodesk_tool_declares_its_class():
    from continuum_mcp.programs.autodesk import gate
    names = [str(row.get("name") or "") for row in gate.tool_table()]
    missing = [n for n in names if n and n not in gate.AUTODESK_TOOLS]
    assert not missing, f"Autodesk tools with no declared class: {missing}"


def test_nothing_on_the_catalogue_is_classed_by_the_fallback():
    from continuum_mcp.agent.chat_tools import chat_catalogue
    tool_classes.UNDECLARED.clear()
    for name in chat_catalogue().names():
        kind, where = tool_classes.declared(name)
        assert where != "undeclared", f"{name} has no declared class"
        assert where != "name-rule", f"{name} is classed by its name, not by a declaration"


def test_a_tool_that_declares_nothing_is_a_write_and_says_so():
    tool_classes.UNDECLARED.clear()
    kind, where = tool_classes.declared("something.new_thing")
    assert kind == "write" and where == "undeclared"
    assert "something.new_thing" in tool_classes.UNDECLARED


def test_the_tools_that_change_something_are_writes_on_the_chat_surface():
    reg = chat_registry()
    # model.build left the small model's surface - on a machine without Revit it cannot even
    # reach its own refusal - but wherever it is offered it is still declared a write that needs
    # approval, and the catalogue is where that is checked now. Off the surface is not off the
    # gate: the class travels with the tool.
    assert "model.build" not in CHAT_TOOL_ALLOW
    spec = chat_catalogue().get("model.build")
    assert spec.permission == "write" and spec.requires_approval is True
    # app.command is one door onto 75 rows, so it cannot be classed by the door: it is a read
    # here and each row that writes is refused inside the handler. test_app_commands.py's
    # test_a_write_does_not_run_from_one_sentence is what proves the gate is on the row.
    spec = reg.get("app.command")
    assert spec.permission == "read"
    from continuum_mcp.agent import actions
    assert any(row[2] for row in actions.TABLE), "no write row to gate"
    for name in ("dwg.inspect", "run.status", "products"):
        spec = reg.get(name)
        assert spec.permission == "read" and spec.requires_approval is False, name
    # workspace_write and drawing.export left the small model's surface, but wherever they are
    # offered they are still declared writes that need approval - leaving the list changed
    # nothing about their class.
    for name in ("workspace_write", "drawing.export"):
        spec = chat_catalogue().get(name)
        assert spec is not None, name
        assert spec.permission == "write" and spec.requires_approval is True, name


def test_the_chat_offers_a_write_so_the_ticket_has_something_to_refuse():
    # app.command's write actions are the writes a person actually asks for, and they go
    # through the same gate workspace_write used to stand in for.
    assert "app.command" in CHAT_TOOL_ALLOW
    assert "app.command" in chat_registry().names()


def test_the_gate_is_checked_before_the_handler_runs():
    """A handler that refuses on its own must never be reached without a ticket.

    drawing.export refuses for want of the AutoCAD exporter. If that refusal came back before
    the approval sentence, a missing gate would hide behind an honest refusal - so the order is
    approval first, handler second, and this handler records that it was called.
    """
    calls = []
    reg = ToolRegistry()
    reg.register(ToolSpec(name="drawing.export", permission="write", requires_approval=True,
                          description="export", input_schema={"type": "object", "properties": {}},
                          handler=lambda: (calls.append(1),
                                           {"status": "refused", "code": "EXPORT_NEEDS_AUTOCAD"})[1]))
    got = execute_call(reg, {"name": "drawing.export", "arguments": {}}, chat_id="chat-1")
    said = json.loads(got["content"])
    assert said["error"] == "needs_approval"
    assert "drawing.export" in said["message"]
    assert calls == [], "the handler ran before the gate"
