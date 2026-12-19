"""The drawing server's twenty tools, inside the platform's one tool surface.

The product owner settled the question on 11 December: not two products. The Revit
drawing server lives inside the application, alongside the MCP platform, and both
are one tool surface in one app. This module is that seam.

What "one" means here, concretely:

* one registry. `register_drawing_tools(mcp)` adds the drawing tools to the same
  FastMCP instance the platform's thirty tools live on, so `tools/list` returns
  fifty names, not two servers a client has to know about.
* one gate. A drawing tool that writes opens the same question ticket a platform
  write opens, and the questions are derived from the tool's own required
  arguments - so the person is asked about the exact fields the call needs.
* one log. Every drawing call is recorded in the same collector, with the same
  fields, so one query answers "what happened in that session".
* no second dispatcher. The call is passed to the drawing server's own `handle()`,
  which keeps its plan gate, its manifest and its refusals intact. We did not
  reimplement it and we did not bypass it.

A drawing call and a platform call that disagree about approval is a defect. There
is one place approval is decided: `continuum_mcp.security.questions`.
"""
from __future__ import annotations

import importlib
import importlib.util
import json
import sys
from pathlib import Path

from ..security.questions import asks_first_open

LEGACY_DIR = Path(__file__).resolve().parent / "legacy"

# Classified from the drawing server's own descriptions: "This is a write" in
# dwg.inspect's text, "It writes" in model.build's, and so on. A tool not in this
# table fails the drift test rather than defaulting to read.
DRAWING_TOOLS = {
    "dwg.inspect": "read",
    "model.build": "mutate",
    "rebar.generate": "mutate",
    "drawing.export": "mutate",
    "map.set": "mutate",
    "questions.answer": "mutate",
    "knowledge.propose": "mutate",
    "knowledge.test": "mutate",
    "knowledge.promote": "mutate",
    "run.resume": "mutate",
    "plan.renew": "mutate",
    "map.list": "read",
    "run.manifest": "read",
    "entities.list": "read",
    "run.status": "read",
    "run.log": "read",
    "questions.catalog": "read",
    "questions.pending": "read",
    "knowledge.list": "read",
    "knowledge.coverage": "read",
}


# The name the drawing server is loaded under. Its own relative imports resolve against it, so
# it is the real package path rather than a bare label.
LOADED_NAME = "continuum_mcp.drawing.legacy.server"


