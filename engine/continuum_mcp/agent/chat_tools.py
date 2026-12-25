"""The program's own tools, offered to whatever model answers a chat request.

The chat surface used to be a plain completion: a model, a list of messages, no tools. The
tool stack was real - the registry, the policy engine, the argument validation, the drawing
bridge - but nothing on the chat path could reach it, so every model, large or small, answered
from memory and a small one answered "I cannot see anything" because it genuinely could not.

This module is the wiring. One registry, one executor, one loop, used by both surfaces: the
local Ollama agent calls `execute_call` for each tool call it emits, and the chat route calls
`run_with_tools`, which offers the same specs to a provider and feeds each result back.

Nothing here decides which tools exist. That is the caller's registry.
"""
from __future__ import annotations

import logging

import asyncio
import json

from .policy import PolicyEngine
from .registry import ToolRegistry, ToolSpec
from .validation import validate_arguments

# The refusals a person is most likely to meet, in words they can act on. The drawing tools
# need a live run, and "NO_RUN: no run to read elements from" is not something anyone should
# have to translate while looking at a chat window.
PLAIN_REFUSALS = {
    "NO_RUN": "no drawing is open yet, so there is nothing to read - open or start one, then ask again",
    "NO_MANIFEST": "that drawing run has no manifest to read, so its result cannot be shown",
    "DWG_NOT_FOUND": "there is no drawing at that path",
    "RUN_FAILED": "the drawing run failed before it produced a result",
    "RUN_TIMEOUT": "the drawing run took longer than its time limit and was stopped",
    "LAUNCH_FAILED": "the drawing program could not be started",
    "HOST_EXIT": "the drawing program exited before it finished",
}

# How many tool rounds one chat turn may take. Six is enough for "look, then draw, then read
# the result back" and short enough that a looping model cannot run up a bill unnoticed.
MAX_STEPS = 6


def said_of(content) -> str:
    """The person-facing sentence inside a tool result, or "".

    A tool answers with JSON, and the one field a person should read is `said`: it is written in
    their language, in their words, and every tool on the application's own surface sets it. The
    route uses it when a model calls a tool and then answers with nothing - a tool turn is then
    never an empty bubble and never a wall of JSON.
    """
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except ValueError:
            return ""
    if isinstance(content, dict):
        said = content.get("said")
        return str(said) if said else ""
    return ""


def tool_specs(registry: ToolRegistry) -> list[dict]:
    """The registry as the OpenAI tools array, which every provider here speaks."""
    out = []
    for name in registry.names():
        spec = registry.get(name)
        out.append({"type": "function",
                    "function": {"name": name,
                                 "description": spec.description or name,
                                 "parameters": spec.input_schema
                                 or {"type": "object", "properties": {},
                                     "additionalProperties": False}}})
    return out


