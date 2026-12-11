"""Playground: a conversation where the model may ask to call tools.

The module's whole job here is to turn a model's tool call into a structured
proposal and to refuse, with a reason, anything that does not fit the session's
allowlist.  It never invokes a tool, never runs a command, and has no code path
that could reach a drawing.  The application decides what happens next.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import secrets
from dataclasses import asdict, dataclass, field

from . import _shape
from .errors import ConflictError, ValidationError

_LOG = logging.getLogger("continuum_tokens.playground")

_NAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")


@dataclass(frozen=True)
class ToolSpec:
    """One tool the application is willing to consider for this session."""

    name: str
    description: str = ""
    parameters: dict = field(default_factory=dict)

    def to_openai(self):
        return {"type": "function",
                "function": {"name": self.name,
                             "description": self.description,
                             "parameters": copy.deepcopy(self.parameters)}}


@dataclass(frozen=True)
class Proposal:
    """A tool call the model asked for and the module accepted as well-formed."""

    proposal_id: str
    tool_call_id: str
    name: str
    arguments: dict
    raw_arguments: str


@dataclass(frozen=True)
class Refusal:
    """A tool call the module would not pass up, and why."""

    tool_call_id: str
    name: "str | None"
    code: str
    reason: str


@dataclass(frozen=True)
class TurnResult:
    text: str
    proposals: tuple = ()
    refusals: tuple = ()
    finish_reason: str = ""
    model: str = ""
    usage: dict = field(default_factory=dict)
    turn_index: int = 0


class Playground:
    """One conversation, one model, one explicit tool allowlist."""

    def __init__(self, provider, tools=None, *, model=None, max_turns=50):
        if provider is None or not hasattr(provider, "chat"):
            raise ValidationError("provider must be an OpenAICompatProvider")
        if not isinstance(model, str) or not model.strip():
            raise ValidationError("model must be a non-empty string")
        if not isinstance(max_turns, int) or isinstance(max_turns, bool) or max_turns < 1:
            raise ValidationError("max_turns must be a positive integer")
        self._provider = provider
        self._model = model
        self._max_turns = max_turns
        self._tools = _normalise_tools(tools)
        self._allowed = {spec.name: spec for spec in self._tools}
        self._messages = []
        self._turns = 0
        self._open = {}
        self._answered = set()
        _LOG.debug("playground opened: model=%r allowlist=%d tools",
                   model, len(self._tools))

    # -- public surface ----------------------------------------------------
    def send(self, text):
        """One non-streaming turn. Returns text plus proposals and refusals."""
        self._check_turn(text)
        self._messages.append({"role": "user", "content": text})
        result = self._provider.chat(self._messages, self._model, tools=self._tools_payload())
        self._turns += 1
        proposals, refusals = self._proposals_from(result.tool_calls)
        self._record_assistant(result.text, result.tool_calls)
        return TurnResult(text=result.text,
                          proposals=tuple(proposals),
                          refusals=tuple(refusals),
                          finish_reason=result.finish_reason,
                          model=result.model,
                          usage=dict(result.usage),
                          turn_index=self._turns)

    def send_stream(self, text):
        """One streaming turn. Yields text, proposal, refusal, done or error."""
        self._check_turn(text)
        self._messages.append({"role": "user", "content": text})
        return self._stream()

    def add_tool_result(self, tool_call_id, content):
        """Record a result the *application* produced, so the model can see it."""
        if not isinstance(content, str):
            raise ValidationError("content must be a string")
        if tool_call_id not in self._open:
            raise ValidationError("no proposal with that tool_call_id in this session",
                                  details={"tool_call_id": tool_call_id})
        if tool_call_id in self._answered:
            raise ConflictError("a result was already recorded for that tool call",
                                details={"tool_call_id": tool_call_id})
        self._messages.append({"role": "tool", "tool_call_id": tool_call_id,
                               "content": content})
        self._answered.add(tool_call_id)

    @property
    def history(self):
        return copy.deepcopy(self._messages)

    def reset(self):
        self._messages = []
        self._turns = 0
        self._open = {}
        self._answered = set()

    # -- internals ---------------------------------------------------------
    def _stream(self):
        text_parts = []
        model = self._model
        finish = ""
        usage = {}
        for event in self._provider.chat_stream(self._messages, self._model,
                                                tools=self._tools_payload()):
            kind = event.get("event")
            if kind == "text":
                text_parts.append(event["delta"])
                yield {"event": "text", "delta": event["delta"]}
            elif kind == "usage":
                usage = dict(event.get("usage") or {})
            elif kind == "error":
                yield {"event": "error",
                       "error": event.get("error") or {"code": "provider_error",
                                                       "message": "unknown provider error"}}
                return
            elif kind == "done":
                finish = event.get("finish_reason") or ""
                usage = dict(event.get("usage") or usage)
                model = event.get("model") or model
                calls = [ToolCallShim(item) for item in event.get("tool_calls") or []]
                proposals, refusals = self._proposals_from(calls)
                self._turns += 1
                self._record_assistant(event.get("text") or "".join(text_parts), calls)
                for proposal in proposals:
                    yield {"event": "proposal", "proposal": asdict(proposal)}
                for refusal in refusals:
                    yield {"event": "refusal", "refusal": asdict(refusal)}
                yield {"event": "done",
                       "text": event.get("text") or "".join(text_parts),
                       "proposals": [asdict(p) for p in proposals],
                       "refusals": [asdict(r) for r in refusals],
                       "finish_reason": finish,
                       "model": model,
                       "usage": usage,
                       "turn_index": self._turns}
                return

    def _proposals_from(self, calls):
        proposals = []
        refusals = []
        for call in calls:
            name = call.name
            if not name:
                refusals.append(Refusal(call.id, None, "tool_call_malformed",
                                        "the model returned a tool call with no function name"))
                continue
            if name not in self._allowed:
                refusals.append(Refusal(
                    call.id, name, "tool_not_allowed",
                    "tool %r is not in this session's allowlist (%s)"
                    % (name, ", ".join(sorted(self._allowed)) or "empty")))
                continue
            raw = call.arguments or ""
            try:
                arguments = json.loads(raw) if raw.strip() else {}
            except Exception:
                refusals.append(Refusal(call.id, name, "arguments_not_json",
                                        "the arguments were not valid JSON"))
                continue
            if not isinstance(arguments, dict):
                refusals.append(Refusal(call.id, name, "arguments_not_object",
                                        "the arguments were not a JSON object"))
                continue
            problems = _shape.check(arguments, self._allowed[name].parameters)
            if problems:
                refusals.append(Refusal(call.id, name, "arguments_invalid",
                                        "; ".join(problems)))
                continue
            proposal = Proposal(proposal_id="prop_" + secrets.token_hex(6),
                                tool_call_id=call.id,
                                name=name,
                                arguments=arguments,
                                raw_arguments=raw)
            proposals.append(proposal)
            self._open[call.id] = proposal
            _LOG.debug("proposal accepted: id=%s tool=%r", proposal.proposal_id, name)
        return proposals, refusals

    def _record_assistant(self, text, calls):
        message = {"role": "assistant", "content": text or ""}
        if calls:
            message["tool_calls"] = [
                {"id": call.id, "type": "function",
                 "function": {"name": call.name, "arguments": call.arguments}}
                for call in calls]
        self._messages.append(message)

    def _tools_payload(self):
        if not self._tools:
            return None
        return [spec.to_openai() for spec in self._tools]

    def _check_turn(self, text):
        if not isinstance(text, str) or not text.strip():
            raise ValidationError("message text must be a non-empty string")
        if self._turns >= self._max_turns:
            raise ValidationError("this session has reached its turn limit",
                                  details={"max_turns": self._max_turns})


class ToolCallShim:
    """Adapter so streamed tool calls look like provider.ToolCall."""

    __slots__ = ("id", "name", "arguments")

    def __init__(self, item):
        self.id = str(item.get("id") or "")
        self.name = str(item.get("name") or "")
        self.arguments = str(item.get("arguments") or "")


def _normalise_tools(tools):
    if tools is None:
        return []
    if not isinstance(tools, (list, tuple)):
        raise ValidationError("tools must be a list of ToolSpec")
    specs = []
    seen = set()
    for item in tools:
        if not isinstance(item, ToolSpec):
            raise ValidationError("tools must be a list of ToolSpec")
        if not isinstance(item.name, str) or not _NAME_RE.match(item.name):
            raise ValidationError("tool names must be 1-64 characters of letters, digits, "
                                  "dot, dash or underscore",
                                  details={"name": item.name})
        if item.name in seen:
            raise ValidationError("duplicate tool name in the allowlist",
                                  details={"name": item.name})
        if not isinstance(item.parameters, dict):
            raise ValidationError("tool parameters must be a JSON-schema object",
                                  details={"name": item.name})
        seen.add(item.name)
        specs.append(item)
    return specs
