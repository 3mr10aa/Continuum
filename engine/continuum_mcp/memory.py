"""The local memory the next model reads: one record per turn, and the block built from it.

Item 13 asked for one local memory every model reads from. What existed was a collector that
wrote every reply, an index that held only arena and panel runs, and a chat route that read
none of them: a reply was written without the question beside it, so no reader could rebuild a
conversation, and nothing was ever put back in front of a model. A model that is told nothing
about the turn before it starts the work again from zero, which is exactly what the owner saw.

This module is the missing half:

* `turn_record` and `write` put the question, the answer, the model, the tools that ran and the
  files that were touched in one record, in the collector, under the conversation's own id;
* `recent` reads the newest records back, newest last, from the same files;
* `render` turns them into the block a model reads, bounded, in the language of the program.

One schema, one store, no second memory beside it. The collector stays append-only and keeps
its redaction, because the record is written through it.
"""
from __future__ import annotations

import json
from pathlib import Path

TURN = "turn"
# How much of one answer the memory block carries. Long enough to hold what a turn decided,
# short enough that six of them do not become the answer's own context window.
ANSWER_CHARS = 600
MAX_CHARS = 2400


def question_of(messages) -> str:
    """The person's own words: the last user turn in the request, whatever shape it came in."""
    if isinstance(messages, list):
        for row in reversed(messages):
            if isinstance(row, dict) and row.get("role") == "user":
                text = row.get("content")
                if isinstance(text, str) and text.strip():
                    return text.strip()
                if isinstance(text, list):
                    parts = [p.get("text", "") for p in text if isinstance(p, dict)]
                    joined = " ".join(p for p in parts if p).strip()
                    if joined:
                        return joined
    return ""


def turn_record(*, question: str, answer: str, model: str = "", provider: str = "",
                session_id: str = "", tools=None, files=None, status: str = "",
                said: str = "", source: str = "chat") -> dict:
    """One turn as it is remembered. `said` is the engine's own note, never the model's."""
    return {
        "source": source or "chat",
        "question": (question or "").strip()[:4000],
        "answer": (answer or "").strip()[:12000],
        "model": model or "",
        "provider": provider or "",
        "tools": [str(t) for t in (tools or [])][:20],
        "files": [str(f) for f in (files or [])][:20],
        "status": status or "",
        "said": said or "",
    }


def write(collector, record: dict, *, session_id: str = "") -> dict:
    """Append the turn to the one collector, under the conversation it belongs to."""
    payload = dict(record)
    return collector.record(TURN, payload, session_id=session_id or record.get("session_id", ""))


def _files(collector) -> list[Path]:
    directory = Path(getattr(collector, "dir", "") or "")
    if not directory.is_dir():
        return []
    # The collector writes one file per day, named by date, so the newest file is the last
    # one by name: no stat calls and no reading a year of log to find this morning.
    return sorted(directory.glob("collector-*.jsonl"), reverse=True)


def recent(collector, *, session_id: str = "", limit: int = 6,
           other_sessions: int = 2) -> dict:
    """The last turns of this conversation, and a few from the ones before it.

    Returns `{"same": [...], "other": [...]}`, both oldest-first, because that is the order a
    model reads a conversation in.
    """
    same: list[dict] = []
    other: list[dict] = []
    if collector is None:
        return {"same": same, "other": other}
    for path in _files(collector):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("kind") != TURN:
                continue
            mine = bool(session_id) and row.get("session_id") == session_id
            if mine:
                if len(same) >= limit:
                    continue
                same.append(row)
            else:
                if len(other) >= other_sessions:
                    continue
                other.append(row)
            if len(same) >= limit and len(other) >= other_sessions:
                break
        if len(same) >= limit and len(other) >= other_sessions:
            break
    same.reverse()
    other.reverse()
    return {"same": same, "other": other}


def _when(row: dict) -> str:
    stamp = str(row.get("ts", ""))
    return stamp[11:16] if len(stamp) >= 16 else stamp


def _first(text: str, chars: int) -> str:
    flat = " ".join(str(text or "").split())
    return flat[:chars] + ("…" if len(flat) > chars else "")


def _one(row: dict, index: int, answers: bool = True) -> str:
    question = _first(row.get("question", ""), 220)
    answer = _first(row.get("answer", ""), ANSWER_CHARS)
    model = row.get("model") or "?"
    tools = [t for t in (row.get("tools") or []) if t]
    files = [f for f in (row.get("files") or []) if f]
    tag = " [arena]" if row.get("source") == "arena" else ""
    line = f"[{index}] {_when(row)}{tag} — he asked: {question}"
    if not answers:
        # The question, what ran and what it touched - and not the reply's words. A small model
        # copies the sentence it was handed: on run 50916705842 a question about example_r14.dwg
        # was answered with the previous turn's "example_r13.dwg ... 1484 elements". A turn whose
        # answer comes from a drawing the engine has just read does not need the earlier prose,
        # and that prose carries a different file's name.
        pass
    elif answer:
        line += f"\n    you answered ({model}): {answer}"
    else:
        line += f"\n    you answered ({model}): nothing — the turn failed ({row.get('status') or 'no reason recorded'})"
    if tools:
        line += f"\n    tools that ran: {', '.join(tools)}"
    if files:
        line += f"\n    files touched: {', '.join(files)}"
    return line


def render(turns: dict, *, max_chars: int = MAX_CHARS, answers: bool = True) -> str:
    """The block a model reads. Empty when there is nothing to remember.

    `answers=False` keeps what he asked, what ran and what it touched, and drops the reply's own
    words: the caller uses it on a turn where the answer comes from something the engine just
    read, where the earlier sentence is the thing a small model copies instead of answering.
    """
    same = list((turns or {}).get("same") or [])
    other = list((turns or {}).get("other") or [])
    if not same and not other:
        return ""
    parts: list[str] = []
    if same:
        parts.append("This conversation so far, oldest first:")
        parts += [_one(row, i + 1, answers) for i, row in enumerate(same)]
    if other:
        parts.append("Earlier conversations on this machine, newest first:")
        parts += [_one(row, i + 1, answers) for i, row in enumerate(other)]
    text = "\n".join(parts)
    if len(text) > max_chars:
        # Keep the newest turns, which is the end of the block: what happened last is what the
        # next answer has to continue from.
        text = "…\n" + text[-max_chars:]
    return text