def execute_call(registry: ToolRegistry, call: dict, seen: set | None = None, *,
                 allow_writes: bool = False, ticket: str = "",
                 chat_id: str = "") -> dict:
    """Run one tool call and return what the model should be told.

    Never raises for a tool's own failure: a model that is told "the tool failed and here is
    why" can recover, and one whose tool call kills the turn cannot. Policy refusals are
    returned the same way, in words, so the model can tell the person a tool exists but was
    not allowed rather than inventing that it worked.

    `allow_writes` is the owner's current instruction, read by the caller: a tool that changes
    something may run, and a tool that destroys something or spends money still may not. The
    default is the older, stricter reading, so a caller that has not thought about this keeps
    the behaviour it had.
    """
    fn = call.get("function") or {}
    # Two shapes arrive in practice: the OpenAI one, {"function": {"name", "arguments"}},
    # and the short one, {"name", "arguments"}. Reading only the first turned a model's
    # honest tool call into an empty name and an "unknown_tool" answer, which reads as a
    # model that cannot pick a tool. Normalised here, before anything looks at it.
    if not fn.get("name") and call.get("name"):
        fn = {"name": call.get("name"), "arguments": call.get("arguments")}
    name = str(fn.get("name") or "")
    args = fn.get("arguments")
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except ValueError:
            return {"tool": name, "ok": False,
                    "content": json.dumps({"error": "malformed_arguments",
                                           "message": "the tool arguments were not valid JSON"},
                                          ensure_ascii=False)}
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return {"tool": name, "ok": False,
                "content": json.dumps({"error": "malformed_arguments",
                                       "message": "tool arguments must be a JSON object"},
                                      ensure_ascii=False)}
    try:
        spec = registry.get(name)
    except Exception:
        return {"tool": name, "ok": False,
                "content": json.dumps({"error": "unknown_tool",
                                       "message": f"there is no tool called {name!r}",
                                       "available": registry.names()}, ensure_ascii=False)}
    fingerprint = (name, json.dumps(args, sort_keys=True, default=str))
    if seen is not None:
        if fingerprint in seen:
            return {"tool": name, "ok": False,
                    "content": json.dumps({"error": "repeated_call",
                                           "message": "the same call was already made this turn"},
                                          ensure_ascii=False)}
        seen.add(fingerprint)
    try:
        # Approval first, then the arguments, then the handler. The other order told a person
        # "Missing required argument: template" when the true answer was "this needs your
        # approval", and it described the tool's argument shape to whoever asked before anyone
        # had agreed the call should run.
        # A ticket is the person's approval for this one call. It is checked before the class
        # gate and it is the only thing that can carry a write through on a path where writes
        # are otherwise refused: it names the tool, the exact arguments and the chat, and it
        # is spent once.
        from . import tickets
        from .write_gate import classify, refusal, sentence_ar
        # The ticket is bound to the call's name and arguments, so it is handed the normalised
        # call and not the raw one. `fingerprint` reads call["name"] and call["arguments"], and a
        # model's call arrives as {"function": {"name", "arguments"}} - so passing the raw call
        # gave every such call the same fingerprint, and one ticket would have approved any tool
        # on that chat with any arguments. The ticket gate proved it: model.build and
        # drawing.export, called with no arguments, were handed the same ticket number.
        bound = {"name": name, "arguments": args}
        # app.command is one tool onto seventy-five rows, and a row that writes is a write. It
        # goes through this same gate - bound under its own name, with its own arguments, and
        # refused with a ticket - or it would be the one door a model could write through with
        # nothing but a sentence. On 20 December it answered "needs_approval" and named no
        # ticket, which is a write that can never be approved: worse than a refusal.
        row_write = False
        if name == "app.command":
            from .actions import get as _row
            _row_spec = _row(str(args.get("action") or ""))
            if _row_spec is not None and _row_spec[2]:
                bound = {"name": f"app.command:{_row_spec[0]}",
                         "arguments": dict(args.get("args") or {})}
                spec = ToolSpec(name=bound["name"], handler=spec.handler,
                                permission="write", description=spec.description,
                                input_schema=spec.input_schema)
                row_write = True
        allowed = False
        # The runner is a pass-through: the person's ticket is for the call the program makes,
        # not for the runner that makes it, and spending it here would bind the approval to the
        # wrong call - the runner's own name and arguments.
        if ticket and name != "tools.run":
            why = tickets.spend(ticket, bound, chat_id, kind=classify(spec))
            if why is not None:
                return {"tool": name, "ok": False,
                        "content": json.dumps({"error": "needs_approval", "message": why,
                                               "ticket": ticket}, ensure_ascii=False)}
            allowed = True
        if row_write and not allowed:
            # A row that writes asks for the ticket on every path, the way ALWAYS_TICKET does:
            # the automation grant covers a tool, not one of seventy-five rows inside it, and a
            # row the person never saw cannot ride on it.
            tid = tickets.request(bound, chat_id, bound["name"], "write")
            words = sentence_ar(spec, tid)
            return {"tool": name, "ok": False,
                    "content": json.dumps({"error": "needs_approval", "message": words,
                                           "ticket": tid, "said": words},
                                          ensure_ascii=False)}
        if not allowed:
            said = None
            if allow_writes:
                said = refusal(spec)
            else:
                try:
                    PolicyEngine().authorize(spec, approved=False)
                except Exception as exc:
                    if classify(spec) not in ("write", "destructive", "spend"):
                        raise
                    said = str(exc)
            if said:
                tid = tickets.request(bound, chat_id, name, classify(spec))
                return {"tool": name, "ok": False,
                        "content": json.dumps({"error": "needs_approval",
                                               "message": sentence_ar(spec, tid),
                                               "ticket": tid, "said": said},
                                              ensure_ascii=False)}
        validate_arguments(spec.input_schema, args)
    except Exception as exc:
        # The class name is the useful part and the message is written for a person, so both
        # go back; nothing from the environment is included.
        return {"tool": name, "ok": False,
                "content": json.dumps({"error": type(exc).__name__,
                                       "message": str(exc)[:400]}, ensure_ascii=False)}
    try:
        if asyncio.iscoroutinefunction(spec.handler):
            result = asyncio.run(asyncio.wait_for(spec.handler(**args), timeout=spec.timeout_seconds))
        else:
            result = spec.handler(**args)
    except Exception as exc:
        # The message goes through, truncated: these are the program's own person-facing
        # sentences - "Set APS_ACCESS_TOKEN or APS_CLIENT_ID/APS_CLIENT_SECRET" - and hiding
        # them behind "details are in the engine log" leaves a person with nothing to do and a
        # model with nothing to say. A failure that says nothing is the defect this file is
        # trying not to repeat.
        said = str(exc).strip().replace("\n", " ")[:300]
        return {"tool": name, "ok": False,
                "content": json.dumps({"error": type(exc).__name__, "message": said},
                                      ensure_ascii=False)}
    try:
        serialized = json.dumps(result, ensure_ascii=False, default=str)
    except Exception:
        serialized = json.dumps({"result": str(result)[:4000]})
    # A tool that answers with its own failure has not succeeded, and the log must not say it
    # did. The drawing bridge, for one, answers {"status": "failed", "code": "NO_RUN"} rather
    # than raising, and a run log that called that ok would hide a real refusal.
    ok = True
    if isinstance(result, dict):
        status = str(result.get("status") or "").lower()
        if status in ("failed", "error", "refused", "denied") or result.get("error"):
            ok = False
            # The drawing bridge answers with a code and a machine sentence - NO_RUN, "no run
            # to read elements from". A person reading the chat should not get a code, so the
            # result handed to the model carries the plain sentence too, and the model has
            # something a human can act on.
            said = PLAIN_REFUSALS.get(str(result.get("code") or ""))
            if said and isinstance(result, dict):
                result = dict(result)
                result["said"] = said
                serialized = json.dumps(result, ensure_ascii=False, default=str)
    return {"tool": name, "ok": ok, "content": serialized[:8000]}


