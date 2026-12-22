"""One local collector inside the app: every reply, every decision, in one place.

The product owner asked for this twice, and it is item 13 of his list: one clear
log for the whole program, every model reads from it, saved locally. A run log
that only records model calls is not that. This collector is the single sink:
model calls, streaming replies in full, tool questions and answers, key events,
refusals, and the run records the panel already writes.

Properties that matter:

* append-only, one file per day, flushed and fsynced per record, so a crash loses
  at most the record in flight;
* every record carries `ts`, `kind`, `session_id` (when there is one) and `run_id`
  (when there is one), so one query answers "what happened in that conversation";
* everything passes through the platform's redaction before it is written;
* it never stores a key, a bearer token or a raw provider body.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .security.redaction import redact_obj


class Collector:
    def __init__(self, directory: Path):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)

    # -- writing -----------------------------------------------------------
    def record(self, kind: str, payload: dict | None = None, *, session_id: str = "",
               run_id: str = "") -> dict:
        row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "kind": kind,
               "session_id": session_id or "", "run_id": run_id or ""}
        row.update(payload or {})
        row = redact_obj(row)
        path = self._file()
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return row

    def record_reply(self, *, session_id: str, provider: str, model: str, text: str,
                     finish_reason: str = "", usage: dict | None = None,
                     attachments: list | None = None, latency_ms=None) -> dict:
        """The whole reply, in one record, including what a limit cut short."""
        return self.record("reply", {"provider": provider, "model": model, "text": text,
                                     "chars": len(text or ""), "finish_reason": finish_reason,
                                     "usage": usage or {}, "latency_ms": latency_ms,
                                     "attachments": [a for a in (attachments or [])]},
                           session_id=session_id)

    # -- reading -----------------------------------------------------------
    def read(self, *, session_id: str = "", since: str = "", limit: int = 1000) -> list:
        rows = []
        for path in sorted(self.dir.glob("*.jsonl")):
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            for line in lines:
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if session_id and row.get("session_id") != session_id:
                    continue
                if since and str(row.get("ts", "")) < since:
                    continue
                rows.append(row)
        rows.sort(key=lambda row: str(row.get("ts", "")))
        return rows[-limit:]

    def sessions(self, limit: int = 100) -> list:
        seen: dict[str, dict] = {}
        for row in self.read(limit=100000):
            key = row.get("session_id") or ""
            if not key:
                continue
            entry = seen.setdefault(key, {"session_id": key, "first": row.get("ts"),
                                          "last": row.get("ts"), "records": 0, "replies": 0})
            entry["last"] = row.get("ts")
            entry["records"] += 1
            if row.get("kind") == "reply":
                entry["replies"] += 1
        ordered = sorted(seen.values(), key=lambda e: str(e.get("last")), reverse=True)
        return ordered[:limit]

    # -- internals ---------------------------------------------------------
    def _file(self) -> Path:
        # The folder is made again if it is gone: a data folder that was moved, cleaned or
        # removed while the process runs must not turn a chat turn into a 500 - the record is
        # the thing that is lost, not the answer. This is also what a second process sharing the
        # data folder relies on after the first one tidied up.
        self.dir.mkdir(parents=True, exist_ok=True)
        return self.dir / f"collector-{time.strftime('%Y%m%d')}.jsonl"
