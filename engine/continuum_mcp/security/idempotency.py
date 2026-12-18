"""One action, once, even when the caller retries.

The key is a hash of the tool and its canonical arguments, not the tool name: two different
writes are two different actions, and the same write twice is one action. Keying on the
name alone would collapse a person's second, different write into the first one's result.

Three states, and the third is the one that matters for money. A key that has finished
returns its stored result - the caller sees success, not an error, because a retry that is
refused teaches a model to try something else instead. A key that is in flight refuses with
a named cause, because a retry arriving while the first call is still running is exactly
the case that charges twice. A key that is new runs.

The ledger is one append-only file beside the run log: a line per transition, so a crash
mid-action leaves "started" with no "done" and the next caller is told the action is in
flight rather than silently repeating it.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path


class InFlight(Exception):
    """The same call is already running. Refused, with the time it started."""

    code = "in_flight"


def key_for(tool: str, args: dict) -> str:
    """The identity of one action: the tool and its arguments, canonicalised."""
    blob = json.dumps({"tool": tool, "args": args}, sort_keys=True, ensure_ascii=False,
                      default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]


class Ledger:
    """Append-only record of what has started and what has finished."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._state: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get("key"):
                self._state[row["key"]] = row

    def _append(self, row: dict) -> None:
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    def claim(self, tool: str, args: dict) -> dict:
        """Take the action, or say what is already known about it.

        Returns {"state": "new"|"done"|"in_flight", ...}. "new" means the caller runs and
        must settle the key afterwards.
        """
        key = key_for(tool, args)
        with self._lock:
            row = self._state.get(key)
            now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            if row and row.get("status") == "done":
                return {"state": "done", "key": key, "result": row.get("result"),
                        "finished_at": row.get("finished_at")}
            if row and row.get("status") == "started":
                return {"state": "in_flight", "key": key, "started_at": row.get("started_at")}
            entry = {"key": key, "tool": tool, "status": "started", "started_at": now}
            self._state[key] = entry
            self._append(entry)
            return {"state": "new", "key": key, "started_at": now}

    def settle(self, key: str, *, result=None, error: str = "") -> None:
        """Record how the action ended, so a later caller gets the same answer."""
        with self._lock:
            now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            entry = {"key": key, "status": "done" if not error else "failed",
                     "finished_at": now}
            if not error:
                entry["result"] = result
            else:
                entry["error"] = error
            self._state[key] = {**self._state.get(key, {}), **entry}
            self._append(entry)