def run_with_tools(call_model, registry: ToolRegistry, messages: list[dict], *,
                   max_steps: int = MAX_STEPS, specs: list | None = None) -> dict:
    """Offer the tools, run what the model calls, and let it answer from the results.

    `call_model(messages, tools)` must return {"text", "tool_calls", "status"} where
    tool_calls is the provider's own OpenAI-shaped list. The loop ends when the model answers
    without a tool call, or when it reaches the step limit - and a step limit is reported as
    one, never as a finished answer.

    `specs` is what the model is offered, when the caller has already decided that (code mode
    offers two tools, not the registry's five). The registry is still what the calls run
    against, so the two can differ without the loop knowing.
    """
    specs = list(specs) if specs is not None else tool_specs(registry)
    convo = [dict(m) for m in messages]
    audit: list[dict] = []
    seen: set = set()
    for _ in range(max(1, max_steps)):
        reply = call_model(convo, specs)
        calls = reply.get("tool_calls") or []
        text = reply.get("text") or ""
        if not calls:
            return {"text": text, "tool_calls": audit, "status": "completed"}
        # The assistant's own tool-call turn goes back verbatim: a provider needs to see the
        # call it made to match the result to it.
        convo.append({"role": "assistant", "content": text or None, "tool_calls": calls})
        for call in calls:
            out = execute_call(registry, call, seen)
            # `said` is kept whole beside the truncated result: the sentence is the part a person
            # reads, and it is often at the end of the JSON, where 300 characters would cut it.
            audit.append({"tool": out["tool"], "ok": out["ok"], "result": out["content"][:300],
                          "said": said_of(out["content"])})
            convo.append({"role": "tool", "tool_call_id": call.get("id") or "",
                          "name": out["tool"], "content": out["content"]})
    return {"text": "", "tool_calls": audit, "status": "step_limit_reached"}

