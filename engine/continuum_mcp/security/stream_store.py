"""One chat request, one answer - even when the caller sends it twice.

A chat request spends money the moment a provider answers it. A dropped connection, a shell
that retries on a timeout, or a person pressing send twice all arrive as the same request, and
each one used to be a fresh call to the model: the second answer was paid for and then thrown
away by the client that had already given up on the first.

So the stream is stored as it is emitted, and a repeat of the same request replays it. The
replay is byte for byte what the first caller received, because the bytes written to the
socket are the bytes kept - not a re-rendering of a parsed answer.

What counts as the same request is the request's own content: the message, the turns, the
model the caller named, the attachments' names, and the session. A caller that knows it may
retry can send `request_id` and that becomes the identity instead, so an edited message with
the same id is still the same action. Nothing else about the request is read.

Three states, the same three the idempotency ledger uses for tools:

  new        nothing is stored under this key: the caller runs, and stores as it goes
  done       a stream finished under this key: the caller receives it again and nothing is spent
  in_flight  a stream is running right now: refused with a named cause, because this is exactly
             the case that charges twice

A stream that broke because the client went away is kept, and replayed. The provider answered
and may have billed for it; sending the request again to produce a second answer the person
never saw is the spending this file exists to stop. A stream that failed inside the engine,
before any answer, is deleted, so a retry is a real attempt.

A record that never settles - a process killed mid-stream - is treated as a broken stream after
`stale_after` seconds rather than blocking that request forever.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def identity(body: dict) -> dict:
    """What makes two chat requests the same request."""
    request_id = str(body.get("request_id") or "").strip()
    if request_id:
        # The caller said which action this is. That is the identity, and nothing else is read:
        # a shell that retries with the same id after tidying the text is retrying, not asking
        # a second question.
        return {"request_id": request_id}
    model = body.get("model") if isinstance(body.get("model"), dict) else {}
    attachments = body.get("attachments") or []
    return {
        "session_id": str(body.get("session_id") or ""),
        "message": str(body.get("message") or ""),
        "messages": body.get("messages") or [],
        "model": {key: model.get(key) for key in ("provider", "model", "base_url")},
        "attachments": [str(a.get("name") or "") for a in attachments if isinstance(a, dict)],
    }


def key_for(body: dict) -> str:
    blob = json.dumps(identity(body), sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]


class StreamStore:
    """The stream of every chat request, kept until its key comes back."""

    def __init__(self, path, *, keep: int = 200, stale_after: float = 600.0):
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True)
        self.keep = keep
        self.stale_after = stale_after

    # -- reading ---------------------------------------------------------------------------
    def _file(self, key: str) -> Path:
        return self.path / f"{key}.jsonl"

    def _read(self, key: str) -> tuple[list, str, dict]:
        """The events already written, the settled state, and the meta line."""
        events, meta, settled = [], {}, ""
        path = self._file(key)
        if not path.exists():
            return events, settled, meta
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                # A half-written last line is a process that died mid-write. What came before
                # it is a real part of the answer and is kept.
                continue
            if "meta" in row:
                meta = row["meta"] or {}
            elif "settled" in row:
                settled = str(row["settled"])
            else:
                events.append(line)
        return events, settled, meta

    def claim(self, body: dict) -> dict:
        """Take the request, or say what is already known about it."""
        key = key_for(body)
        path = self._file(key)
        if path.exists():
            events, settled, meta = self._read(key)
            if settled in ("done", "aborted"):
                return {"state": "done", "key": key, "events": events,
                        "incomplete": settled == "aborted"}
            started = _age(meta.get("started_at"))
            if started is not None and started > self.stale_after:
                return {"state": "done", "key": key, "events": events, "incomplete": True}
            return {"state": "in_flight", "key": key, "started_at": meta.get("started_at")}
        try:
            handle = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            # Two callers arrived at once and the other one won the file.
            events, settled, meta = self._read(key)
            if settled in ("done", "aborted"):
                return {"state": "done", "key": key, "events": events,
                        "incomplete": settled == "aborted"}
            return {"state": "in_flight", "key": key, "started_at": meta.get("started_at")}
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(json.dumps({"meta": {"key": key, "started_at": _now(),
                                              "identity": identity(body)}},
                                    ensure_ascii=False) + "\n")
        self._prune()
        return {"state": "new", "key": key}

    # -- writing ---------------------------------------------------------------------------
    def append(self, key: str, line: str) -> None:
        """Keep one event exactly as it was written to the socket."""
        with self._file(key).open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")

    def settle(self, key: str, status: str = "done") -> None:
        """Record how the stream ended.

        `error` deletes the record: nothing answered, so a retry is a real attempt rather than
        a replay of a failure. `done` and `aborted` keep it, because the answer exists and was
        possibly paid for.
        """
        path = self._file(key)
        if not path.exists():
            return
        if status == "error":
            try:
                path.unlink()
            except OSError:
                pass
            return
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"settled": status, "at": _now()}) + "\n")

    def _prune(self) -> None:
        """Keep the newest `keep` streams; the rest are answers nobody can still be waiting for."""
        try:
            files = sorted(self.path.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
        except OSError:
            return
        for path in files[:max(0, len(files) - self.keep)]:
            try:
                path.unlink()
            except OSError:
                pass


def _age(stamp) -> float | None:
    """Seconds since a `%Y-%m-%dT%H:%M:%S%z` stamp, or None when it cannot be read."""
    if not stamp:
        return None
    try:
        return max(0.0, time.time() - time.mktime(time.strptime(str(stamp), "%Y-%m-%dT%H:%M:%S%z")))
    except (ValueError, OverflowError):
        return None
