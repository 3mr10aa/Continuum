"""The Autodesk program: forty tools inside the application's one tool surface.

The product owner's instruction on 11 December: the drawing server and the MCP platform are
not two products, and neither is this tool set. The Autodesk work (autodesk-mcp 0.3.0,
sha256 af628c5a799685d542fa289bd7287de5cb8c9b7d0d79c3575ccba6a2fb42d896) lives inside the
application as its Autodesk program, on the same surface as the platform's thirty tools and
the drawing server's twenty.

What "inside" means here, concretely:

* one registry. `register_autodesk_tools(mcp)` adds the forty tools to the same FastMCP
  instance everything else registers on, so `tools/list` returns one list rather than two
  servers a client has to know about.
* one gate. A tool that changes something opens the same question ticket a platform write
  opens (`continuum_mcp.security.questions.asks_first_open`), and the questions carry the
  values that are about to run, so the person confirms the call rather than re-typing it.
* one log. Every call is recorded in the same collector as a platform call and a drawing
  call, so one query answers "what happened in that session".
* no second dispatcher and no second server. The call goes through the program's own
  `mcp.handle()`, which keeps its audit journal, its `ToolError` handling and its lesson
  recorder intact. We did not reimplement them and we did not bypass them.
* the program's own entry point survives as a compatibility shim (`autodesk_mcp` at the tree
  root), because something outside this tree may invoke `python -m autodesk_mcp` today. The
  shim points at this package; it does not hold a second copy of the code.

The folder, so it can be read without opening a file:

    __init__.py      this seam: the registry entry, the classification, the compatibility note
    gate.py          the questions, the dispatch, the collector, the read/write classification
    surface.py       one typed wrapper per tool - generated from the program's own table
    build_surface.py regenerates surface.py and fails a check when it is stale
    tools/           the program itself: the forty tools, their CSI data, their LSP resource
    desktop_bridge/  the C# bridge for a live AutoCAD / Civil 3D (never built, never run)
    revit_appbundle/ the Revit add-in bundle the cloud ACT step needs
    scripts/         the program's own scripts (CSI import, demo, bridge verification)
    tests/           the program's own suites: test_all.py and test_csi.py
    examples/        the program's demo outputs and sample drawings
    docs/            the program's README, runbook, CSI report and standalone packaging
"""
from __future__ import annotations

from . import gate
from .gate import (ADDITIONAL_ASKING_TOOLS, AUTODESK_TOOLS, PROGRAM_TOOLS,  # noqa: F401
                   call_tool, questions_for, tool_table)

PROGRAM_NAME = "autodesk"
PROGRAM_TITLE = "Autodesk (AutoCAD, Civil 3D, Revit, APS, offline DXF)"

__all__ = ["AUTODESK_TOOLS", "PROGRAM_TOOLS", "PROGRAM_NAME", "PROGRAM_TITLE",
           "register_autodesk_tools", "autodesk_tool_table", "tool_table", "questions_for",
           "call_tool", "ADDITIONAL_ASKING_TOOLS"]


def autodesk_tool_table() -> list:
    """The program's tool table, named the way the drawing server's is (`drawing_tool_table`)."""
    return tool_table()


def register_autodesk_tools(mcp, *, collector=None, home: str | None = None) -> list:
    """Put the Autodesk tools on the application's one tool surface."""
    import os

    if home:
        # The program keeps its lessons and its audit journal under the application's data
        # directory, not in a second home of its own. A person who set the variable keeps it.
        os.environ.setdefault("AUTODESK_MCP_HOME", str(home))
    from . import surface

    gate.set_collector(collector)
    # The write key lives in the program's home. It is written by the local grant command and by
    # nothing else - not by a tool, not by the caller.
    gate.HOME = os.environ.get("AUTODESK_MCP_HOME") or str(home or "")
    registered = []
    for spec in tool_table():
        name = spec["name"]
        if name not in AUTODESK_TOOLS:
            raise RuntimeError(f"unclassified Autodesk tool {name!r}; classify it before shipping")
        wrapper = getattr(surface, gate.function_name(name), None)
        if wrapper is None:
            raise RuntimeError(f"{name!r} has no wrapper in surface.py; "
                               f"run python -m continuum_mcp.programs.autodesk.build_surface")
        mcp.tool(name=name, description=spec.get("description", ""))(wrapper)
        registered.append(name)
    return registered