# Which tools go on a chat request. This is a decision, in one place, and it is deliberately
# not "the registry".
#
# Sending the whole registry cost 12,403 characters - about 3,100 tokens - on every message,
# to describe twenty tools a small local model cannot act on. The target shape is code mode:
# two tools, one to search the catalogue and one to execute code against it in a sandbox. That
# is next. Until it exists, this list is the smallest set that lets a model look at what is
# open, do one real operation, and produce something a person can see, and it is a named list
# rather than a slice of the registry so the set can shrink to two without touching the loop,
# the executor or the route.
CHAT_TOOL_ALLOW = (
    # draw.rectangle is deliberately NOT here. It is 1,134 characters - a fifth of the surface
    # for one verb - and a small model does not need it in every message to draw a rectangle:
    # a sentence that states a size reaches it by name through the catalogue, and code mode
    # finds it with tools.search. Taking it off the surface is not taking it away.
    "dwg.inspect",      # what is open: layers and curve counts, read through the drawing server
    # model.build IS on the surface, and it is a write behind the approval gate. It was taken off
    # once, because on a machine without Revit it refuses itself and a build needs a plan. Amr's
    # own request is that the models draw from inside the application with Core's tools, and a
    # surface that answers "which drawing?" for a tool it does not offer asks a question with
    # nothing behind it. So the verb and the tool are both here, and the gate is what a build
    # passes through - the same gate app.command's writing rows pass through.
    "model.build",
    # drawing.export is not on the surface any more: on a machine without AutoCAD it refuses
    # itself with EXPORT_NEEDS_AUTOCAD, so it was the largest spec for the least use. It stays
    # in the catalogue and comes back to this list when AutoCAD is there. model_to_dxf is the
    # one that writes a drawing without it.
    "run.status",       # whether the operation worked, in the run's own words
    # workspace_write was here so the approval path had something to refuse. It is not needed
    # for that any more: app.command's write actions go through the same gate, and they are the
    # writes a person actually asks for. It stays in the catalogue.
    # One Autodesk read tool, and the reason is a five-day-old gate: until one of the program's
    # forty is reachable from a chat request, "the app can call Autodesk" is a claim nobody has
    # tested. products is 234 characters and answers what the program can talk to, with no
    # credentials needed - aps_status asks Autodesk who you are, so on a machine with no APS
    # token it raises rather than answering, which is a fine thing for a person to see and a bad
    # thing to be the only Autodesk tool a model is offered.
    "products",
    # The three that make "draw into Core" possible without a CAD application: a drawing becomes
    # a model, the model is checked, the model is written back out as a DXF the page opens.
    # Without these the chat could inspect, export and refuse - which is exactly what he was
    # told it could do when he asked it to draw.
    "geometry_to_model",
    "model_to_dxf",
    "model_verify",
    # One tool for the window's own commands, so a model that wants to move the person to the
    # Core page does not need a tool of its own for every screen. It is registered from the
    # table rather than picked out of the catalogue, because the catalogue is the program's
    # tools and this one is the application's own commands.
    "app.command",
    # The application's own diagnosis, and the one the measurement above was made for: a small
    # model asked "why is nothing happening" has an answer on its surface instead of a guess.
    "diag.selfcheck",
)


def chat_catalogue(base: ToolRegistry | None = None) -> ToolRegistry:
    """Every tool a chat turn may reach: the drawing server's twenty, the program's forty, and
    the platform's own thirty-one.

    This is the registry code mode searches and dispatches into, and the one the fixed
    allow-list is selected from. It is built once per process and shared, so the two surfaces
    cannot drift apart.

    Nothing here is a written list. The drawing tools come from the drawing server's table, the
    Autodesk tools from the program's, and the platform tools from what `create_mcp_server()`
    actually registers - so a tool that registers itself is in the catalogue on the next start
    with no build step and nobody editing a table. `tests/test_code_mode.py` fails when those
    three sources and the catalogue disagree, which is the part that makes "complete" a fact
    rather than a claim.
    """
    return registry_with_platform(registry_with_autodesk(registry_with_drawing(base)))


def chat_registry(base: ToolRegistry | None = None, *,
                  full: ToolRegistry | None = None) -> ToolRegistry:
    """The registry a chat request actually gets: the allow-list, and nothing else.

    The full registry it selects from is the drawing server's twenty plus the Autodesk
    program's forty; the allow-list decides what a model is told about.
    """
    full = full if full is not None else chat_catalogue(base)
    picked = ToolRegistry()
    for name in CHAT_TOOL_ALLOW:
        if name == "app.command":
            # Not in the catalogue: the table is the application's, and it is registered here.
            from .actions import handle as _app_handle, spec as _app_spec
            _s = _app_spec()
            picked.register(ToolSpec(name=_s["name"], handler=_app_handle, permission="read",
                                     description=_s["description"],
                                     input_schema=_s["parameters"]))
            continue
        try:
            spec = full.get(name)
            if spec.permission != "read":
                # A mutating tool may ask before it writes, and asking is two arguments: the
                # ticket it handed out and the answers to it. They were missing from every
                # drawing tool's schema, so the second call was refused with
                # "Unknown tool argument: answers" - a question the person had already answered
                # could never be answered at all.
                schema = json.loads(json.dumps(spec.input_schema or {"type": "object"}))
                props = schema.setdefault("properties", {})
                props.setdefault("ticket", {"type": "string",
                                            "description": "the ticket a needs_answers reply gave"})
                props.setdefault("answers", {"type": "object",
                                             "description": "answers to that ticket's questions, by id"})
                spec = ToolSpec(name=spec.name, handler=spec.handler, permission=spec.permission,
                                requires_approval=spec.requires_approval,
                                description=spec.description, input_schema=schema)
            picked.register(spec)
        except Exception:
            # A tool the drawing server did not offer this build is left out rather than
            # failing the request; chat_tool_names() reports what was actually offered.
            continue
    return picked