def _legacy():
    """Import the drawing server from its own directory, once.

    Loaded by path, not by the bare name `server`: the application has its own `server.py` at the
    tree root, and a bare import would hand back that module - which has no tool table - depending
    on what else has already been imported.
    """
    if LOADED_NAME in sys.modules:
        return sys.modules[LOADED_NAME]
    path = str(LEGACY_DIR)
    if path not in sys.path:
        sys.path.insert(0, path)
    # Loaded under its real package path, not under a bare name. The server does its own
    # relative imports (`from ..dwg_route import read_dwg`, the DWG reader the inspector
    # needs), and a module with no package cannot resolve one: every dwg.inspect call through
    # the chat answered "attempted relative import with no known parent package" before any
    # model was involved. The dotted name gives the module its package, so `..dwg_route`
    # resolves from the packaged tree and not from whatever directory the process started in.
    spec = importlib.util.spec_from_file_location(LOADED_NAME, LEGACY_DIR / "server.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[LOADED_NAME] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(LOADED_NAME, None)
        raise
    # The old name stays as an alias: anything that looked the module up by it keeps working.
    sys.modules.setdefault("revit_dwg_seed", module)
    return module


# What each drawing tool does, declared per tool the way programs/autodesk/gate.py declares its
# own: an explicit class for every name in the table, and a test that fails when a tool is added
# without one. The naming rule this replaces ("write" if the name contains write/create/save...)
# classed model.build and drawing.export as reads, because neither name contains any of those
# words, so two tools that change something ran with no approval at all.
#
# The class follows each tool's own description: dwg.inspect says "It is a read: nothing of the
# person's is changed"; model.build says "It writes: <base>/job.txt, runs/<run_id>/ and the model
# Revit saves at output".
DRAWING_TOOLS = {
    "dwg.inspect": "read",
    "model.build": "mutate",
    "rebar.generate": "mutate",
    "drawing.export": "mutate",
    "map.list": "read",
    "map.set": "mutate",
    "run.manifest": "read",
    "entities.list": "read",
    "run.status": "read",
    "run.log": "read",
    "questions.catalog": "read",
    "questions.pending": "read",
    "questions.answer": "mutate",
    "knowledge.list": "read",
    "knowledge.propose": "mutate",
    "knowledge.test": "read",
    "knowledge.promote": "mutate",
    "knowledge.coverage": "read",
    "run.resume": "mutate",
    "plan.renew": "mutate",
}


def drawing_tool_table() -> list:
    """The drawing server's own tool table: names, descriptions, input schemas."""
    return list(_legacy().TOOLS)


def call_drawing_tool(name: str, arguments: dict) -> dict:
    """Dispatch through the drawing server's own handler, not around it."""
    module = _legacy()
    captured: list = []

    def capture(*args):
        # the legacy result() is called as result(request_id, payload)
        captured.append(args[-1] if len(args) > 1 else args[0])

    original = module.result
    module.result = capture
    try:
        module.handle({"jsonrpc": "2.0", "id": "drawing-bridge",
                       "method": "tools/call",
                       "params": {"name": name, "arguments": arguments or {}}})
    finally:
        module.result = original
    if not captured:
        raise RuntimeError(f"the drawing server answered nothing for {name!r}")
    payload = captured[-1]
    if not isinstance(payload, dict):
        return {"result": payload}
    if payload.get("error"):
        raise RuntimeError(f"{name}: {payload['error'].get('message', 'error')}")
    # The legacy `result(request_id, payload)` hands us the payload itself. A whole JSON-RPC
    # message is accepted too, because a future caller may capture `send` instead of `result`.
    # Reading only `payload["result"]` made every drawing call answer {} - the defect this fixes.
    result = payload["result"] if "result" in payload and "jsonrpc" in payload else payload
    if isinstance(result, dict) and isinstance(result.get("content"), list):
        texts = [item.get("text") for item in result["content"] if isinstance(item, dict)]
        joined = "\n".join(text for text in texts if text)
        try:
            return json.loads(joined)
        except Exception:
            return {"text": joined, "isError": bool(result.get("isError"))}
    return result or {}


def questions_for(spec: dict, arguments: dict | None = None) -> list:
    """Ask the person to confirm the exact values this call will execute.

    A question that asks for a value the call does not use is worse than no question: the
    person answers one thing and a different thing runs. So each question carries the value
    that is about to be used, and the answer is a confirmation of it, not a new input.
    """
    arguments = dict(arguments or {})
    schema = spec.get("inputSchema") or {}
    required = list(schema.get("required") or [])
    if not required:
        required = list((schema.get("properties") or {}).keys())[:2]
    questions = []
    for field in required:
        value = arguments.get(field)
        shown = json.dumps(value, ensure_ascii=False) if value is not None else "(not set)"
        questions.append({"id": field, "kind": "confirm",
                          "question": f"{spec['name']}: run with {field} = {shown}?"})
    if not questions:
        questions.append({"id": "go", "kind": "confirm",
                          "question": f"{spec['name']}: run this call?"})
    return questions


def register_drawing_tools(mcp, *, collector=None, base_dir: str | None = None,
                           revit_exe: str | None = None) -> list:
    """Add the twenty drawing tools to the platform's single tool surface."""
    module = _legacy()
    import os
    resolved_exe = revit_exe or os.environ.get("CONTINUUM_REVIT_EXE") or None
    if base_dir or resolved_exe:
        class _Args:
            pass
        args = _Args()
        args.base = base_dir or os.environ.get("CONTINUUM_REVIT_BASE") or None
        args.revit_exe, args.timeout = resolved_exe, 600
        module.ARGS = args
    registered = []
    for spec in module.TOOLS:
        name = spec["name"]
        kind = DRAWING_TOOLS.get(name)
        if kind is None:
            raise RuntimeError(f"unclassified drawing tool {name!r}; classify it before shipping")
        registered.append(_register(mcp, spec, kind, collector))
    return registered


def _register(mcp, spec: dict, kind: str, collector):
    name = spec["name"]
    description = spec.get("description", "")

    def tool(arguments: dict | None = None, ticket: str = "", answers: dict | None = None) -> dict:
        arguments = dict(arguments or {})
        if kind == "mutate":
            blocked = asks_first_open(tool=name, intent=arguments,
                                      questions=questions_for(spec, arguments), ticket=ticket,
                                      answers=answers)
            if blocked is not None:
                return blocked
        try:
            outcome = call_drawing_tool(name, arguments)
        except Exception as exc:
            if collector is not None:
                collector.record("drawing_call", {"tool": name, "classification": kind,
                                                  "arguments": sorted(arguments),
                                                  "ok": False, "code": "TOOL_EXCEPTION",
                                                  "error": type(exc).__name__})
            raise
        # An empty answer is a failure. The collector exists so a silent failure cannot pass
        # as a healthy call, so it is recorded with a code and raised, never returned as {}.
        if not outcome:
            # A write that answers nothing is a failure and is raised. A read with no data is
            # not a success either: it comes back as a named empty result, so the record says
            # "no data" instead of showing a healthy call with an empty body.
            if kind == "mutate":
                if collector is not None:
                    collector.record("drawing_call", {"tool": name, "classification": kind,
                                                      "arguments": sorted(arguments),
                                                      "ok": False, "code": "EMPTY_ANSWER"})
                raise RuntimeError(f"{name} returned an empty answer; the drawing server said nothing")
            outcome = {"status": "empty", "code": "NO_DATA", "tool": name,
                       "note": "the drawing server had nothing to report for this call"}
        if collector is not None:
            collector.record("drawing_call", {"tool": name, "classification": kind,
                                              "arguments": sorted(arguments),
                                              "ok": (not outcome.get("isError")) and outcome.get("code") not in ("NO_DATA", "EMPTY_ANSWER"),
                                              "code": outcome.get("code", "")})
        return outcome

    tool.__name__ = name.replace(".", "_")
    tool.__doc__ = description
    mcp.tool(name=name, description=description)(tool)
    return name
