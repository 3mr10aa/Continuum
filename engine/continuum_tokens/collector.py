"""The local collector: one record of every call and every reply.

The application keeps this file on the machine it runs on.  Nothing is sent
anywhere: the collector opens a path the caller chose and appends to it.

Two records exist:

* ``call``  - one per provider request: base URL, model, HTTP status, how long
  the call took, the usage the provider reported, the stop reason, and the
  error code when the call failed.
* ``reply`` - one per reply that came back: the visible text, the reasoning
  text the model sent, any tool calls, the stop reason and the usage.

The collector never receives a key, so a key cannot appear in a record.  What
it does not protect against is a model that repeats the key in its own text;
that is the redaction layer's job, and the provider redacts before it records.

Records are one JSON object per line, so the file can be read with grep, jq,
or a plain text editor without this module.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone

from .errors import StorageError

RECORD_VERSION = 1


class LocalCollector:
    """Append-only JSONL record of provider calls and replies."""

    def __init__(self, path, *, fsync=True):
        if not isinstance(path, str) or not path:
            raise StorageError("path must be a non-empty string")
        full = os.path.abspath(path)
        directory = os.path.dirname(full)
        if not os.path.isdir(directory):
            raise StorageError("the collector directory does not exist",
                               details={"path": directory})
        self.path = full
        self._lock = threading.Lock()
        self._fsync = bool(fsync)
        try:
            with open(self.path, "a", encoding="utf-8"):
                pass
        except OSError as exc:
            raise StorageError("the collector file cannot be written by this account",
                               details={"path": self.path, "errno": exc.errno}) from None

    # -- the two records ---------------------------------------------------
    def record_call(self, *, provider, model, status=None, latency_s=None, stream=False,
                    usage=None, stop_reason="", error_code="", error_message=""):
        return self._write({
            "kind": "call",
            "provider": str(provider),
            "model": str(model),
            "status": status,
            "latency_s": None if latency_s is None else round(float(latency_s), 6),
            "stream": bool(stream),
            "usage": dict(usage or {}),
            "stop_reason": str(stop_reason or ""),
            "error_code": str(error_code or ""),
            "error_message": str(error_message or ""),
        })

    def record_reply(self, *, provider, model, text, reasoning="", tool_calls=(),
                     stop_reason="", usage=None):
        return self._write({
            "kind": "reply",
            "provider": str(provider),
            "model": str(model),
            "text": str(text or ""),
            "reasoning": str(reasoning or ""),
            "tool_calls": [dict(call) for call in (tool_calls or ())],
            "stop_reason": str(stop_reason or ""),
            "usage": dict(usage or {}),
        })

    # -- reading back ------------------------------------------------------
    def records(self):
        """Every record in the file, oldest first. Read-only convenience."""
        out = []
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        out.append({"kind": "unreadable", "line": line})
        except OSError as exc:
            raise StorageError("the collector file cannot be read",
                               details={"path": self.path, "errno": exc.errno}) from None
        return out

    # -- internals ---------------------------------------------------------
    def _write(self, record):
        record = dict(record)
        record["v"] = RECORD_VERSION
        record["ts"] = datetime.fromtimestamp(time.time(), timezone.utc).isoformat()
        line = json.dumps(record, sort_keys=True, ensure_ascii=False, default=str)
        with self._lock:
            try:
                with open(self.path, "a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
                    handle.flush()
                    if self._fsync:
                        os.fsync(handle.fileno())
            except OSError as exc:
                raise StorageError("the collector file cannot be written",
                                   details={"path": self.path, "errno": exc.errno}) from None
        return record