class _StandInContext:
    """The little of an MCP request context a tool touches, for a call that has no request.

    Four platform tools take a `ctx` and use it for progress reporting only. A chat request has
    no MCP session, so the report goes nowhere - but the tool itself still runs, and a tool that
    is left out of the catalogue because of its signature is a capability the model cannot see.
    """

    request_context = None
    session = None
    request = None

    async def report_progress(self, *args, **kwargs):
        return None

    async def info(self, *args, **kwargs):
        return None

    async def debug(self, *args, **kwargs):
        return None

    async def warning(self, *args, **kwargs):
        return None

    async def error(self, *args, **kwargs):
        return None

    async def log(self, *args, **kwargs):
        return None


def _platform_handler(tool):
    """A registered MCP tool, as a handler this registry can call."""
    import inspect

    fn = getattr(tool, "fn", None)
    if fn is None:
        return None
    try:
        wants_ctx = "ctx" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        wants_ctx = False
    if inspect.iscoroutinefunction(fn):
        async def handler(**kwargs):
            if wants_ctx:
                kwargs["ctx"] = _StandInContext()
            return await fn(**kwargs)
        return handler

    def handler(**kwargs):
        if wants_ctx:
            kwargs["ctx"] = _StandInContext()
        return fn(**kwargs)
    return handler


def registry_with_platform(base: ToolRegistry | None = None) -> ToolRegistry:
    """The platform's own tools, read from the registration rather than from a list.

    `create_mcp_server()` is the one place that says what this program offers a client, and it
    is where the drawing and Autodesk tools are added too. Reading it here means the catalogue
    cannot be a stale copy of it. The two tools the program itself refuses to offer any client
    are left out for the reason recorded there: a client that can write the approval record, or
    plant a key, has the key and every gate below it.
    """
    from .. import server as server_module
    from .mutations import MUTATING_TOOLS, NOT_OFFERED_TO_CLIENTS

    registry = base or ToolRegistry()
    have = set(registry.names())
    # The list, not a server: `offered_tools()` reads the registry that is built once
    # (`server.tool_registry()`). Calling `create_mcp_server()` here built a second full FastMCP -
    # a second runtime dict, a second registration of the drawing, Autodesk and Unified tools -
    # to answer a question that only needed the names.
    tools = server_module.offered_tools()
    for tool in tools:
        name = str(getattr(tool, "name", "") or "")
        if not name or name in have or name in NOT_OFFERED_TO_CLIENTS:
            continue
        handler = _platform_handler(tool)
        if handler is None:
            continue
        from .tool_classes import declared
        permission, where = declared(name)
        if where == "undeclared":
            # Said out loud, in the log and in the run's own record, rather than assumed read: a
            # tool nobody has classed is the shape of the bug that let model.build run without
            # approval. The safe default is still the default - it just stops being silent.
            logging.getLogger("continuum.tools").warning(
                "undeclared tool class: %s - classed %s, which asks for approval", name, permission)
            try:
                runlog = getattr(server_module, "app_run_log", None)
                if runlog is not None:
                    runlog.append({"event": "unclassified_tool_treated_as_write", "tool": name,
                                   "class": permission})
            except Exception:  # noqa: BLE001 - a log that cannot be reached changes nothing
                pass
        registry.register(ToolSpec(
            name=name, handler=handler, permission=permission,
            requires_approval=permission not in ("read", "session"),
            description=str(getattr(tool, "description", "") or name)[:400],
            input_schema=getattr(tool, "parameters", None)
            or {"type": "object", "properties": {}}))
    return registry


