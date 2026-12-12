"""Ask before acting: the client gets questions, not a silent write.

This is the mechanism the product owner described: approval comes back to the
client in the form of questions. A tool that changes something never performs
the change on its first call. It returns a ticket and the questions it needs
answered, and it performs the change only when the same tool is called again
with that ticket and every question answered.

Nothing here is a policy engine and nothing here decides for the person. It
holds the questions, it validates that every one of them was answered, and it
binds the answers to the exact intent (the tool name and the facts it was
asked about) so an answer given for one write cannot approve another.

    blocked = asks_first_open(tool="workspace_write", intent={"path": p},
                              questions=[{"id": "path", "question": "...", ...}],
                              ticket=ticket, answers=answers)
    if blocked is not None:
        return blocked          # no side effect happened
    ...perform the write...

A ticket is process-lifetime only, and it is consumed once. A restart loses
pending tickets; that is deliberate, because a question asked before a restart
must be asked again rather than answered from a stale file.
"""
from __future__ import annotations

import secrets
import time

# The tools that ask a question before they act. The authority for *which* tools change
# state is `continuum_mcp.agent.mutations.MUTATING_TOOLS`, held once; this is the subset
# that currently opens a ticket, and a test asserts it stays a subset of that list.
ASK_FIRST_TOOLS = {
    "workspace_write": "creates or overwrites a file in the workspace",
    "knowledge_ingest": "writes chunks and vectors into the local store",
    "web_ingest": "fetches a page and writes its chunks into the local store",
}

MUTATING_TOOLS = ASK_FIRST_TOOLS   # older name, kept so existing imports do not break

MAX_OPEN_TICKETS = 64


class QuestionError(RuntimeError):
    pass


class QuestionBook:
    def __init__(self, *, clock=None, max_open: int = MAX_OPEN_TICKETS):
        self._clock = clock or (lambda: time.strftime("%Y-%m-%dT%H:%M:%S%z"))
        self._tickets: dict[str, dict] = {}
        self._max_open = max_open

    # -- public ------------------------------------------------------------
    def open_ticket(self, *, tool: str, intent: dict, questions: list) -> dict:
        """Create a ticket and return the payload the client is shown."""
        if not tool:
            raise QuestionError("a ticket needs the tool it belongs to")
        normalised = [_normalise(q, index) for index, q in enumerate(questions)]
        if not normalised:
            raise QuestionError("a mutating tool must ask at least one question")
        self._expire()
        ticket_id = "q_" + secrets.token_hex(8)
        record = {"ticket": ticket_id, "tool": tool, "intent": dict(intent or {}),
                  "questions": normalised, "opened_at": self._clock(), "answered_at": None}
        self._tickets[ticket_id] = record
        return {"status": "needs_answers", "tool": tool, "ticket": ticket_id,
                "questions": [{"id": q["id"], "question": q["question"], "kind": q["kind"],
                               **({"choices": q["choices"]} if q.get("choices") else {})}
                              for q in normalised],
                "note": "Nothing has been written. Answer every question and call this tool "
                        "again with the same ticket and your answers."}

    def answer(self, ticket_id: str, answers: dict) -> dict:
        """Validate the answers and return the ticket's intent. Consumes the ticket."""
        record = self._tickets.get(ticket_id)
        if record is None:
            raise QuestionError("this ticket is unknown or has already been used")
        missing = [q["id"] for q in record["questions"]
                   if (answers or {}).get(q["id"]) in (None, "", [], {})]
        if missing:
            raise QuestionError("unanswered questions: " + ", ".join(missing))
        for question in record["questions"]:
            value = answers[question["id"]]
            if question["kind"] == "confirm" and not _truthy(value):
                raise QuestionError(f"the answer to {question['id']!r} was no; nothing was written")
            if question.get("choices") and value not in question["choices"]:
                raise QuestionError(f"the answer to {question['id']!r} is not one of the offered choices")
        record["answered_at"] = self._clock()
        del self._tickets[ticket_id]
        return record["intent"]

    def pending(self) -> list:
        return [{"ticket": t["ticket"], "tool": t["tool"], "opened_at": t["opened_at"]}
                for t in self._tickets.values()]

    def discard(self, ticket_id: str) -> bool:
        return self._tickets.pop(ticket_id, None) is not None

    # -- internals ---------------------------------------------------------
    def _expire(self) -> None:
        while len(self._tickets) >= self._max_open:
            oldest = min(self._tickets, key=lambda k: self._tickets[k]["opened_at"])
            del self._tickets[oldest]


def asks_first_open(*, tool: str, intent: dict, questions: list, ticket: str = "",
                    answers: dict | None = None, book: QuestionBook | None = None):
    """Return the question payload when the call has not been answered yet.

    Returns ``None`` when the ticket is valid and every question is answered,
    which is the only case in which the caller may perform the change.
    """
    book = book or default_book()
    if ticket:
        approved_intent = book.answer(ticket, answers or {})   # raises on a missing or refused answer
        if approved_intent != dict(intent or {}):
            # The person answered a question about one set of arguments. If the call
            # now carries different ones, the answer does not cover it and a new
            # question is required; the change is undone rather than executed.
            raise QuestionError("the arguments changed after the question was asked; "
                                "ask again before acting on them")
        return None
    return book.open_ticket(tool=tool, intent=intent, questions=questions)


def ask_or_continue(tool: str, intent: dict, questions: list, *, ticket: str = "",
                    answers: dict | None = None, gate=None, chat_id: str | None = None):
    """The person's approval, in the form they asked for.

    With automation on for this scope there is nothing to ask and nothing to return. With it
    off, the call does not refuse and does not act: it comes back as questions, and answering
    them is the approval for this one call. A refusal is not a question, and a question is what
    was asked for.
    """
    if gate is not None and gate.automation_allowed(chat_id):
        return None
    return asks_first_open(tool=tool, intent=intent, questions=questions,
                           ticket=ticket, answers=answers)


_DEFAULT: QuestionBook | None = None


def build_plan_body(**plan):
    """The plan body a write is asked about, built by the engine that checks it.

    The product layer asks this module for a plan body and refuses by name when there is none; the
    body is engine state, so it comes from the gate's own builder and not from the caller.
    """
    from continuum_mcp.drawing import plan_gate
    return plan_gate().build_plan_body(**plan)


def default_book() -> QuestionBook:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = QuestionBook()
    return _DEFAULT


def _normalise(question, index: int) -> dict:
    if isinstance(question, str):
        question = {"id": f"q{index}", "question": question}
    if not isinstance(question, dict) or not question.get("question"):
        raise QuestionError("each question needs a 'question' string")
    kind = question.get("kind", "text")
    if kind not in ("text", "confirm", "choice"):
        raise QuestionError(f"unknown question kind {kind!r}")
    return {"id": question.get("id") or f"q{index}", "question": question["question"],
            "kind": kind, "choices": list(question.get("choices") or [])}


def _truthy(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("yes", "y", "true", "1", "نعم", "أيوة", "ايوه")
    return bool(value)
