"""Code mode: two tools instead of a menu of sixty.

The chat used to send every tool's schema with every message. The registry is twenty drawing
tools and forty Autodesk tools, about 3,100 tokens of description before the person's question
and before the model's answer - most of a small local model's window, spent on a menu. The shape
that replaces it is the one Amr sent on 15 December (Cloudflare's Code Mode): the model is given
two tools, one to ask what can be done and one to run a short program that does it. Loops,
filtering and fan-out happen in the program, so their intermediate results never enter the
model's context at all.

What this module holds:

- `ToolCatalogue` - search over the registry that already exists. It is a view of the registry,
  not a second table: every tool it can find is a tool `execute_call` can run.
- the two tool specs, in the same OpenAI shape every provider here speaks;
- `code_registry`, the registry the chat loop dispatches into when code mode is on, so
  `execute_call` needs no knowledge of any of this;
- `choose_mode`, the one place that decides which of the two shapes a given model gets, and says
  why in a sentence a person can read in the transcript.

The sandbox itself is `sandbox.py`. Nothing here weakens it: the program's only route out is
`execute_call` against the registry it was given, with the same validation and the same policy
as a direct tool call.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field

from . import sandbox
# The module, not the names: a suite that patches `chat_tools.execute_call` has to reach the
# call this file makes. Binding the function here froze whichever object existed at import time,
# and because this module is imported lazily the first time a program runs, a test that patched
# the name before that import left its stub behind for every test after it.
from . import chat_tools
from .chat_tools import tool_specs
from .registry import ToolRegistry, ToolSpec

SEARCH_TOOL = "tools.search"
RUN_TOOL = "tools.run"

# Below this many parameters a model writes code that does not run. The local 0.6B is the case
# this number exists for: two tools it cannot use are worse than five it can.
SMALL_MODEL_B = 3.0

_SIZE = re.compile(r"(?<![0-9.])(\d+(?:\.\d+)?)\s*[bB](?![a-zA-Z0-9])")
_WORD = re.compile(r"[a-z0-9]+")
# Words that say nothing about which tool is wanted. Without them "what can you do" ranks a
# download tool first because it happens to contain "can" in its description.
_STOP = frozenset("what can you do the a an i to of for is it me how which with in on and or "
                  "please help want need make give show tell that this there are be by from as "
                  "at my we our".split())

SEARCH_SPEC = {
    "type": "function",
    "function": {
        "name": SEARCH_TOOL,
        "description": ("Search what this program can do. Returns matching tools with the name, "
                        "one line on what it does, the arguments it takes, and whether it needs "
                        "approval. Search first, then run one program that calls what you found."),
        "parameters": {"type": "object",
                       "properties": {"query": {"type": "string",
                                                "description": "what you want to do, in words"},
                                      "limit": {"type": "integer", "minimum": 1, "maximum": 20}},
                       "required": ["query"], "additionalProperties": False},
    },
}

RUN_SPEC = {
    "type": "function",
    "function": {
        "name": RUN_TOOL,
        "description": ("Run a short Python program that calls the program's tools. In the "
                        "program call a tool with call(name, **arguments), look names up with "
                        "search(query), loop and filter in Python, and set result to what you "
                        "want returned; print() is kept as output. Only the tools are reachable: no network, no files outside a "
                        "scratch directory, no other processes. A tool that refuses raises "
                        "ToolError with its reason."),
        "parameters": {"type": "object",
                       "properties": {"code": {"type": "string",
                                               "description": "the Python program to run"}},
                       "required": ["code"], "additionalProperties": False},
    },
}


def _one_line(text: str, limit: int = 150) -> str:
    said = " ".join(str(text or "").split())
    return said[:limit]


def _tokens(text: str) -> list:
    return [word for word in _WORD.findall(str(text or "").lower()) if word not in _STOP]


@dataclass
class ToolCatalogue:
    """The registry, as something a model can ask questions about."""

    registry: ToolRegistry
    entries: list = field(default_factory=list)

    def __post_init__(self):
        if not self.entries:
            self.entries = [self._entry(name) for name in self.registry.names()]

    def _entry(self, name: str) -> dict:
        spec = self.registry.get(name)
        schema = spec.input_schema or {}
        properties = schema.get("properties") or {}
        return {"name": name,
                "does": _one_line(spec.description or name),
                "args": list(properties.keys())[:12],
                "required": list(schema.get("required") or []),
                "needs_approval": bool(spec.requires_approval)
                or spec.permission in ("write", "destructive", "spend")}

    def __len__(self) -> int:
        return len(self.entries)

    def search(self, query: str, limit: int = 8) -> dict:
        """Rank by how much of the question a tool's name and description actually contain.

        Deliberately simple and explainable: a name hit is worth more than a description hit,
        because "export" in the name means export while "export" in a sentence may be a mention.
        """
        words = _tokens(query)
        limit = max(1, min(20, int(limit or 8)))
        if not words:
            return {"query": query, "matched": 0, "total": len(self.entries),
                    "tools": self.entries[:limit], "note": "no query, so the first tools by name"}
        scored = []
        phrase = " ".join(words)
        for entry in self.entries:
            name_words = set(_tokens(entry["name"].replace(".", " ").replace("_", " ")))
            name_text = entry["name"].lower()
            does_words = set(_tokens(entry["does"]))
            score = 0
            if phrase and phrase in name_text.replace(".", " ").replace("_", " "):
                score += 8
            for word in words:
                if word in name_words:
                    score += 6
                elif word in name_text:
                    score += 3
                if word in does_words:
                    score += 2
                elif word in entry["does"].lower():
                    score += 1
            if score:
                scored.append((score, entry["name"], entry))
        scored.sort(key=lambda row: (-row[0], row[1]))
        picked = [row[2] for row in scored[:limit]]
        out = {"query": query, "matched": len(scored), "total": len(self.entries), "tools": picked}
        if not picked:
            out["tools"] = self.entries[:limit]
            out["note"] = ("nothing matched those words; these are the first tools by name - "
                           "try a word the tool would have in its own name")
        return out


def budgets() -> dict:
    """What the sandbox is allowed to spend, read from settings so it can be raised there.

    A budget in the source is a ceiling; a budget in settings is a budget. These four are the
    ones a person may need to raise, and every message that reports one tripped says which
    setting it was.
    """
    from ..config import settings

    def read(name, default, cast):
        try:
            return cast(getattr(settings, name, default))
        except (TypeError, ValueError):
            return cast(default)

    return {"timeout_s": read("code_mode_timeout_seconds", sandbox.DEFAULT_TIMEOUT_S, float),
            "memory_mb": read("code_mode_memory_mb", sandbox.DEFAULT_MEMORY_MB, int),
            "max_calls": read("code_mode_max_calls", sandbox.DEFAULT_MAX_CALLS, int),
            "max_output": read("code_mode_max_output", sandbox.DEFAULT_MAX_OUTPUT, int)}


def _dispatch(registry: ToolRegistry, *, ticket: str = "", chat_id: str = ""):
    """Turn a frame from the sandbox into a tool call, and the answer into what the code gets.

    Writes are allowed here - that is the owner's instruction, and a model that can only read is
    not driving the program. A tool that destroys something or spends money still refuses, in a
    sentence that names it, and the program sees that as a ToolError it can handle.

    `ticket` is the person's approval for one call, and it is handed down rather than kept at the
    top: on this path the call the model makes is the runner, and the call that needs approving is
    the one the program makes. A ticket bound to the runner would approve the wrong call.
    """

    def dispatch(name: str, args: dict):
        out = chat_tools.execute_call(registry, {"function": {"name": name, "arguments": args}},
                                      allow_writes=True, ticket=ticket, chat_id=chat_id)
        content = out.get("content") or ""
        try:
            value = json.loads(content)
        except ValueError:
            value = content
        if out.get("ok"):
            return True, value
        said = ""
        if isinstance(value, dict):
            said = str(value.get("message") or value.get("error") or "")
        else:
            said = str(value)
        return False, said or f"{name} failed"

    return dispatch


def run_code(code: str, registry: ToolRegistry, *, catalogue: "ToolCatalogue | None" = None,
             timeout_s: float | None = None,
             memory_mb: int | None = None, max_calls: int | None = None,
             max_output: int | None = None, ticket: str = "", chat_id: str = "") -> dict:
    """Run one program against the registry and shape the answer for a model to read."""
    budget = budgets()
    find = (lambda query, limit: catalogue.search(query, limit)) if catalogue is not None else None
    outcome = sandbox.run_python(
        code, _dispatch(registry, ticket=ticket, chat_id=chat_id), search=find,
        timeout_s=budget["timeout_s"] if timeout_s is None else timeout_s,
        memory_mb=budget["memory_mb"] if memory_mb is None else memory_mb,
        max_calls=budget["max_calls"] if max_calls is None else max_calls,
        max_output=budget["max_output"] if max_output is None else max_output)
    payload = {"ok": bool(outcome.ok)}
    if outcome.ok:
        payload["result"] = outcome.result
    else:
        payload["error"] = outcome.error or "the program failed"
        if outcome.error_type == "MemoryError":
            # The cap is enforced by the operating system, so the program's own exception is the
            # only trace of it. Say which budget it hit and where the number lives.
            payload["error"] = (f"the program went past the memory budget of "
                                f"{outcome.limits.get('memory_mb')}MB "
                                f"(code_mode_memory_mb in settings; raise it if the job needs "
                                f"more). Nothing else ran.")
        payload["error_type"] = outcome.error_type
        if outcome.line:
            payload["line"] = outcome.line
        if outcome.timed_out:
            payload["timed_out"] = True
    if outcome.stdout:
        payload["stdout"] = outcome.stdout
    payload["calls"] = outcome.calls[:25]
    payload["ms"] = outcome.ms
    return payload


def code_registry(full: ToolRegistry, *, timeout_s: float | None = None,
                  memory_mb: int | None = None,
                  max_calls: int | None = None, ticket: str = "",
                  chat_id: str = "") -> ToolRegistry:
    """The two tools, on a registry of their own so `execute_call` needs no special case.

    `full` is the registry the program dispatches into - the drawing server's tools, the
    Autodesk program's, the core tools. The two tools below are not in it, so a program cannot
    call the runner from inside the runner.
    """
    catalogue = ToolCatalogue(full)
    registry = ToolRegistry()

    def search(query: str, limit: int = 8) -> dict:
        return catalogue.search(query, limit)

    def run(code: str) -> dict:
        return run_code(code, full, catalogue=catalogue, timeout_s=timeout_s,
                        memory_mb=memory_mb, max_calls=max_calls,
                        ticket=ticket, chat_id=chat_id)

    registry.register(ToolSpec(SEARCH_TOOL, search, "read",
                               description=SEARCH_SPEC["function"]["description"],
                               input_schema=SEARCH_SPEC["function"]["parameters"]))
    budget = budgets()
    registry.register(ToolSpec(RUN_TOOL, run, "read",
                               timeout_seconds=(budget["timeout_s"] if timeout_s is None
                                                else timeout_s) + 5,
                               description=RUN_SPEC["function"]["description"],
                               input_schema=RUN_SPEC["function"]["parameters"]))
    return registry


def model_size_b(model_id: str):
    """The parameter count in a model id, or None. `allam-2-7b` is 7, `qwen3:0.6b` is 0.6."""
    found = _SIZE.search(str(model_id or ""))
    if not found:
        return None
    try:
        return float(found.group(1))
    except ValueError:
        return None


def choose_mode(model_id: str, *, sandbox_ready: bool | None = None) -> tuple:
    """Which tool shape this model gets, and the sentence that says why.

    The decision is per model and it is stated, not silent: a chat that says "two tools" for one
    model and "five tools" for another, with the reason, is the only way a person can tell a
    model that cannot write code from a program that cannot run it.
    """
    forced = (os.environ.get("CONTINUUM_TOOL_MODE") or "").strip().lower()
    if forced in ("code", "fixed"):
        return forced, f"forced by CONTINUUM_TOOL_MODE={forced}"
    if sandbox_ready is False:
        return "fixed", "code mode is unavailable: the sandbox could not be started"
    size = model_size_b(model_id)
    if size is not None and size < SMALL_MODEL_B:
        return "fixed", (f"{model_id} is a {size:g}B model, too small to write a program that "
                         f"runs, so it gets the fixed tools instead of two it cannot use")
    if size is None:
        return "code", ("no parameter count in the model id, so it is given code mode: two "
                        "tools that reach every tool in the registry")
    return "code", (f"{model_id} is {size:g}B, large enough to write the program, so it gets two "
                    f"tools instead of a menu")


@dataclass
class ChatSurface:
    """What one chat request offers a model: the specs, the registry behind them, and why."""

    mode: str
    why: str
    registry: ToolRegistry
    specs: list = field(default_factory=list)

    def names(self) -> list:
        return [spec["function"]["name"] for spec in self.specs]

    def said(self) -> str:
        if self.mode == "code":
            return (f"code mode: {len(self.names())} tools, and the model writes a program that "
                    f"can call any tool in the registry. {self.why}")
        return f"{len(self.names())} fixed tools: " + ", ".join(self.names()) + f". {self.why}"


def chat_surface(fixed_registry: ToolRegistry, full_registry: ToolRegistry,
                 model_id: str, *, ticket: str = "", chat_id: str = "") -> ChatSurface:
    """The surface for this model, decided here rather than by the route.

    `ticket` is the person's approval that arrived with this request, and it is handed to the
    registry so the call the program makes can spend it. It is not spent by the runner.
    """
    mode, why = choose_mode(model_id)
    if mode == "code":
        registry = code_registry(full_registry, ticket=ticket, chat_id=chat_id)
        return ChatSurface(mode="code", why=why, registry=registry, specs=tool_specs(registry))
    return ChatSurface(mode="fixed", why=why, registry=fixed_registry,
                       specs=tool_specs(fixed_registry))
