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
    "dwg.inspect": "mutate",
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


LEGACY_MODULE_NAME = "continuum_drawing_server"


def _legacy():
    """Import the drawing server from its own directory, once.

    Loaded by path, under a name of its own, for two reasons. The application has its own
    `server.py` at the tree root, and a bare import would hand back that module - which has no tool
    table - depending on what else has already been imported. And `revit_dwg_seed` belongs to the
    product layer's drawing server, which registers these tools and answers the two product-specific
    refusals; taking that name would hand back a module with no tool table, or hand the product
    layer ours.
    """
    if LEGACY_MODULE_NAME in sys.modules:
        return sys.modules[LEGACY_MODULE_NAME]
    path = str(LEGACY_DIR)
    if path not in sys.path:
        sys.path.insert(0, path)
    spec = importlib.util.spec_from_file_location(LEGACY_MODULE_NAME, LEGACY_DIR / "server.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[LEGACY_MODULE_NAME] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(LEGACY_MODULE_NAME, None)
        raise
    return module


def plan_gate():
    """The plan gate's own module, loaded by the same seam as the drawing server.

    The gate is the engine's: it owns the five checks and the plan record. The product layer asks
    for a plan body through here rather than assembling one, because a body it built would be
    inventing the state the gate then checks.
    """
    return _legacy().gate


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
                           product: str = "revit", **product_params) -> list:
    """Add the twenty drawing tools to the platform's single tool surface.

    product and everything in product_params belong to the caller's product layer. The engine
    carries them to the drawing server's ARGS untouched - product under the name the host route
    reads, host_product - and never interprets, validates or rejects them. The set of product
    parameters grows as products are added, and an engine that knew what an AutoCAD was could not
    serve the next product. Passing them through is the whole job.
    """
    module = _legacy()
    import os
    # A fresh settings object on every registration. Reusing the last one would carry a previous
    # route's reader or executable into this one, and the reader decides whether a ticket applies.
    class _Args:
        pass
    args = _Args()
    args.base = (base_dir or os.environ.get("CONTINUUM_REVIT_BASE")
                 or getattr(args, "base", None))
    args.host_product = product
    args.revit_exe = (product_params.get("revit_exe")
                      or os.environ.get("CONTINUUM_REVIT_EXE") or None)
    args.timeout = product_params.get("timeout") or getattr(args, "timeout", None) or 600
    for name, value in product_params.items():
        if value is not None:
            setattr(args, name, value)
    module.ARGS = args
    registered = []
    for spec in module.TOOLS:
        name = spec["name"]
        kind = DRAWING_TOOLS.get(name)
        if kind is None:
            raise RuntimeError(f"unclassified drawing tool {name!r}; classify it before shipping")
        registered.append(_register(mcp, spec, kind, collector, module))
    return registered


#: The tools a route's reader answers instead of the writing host. On such a route the call writes
#: nothing - no job file, no run directory, no dump - so it is a read and needs no ticket.
READER_ANSWERED = frozenset({"dwg.inspect"})


def reader_answers(module) -> bool:
    """Whether this route reads through a reader rather than through the writing host.

    This is the one condition: the drawing server's hook uses it to decide whether to call the
    reader, and the ticket gate uses it to decide whether a ticket applies. Two conditions would
    drift, and the drift would be a call that writes without a ticket.
    """
    return callable(getattr(getattr(module, "ARGS", None), "reader", None))


def kind_for(name: str, module) -> str:
    """The kind of one tool on this route: a mutate everywhere except where a reader answers it."""
    kind = DRAWING_TOOLS[name]
    if kind == "mutate" and name in READER_ANSWERED and reader_answers(module):
        return "read"
    return kind


def _register(mcp, spec: dict, kind: str, collector, module):
    name = spec["name"]
    description = spec.get("description", "")

    def tool(arguments: dict | None = None, ticket: str = "", answers: dict | None = None) -> dict:
        arguments = dict(arguments or {})
        if kind_for(name, module) == "mutate":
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