def chat_surface(fixed_registry: ToolRegistry, full_registry: ToolRegistry, model_id: str,
                 *, ticket: str = "", chat_id: str = ""):
    """The tools one model is offered, and the sentence saying why - see code_mode.py.

    `ticket` and `chat_id` are passed through for code mode: the person's approval travels with
    the request, and the call the program makes is the one that spends it.
    """
    from .code_mode import chat_surface as _surface
    return _surface(fixed_registry, full_registry, model_id, ticket=ticket, chat_id=chat_id)


def chat_tool_names(base: ToolRegistry | None = None) -> list[str]:
    return chat_registry(base).names()


def describe_tools(registry: ToolRegistry) -> str:
    """One line for the transcript: which tools the model had to work with."""
    names = registry.names()
    if not names:
        return "no tools were offered"
    return f"{len(names)} tools: " + ", ".join(names)


def registry_with_drawing(base: ToolRegistry | None = None) -> ToolRegistry:
    """The registry a chat request uses: the caller's own tools plus the drawing bridge.

    The drawing tools are the reason the chat needed tools at all - a person asks for
    something drawn and the answer is a model saying it cannot draw. They come from the
    drawing server's own table and dispatch through its own handler, so the chat path runs
    exactly the code the MCP surface runs rather than a copy of it.

    A drawing tool that changes a document stays approval-gated: the chat surface has no
    approval step yet, so such a tool refuses in words and the model can say why. Read-only
    ones run.
    """
    from ..drawing import call_drawing_tool, drawing_tool_table

    registry = base or ToolRegistry()
    have = set(registry.names())
    for spec in drawing_tool_table():
        name = str(spec.get("name") or "")
        if not name or name in have:
            continue
        schema = spec.get("inputSchema") or {"type": "object", "properties": {}}
        # A tool whose name says it writes, deletes, saves or creates changes the document;
        # everything else reads it. This is a naming rule on the drawing server's own verbs,
        # and a tool it adds later is gated until it is looked at rather than the reverse.
        from .tool_classes import declared
        kind, where = declared(name)
        if where in ("undeclared", "name-rule"):
            logging.getLogger("continuum.tools").warning(
                "drawing tool %s has no declared class (fell back to %s)", name, where)
        writes = kind != "read"
        if writes:
            # A mutating tool may ask before it writes, and the question protocol is two
            # arguments: the ticket it handed out and the answers to it. They were missing from
            # every drawing tool's schema, so the second call was refused with
            # "Unknown tool argument: answers" and a question the person had already answered
            # could never be answered at all.
            schema = json.loads(json.dumps(schema))
            props = schema.setdefault("properties", {})
            props.setdefault("ticket", {"type": "string",
                                        "description": "the ticket a needs_answers reply gave"})
            props.setdefault("answers", {"type": "object",
                                         "description": "answers to that ticket's questions, by id"})
        registry.register(ToolSpec(name=name,
                                   handler=(lambda n: lambda **kw: call_drawing_tool(n, kw))(name),
                                   permission="write" if writes else "read",
                                   requires_approval=writes,
                                   description=str(spec.get("description") or name)[:400],
                                   input_schema=schema))
    return registry

def registry_with_autodesk(base: ToolRegistry | None = None) -> ToolRegistry:
    """The Autodesk program's forty tools, on the same registry the chat already uses.

    Until this existed, nothing in the application could call the Autodesk program: the module
    carried a typed surface of forty functions, a dispatch and a confirmation gate, and no
    registry anywhere contained one of them. The only consumer was the Core page, which imports
    two of the program's modules directly.

    The classification is the program's own, not a guess from the tool's name: gate.AUTODESK_TOOLS
    maps every tool to "mutate" or "read", built from the program's own audit table, and a test
    there fails if a tool is added without it. A mutating tool is approval-gated here, which
    means it refuses in words on the chat surface until the chat has a way to answer a question -
    the same behaviour the drawing write tools already have.
    """
    from ..programs.autodesk import gate

    registry = base or ToolRegistry()
    have = set(registry.names())
    kinds = gate.AUTODESK_TOOLS
    for spec in gate.tool_table():
        name = str(spec.get("name") or "")
        if not name or name in have:
            continue
        mutates = kinds.get(name, "mutate") == "mutate"
        registry.register(ToolSpec(
            name=name,
            handler=(lambda n: lambda **kw: gate.dispatch(n, kw))(name),
            permission="write" if mutates else "read",
            requires_approval=mutates,
            description=str(spec.get("description") or name)[:400],
            input_schema=spec.get("inputSchema") or {"type": "object", "properties": {}},
        ))
    return registry
