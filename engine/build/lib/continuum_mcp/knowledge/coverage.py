"""What was read, what was refused, and what was never looked at.

A per-file refusal is not a coverage record. The rule this ledger enforces came
from a drawing reader that was rebuilt after the person it was built for found
out that a partial read had been presented as a complete one:

    a type is read, or it is named here and the result is refused.

`unread` is its own bucket and cannot be folded into the others: something that
was never opened is not empty, not refused and not read. A dump produced with a
non-empty `unread` or `unrecognised` bucket raises instead of being written,
because a partial answer that looks complete is worse than no answer.
"""
from __future__ import annotations

import json
from pathlib import Path

BUCKETS = ("read", "refused", "empty", "unread", "unrecognised")


class CoverageIncomplete(RuntimeError):
    def __init__(self, ledger):
        self.ledger = ledger
        names = [entry["item"] for entry in ledger.entries
                 if entry["bucket"] in ("unread", "unrecognised")]
        super().__init__("coverage is incomplete; not read: " + ", ".join(names[:10]))


class CoverageLedger:
    def __init__(self, source: str = ""):
        self.source = source
        self.entries: list[dict] = []

    # -- marking -----------------------------------------------------------
    def read(self, item: str, *, kind: str = "", records: int = 0) -> dict:
        return self._mark(item, "read", kind=kind, records=records)

    def refused(self, item: str, *, reason: str, kind: str = "") -> dict:
        return self._mark(item, "refused", kind=kind, reason=reason)

    def empty(self, item: str, *, reason: str = "", kind: str = "") -> dict:
        return self._mark(item, "empty", kind=kind, reason=reason)

    def unread(self, item: str, *, reason: str = "not opened", kind: str = "") -> dict:
        return self._mark(item, "unread", kind=kind, reason=reason)

    def unrecognised(self, item: str, *, reason: str, kind: str = "") -> dict:
        return self._mark(item, "unrecognised", kind=kind, reason=reason)

    def _mark(self, item: str, bucket: str, **extra) -> dict:
        if bucket not in BUCKETS:
            raise ValueError(f"unknown coverage bucket {bucket!r}")
        entry = {"item": str(item), "bucket": bucket}
        entry.update({k: v for k, v in extra.items() if v not in (None, "")})
        self.entries.append(entry)
        return entry

    # -- asking ------------------------------------------------------------
    def count(self, bucket: str) -> int:
        return sum(1 for entry in self.entries if entry["bucket"] == bucket)

    def is_complete(self) -> bool:
        return self.count("unread") == 0 and self.count("unrecognised") == 0

    def assert_complete(self) -> None:
        if not self.is_complete():
            raise CoverageIncomplete(self)

    def merge(self, other: "CoverageLedger") -> "CoverageLedger":
        self.entries.extend(other.entries)
        return self

    # -- output ------------------------------------------------------------
    def to_dict(self) -> dict:
        return {"source": self.source,
                "counts": {bucket: self.count(bucket) for bucket in BUCKETS},
                "complete": self.is_complete(),
                "entries": list(self.entries)}

    def write(self, path) -> Path:
        """Write the ledger only when it is complete; refuse otherwise."""
        self.assert_complete()
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        return path
