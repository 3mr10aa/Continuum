"""The gate and the dispatch: what the Autodesk program shares with the rest of the application.

Three things live here and nowhere else:

* the classification - which of the forty tools changes something and must ask first;
* the questions - built from the tool's own arguments, carrying the values about to run;
* the dispatch - one call into the program's own `handle()`, with the answer unwrapped and
  every call recorded in the application's collector.

The surface itself (`surface.py`) is generated from the program's own tool table; this module
is what those generated functions call.
"""
from __future__ import annotations

import json

from ...security.questions import asks_first_open
from .tools import server as _server

#: Tools that change something outside the process: a drawing, a file, a cloud object, a
#: translation job, or the program's own lesson store. They ask before they act.
ADDITIONAL_ASKING_TOOLS = {
    # Starts a Model Derivative translation job: a real side effect in the person's APS account
    # that the program's own audit table does not list, so it is named here rather than left
    # as a read.
    "md_translate",
}

#: Every tool the program offers, name -> "mutate" | "read". Built from the program's own
#: audit table so a tool added there cannot be missing here without failing a test.
AUTODESK_TOOLS: dict[str, str] = {
    name: ("mutate" if (name in _server.mcp.audit_tools or name in ADDITIONAL_ASKING_TOOLS) else "read")
    for name in _server.mcp.tools
}

#: The names in the order the program registers them, for the instructions builder and tests.
PROGRAM_TOOLS = list(_server.mcp.tools)

#: The application's collector, set once when the program registers. One application, one
#: collector: a call from any program lands in the same record.
_collector = None


def set_collector(collector) -> None:
    global _collector
    _collector = collector


def tool_table() -> list:
    """The program's own tool table: names, descriptions and input schemas, unchanged."""
    return [{"name": spec.name, "description": spec.description, "inputSchema": spec.schema,
             "group": spec.group} for spec in _server.mcp.tools.values()]


def spec_of(name: str) -> dict:
    return next(spec for spec in tool_table() if spec["name"] == name)


def questions_for(spec: dict, arguments: dict | None = None) -> list:
    """Ask the person to confirm the exact values this call will execute.

    The same contract the drawing bridge uses: each question carries the value about to be
    used, so answering "yes" approves that call and nothing else. A question about a value the
    call does not use would be worse than no question at all.
    """
    arguments = dict(arguments or {})
    schema = spec.get("inputSchema") or {}
    required = list(schema.get("required") or [])
    if required:
        fields = required
    else:
        # No field is mandatory, so the question is about the values this call will actually
        # use - not about a field it leaves empty.
        fields = [field for field, value in arguments.items() if value is not None]
        if not fields:
            fields = list((schema.get("properties") or {}).keys())[:1]
    questions = []
    for field in fields:
        value = arguments.get(field)
        shown = json.dumps(value, ensure_ascii=False, default=str) if value is not None else "(not set)"
        questions.append({"id": field, "kind": "confirm",
                          "question": f"{spec['name']}: run with {field} = {shown}?"})
    if not questions:
        questions.append({"id": "go", "kind": "confirm", "question": f"{spec['name']}: run this call?"})
    return questions


def call_tool(name: str, arguments: dict) -> dict:
    """Dispatch through the program's own handler, not around it.

    `handle()` returns a JSON-RPC response whose result is an MCP tool result: content text,
    `isError`, and - when the tool answered with an object - `structuredContent`. The payload
    is what the caller asked for; an error result is raised rather than returned, because a
    caller that gets `{}` back cannot tell a silent failure from an empty answer.
    """
    response = _server.mcp.handle({"jsonrpc": "2.0", "id": "autodesk-program",
                                   "method": "tools/call",
                                   "params": {"name": name, "arguments": arguments or {}}})
    if not response or "result" not in response:
        detail = (response or {}).get("error", {}).get("message", "no result")
        raise RuntimeError(f"the Autodesk program answered nothing for {name!r}: {detail}")
    result = response["result"]
    payload = result.get("structuredContent")
    if payload is None:
        text = "\n".join(item.get("text", "") for item in (result.get("content") or [])
                         if isinstance(item, dict))
        try:
            payload = json.loads(text)
        except Exception:
            payload = {"text": text}
    if result.get("isError"):
        message = payload.get("error") if isinstance(payload, dict) else str(payload)
        raise RuntimeError(f"{name}: {message}")
    if not isinstance(payload, dict):
        return {"result": payload}
    return payload


def dispatch(name: str, arguments: dict, *, ticket: str = "", answers: dict | None = None) -> dict:
    """One call: check the arguments, open the question if it writes, run it, record it."""
    collector = _collector
    spec = spec_of(name)
    kind = AUTODESK_TOOLS[name]
    # `ticket` and `answers` are the envelope of the question, not part of what is being asked
    # about: leaving them in made the second call ask a question about the ticket and the
    # answers themselves, so answering produced more questions and the call never ran.
    protocol = {"ticket", "answers"}
    arguments = {key: value for key, value in arguments.items()
                 if value is not None and key not in protocol}
    missing = [field for field in (spec.get("inputSchema") or {}).get("required", [])
               if field not in arguments]
    if missing:
        raise ValueError(f"{name} needs {', '.join(missing)}")
    if kind == "mutate":
        blocked = asks_first_open(tool=name, intent=arguments,
                                  questions=questions_for(spec, arguments), ticket=ticket,
                                  answers=answers)
        if blocked is not None:
            return blocked
    try:
        outcome = call_tool(name, arguments)
    except Exception as exc:
        if collector is not None:
            collector.record("autodesk_call", {"tool": name, "classification": kind,
                                               "arguments": sorted(arguments), "ok": False,
                                               "code": "TOOL_EXCEPTION",
                                               "error": type(exc).__name__})
        raise
    if not outcome:
        if kind == "mutate":
            if collector is not None:
                collector.record("autodesk_call", {"tool": name, "classification": kind,
                                                   "arguments": sorted(arguments), "ok": False,
                                                   "code": "EMPTY_ANSWER"})
            raise RuntimeError(f"{name} returned an empty answer; the program said nothing")
        outcome = {"status": "empty", "code": "NO_DATA", "tool": name,
                   "note": "the Autodesk program had nothing to report for this call"}
    if collector is not None:
        collector.record("autodesk_call", {"tool": name, "classification": kind,
                                           "arguments": sorted(arguments),
                                           "ok": outcome.get("code") not in ("NO_DATA", "EMPTY_ANSWER"),
                                           "code": outcome.get("code", "")})
    return outcome


def function_name(name: str) -> str:
    """The Python name a tool's wrapper carries in `surface.py`."""
    return "tool_" + "".join(character if character.isalnum() else "_" for character in name)
