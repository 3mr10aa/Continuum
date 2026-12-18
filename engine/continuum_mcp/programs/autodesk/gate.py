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
import os
import re
import shutil
import time
from pathlib import Path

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


#: The tools that run a command the model wrote. They are not a tool call with defined inputs -
#: they are raw text handed to AutoCAD - so they get their own questions: the exact command, where
#: it runs, and which paths it touches, before anything executes.
RAW_COMMAND_TOOLS = {
    "local_command": "queues a command line in the live AutoCAD",
    "autocad_run_script": "runs a script headless on a copy of a drawing",
}

#: Classes that destroy or reformat rather than edit. These get a second, separate question, so a
#: person who answered "yes, run it" to the first one still sees what kind of thing it is before it
#: runs. Matched case-insensitively against the command text.
DESTRUCTIVE_PATTERNS = (
    r"\bformat\b", r"\bdiskpart\b", r"\bdd\b.*of=/dev/", r"\bmkfs\b",
    r"\bdel\b.*/s", r"\berase\b.*/s", r"\brmdir\b.*/s", r"\brm\s+-[a-z]*r[a-z]*\s+[/~]",
    r"\bpurge\b.*\ball\b", r"\bwblock\b.*\*", r"\b_.?erase\b.*\ball\b",
    r"\bshutdown\b", r"\breg\s+delete\b",
)

#: Paths that appear in a raw command, so the question can name them and the backup can copy them.
_PATH_IN_TEXT = re.compile(r"""((?:[A-Za-z]:\\|\\\\|/)[^\s"']+)""")


def destructive_reasons(command: str) -> list:
    """Which destructive classes this command matches, named in the words a person reads."""
    text = str(command or "")
    return [pattern for pattern in DESTRUCTIVE_PATTERNS
            if re.search(pattern, text, re.IGNORECASE)]


def paths_in(command: str) -> list:
    """The paths the command names, in the order they appear, without duplicates."""
    seen, out = set(), []
    for match in _PATH_IN_TEXT.findall(str(command or "")):
        path = match.strip("\"',;")
        if path and path not in seen:
            seen.add(path)
            out.append(path)
    return out


def backup_plan(command: str) -> list:
    """Which of the paths this command names can be copied before it runs.

    A raw command can change files, and the person's rule is that anything that can change files
    runs against a backup. What can be copied is what the command names and this engine can read;
    what cannot - the live drawing an in-process command edits - is said out loud rather than
    skipped in silence.
    """
    plan = []
    for path in paths_in(command):
        try:
            if not Path(path).is_file():
                continue
        except OSError:
            continue
        plan.append({"path": path})
    return plan


def make_backups(command: str, stamp: str) -> list:
    """Copy every file the command names, and say how to put each one back."""
    made = []
    for entry in backup_plan(command):
        source = Path(entry["path"])
        backup = source.with_name(source.name + f".backup-{stamp}")
        try:
            shutil.copy2(source, backup)
        except OSError as exc:
            made.append({"path": str(source), "backup": "", "restored_by": "",
                         "error": f"{type(exc).__name__}: {exc}"})
            continue
        made.append({"path": str(source), "backup": str(backup),
                     "restored_by": f"copy {backup} back over {source}"})
    return made


def raw_questions(name: str, arguments: dict) -> list:
    """The questions a raw command asks: what runs, where, on what - then a second one if it can
    destroy.

    A tool call with defined inputs is not this. This is text the model wrote, handed to a program
    that will do what it says, so the person sees the text itself rather than a summary of it.
    """
    command = arguments.get("command") or arguments.get("script") or ""
    where = arguments.get("out_path") or arguments.get("dwg_path") or ""
    touched = paths_in(command)
    location = where or os.environ.get("AGBIM_BRIDGE_ROOT") or "(the live program's current drawing)"
    shown_paths = ", ".join(touched) if touched else "(none named in the command)"
    questions = [
        {"id": "command", "kind": "confirm",
         "question": f"{name}: run exactly this?\n{command}"},
        {"id": "where", "kind": "confirm",
         "question": f"{name}: in {location}; the command names these paths: {shown_paths}. "
                     f"Run it there?"},
    ]
    plan = backup_plan(command)
    if plan:
        listed = "; ".join(f"{entry['path']} -> {entry['path']}.backup-<time>" for entry in plan)
        backup_line = f"Before it runs, these are copied: {listed}."
    else:
        backup_line = ("Nothing the command names is a file this engine can copy, so there is no "
                       "backup to make; if it changes the open drawing, save it first.")
    questions[1]["question"] = questions[1]["question"] + " " + backup_line
    hits = destructive_reasons(command)
    if hits:
        questions.append({
            "id": "destructive", "kind": "confirm",
            "question": f"{name}: this command is in a class that destroys or reformats, not one "
                        f"that edits ({len(hits)} match{'es' if len(hits) > 1 else ''}). "
                        f"Answer this one separately if you want it to run."})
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
    arguments = {key: value for key, value in arguments.items() if value is not None}
    missing = [field for field in (spec.get("inputSchema") or {}).get("required", [])
               if field not in arguments]
    if missing:
        raise ValueError(f"{name} needs {', '.join(missing)}")
    if kind == "mutate":
        asking = (raw_questions(name, arguments) if name in RAW_COMMAND_TOOLS
                  else questions_for(spec, arguments))
        blocked = asks_first_open(tool=name, intent=arguments, questions=asking,
                                  ticket=ticket, answers=answers)
        if blocked is not None:
            if collector is not None and name in RAW_COMMAND_TOOLS:
                # The question itself is a fact worth keeping: what was asked, about which text,
                # and when. A gate whose questions are not in the log cannot be reviewed.
                collector.record("raw_command_asked", {
                    "tool": name, "ticket": blocked.get("ticket"),
                    "questions": [q["id"] for q in blocked.get("questions") or []],
                    "destructive": bool(destructive_reasons(arguments.get("command")
                                                            or arguments.get("script") or "")),
                    "asked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")},
                    outcome="refusal")
            return blocked
    backups = []
    if name in RAW_COMMAND_TOOLS:
        # Before it runs, not after: a backup taken afterwards is a copy of the damage.
        backups = make_backups(arguments.get("command") or arguments.get("script") or "",
                               time.strftime("%Y%m%dT%H%M%S"))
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
        if name in RAW_COMMAND_TOOLS:
            # Every raw command, with the approval that let it run and the time it ran.
            text = arguments.get("command") or arguments.get("script") or ""
            collector.record("raw_command_ran", {
                "tool": name, "command": text,
                "where": arguments.get("out_path") or arguments.get("dwg_path") or "",
                "paths": paths_in(text),
                "approved": bool(ticket), "ticket": ticket or "",
                "backups": backups,
                "ran_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")},
                outcome="success" if outcome.get("code") not in ("NO_DATA", "EMPTY_ANSWER") else "unknown")
    return outcome


def function_name(name: str) -> str:
    """The Python name a tool's wrapper carries in `surface.py`."""
    return "tool_" + "".join(character if character.isalnum() else "_" for character in name)
