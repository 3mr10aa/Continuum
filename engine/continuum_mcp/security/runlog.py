"""Local append-only run log: every model call, every decision, redacted before writing."""
from __future__ import annotations
import json, os, time
from pathlib import Path
from .redaction import redact_obj

class RunLog:
    def __init__(self, directory: Path, date: str | None = None):
        # A run log names its file by the day. A test that reads what it wrote must not depend on
        # which day that is: a run across midnight writes to one file and reads another, and the
        # reader gets FileNotFoundError on a file the writer never named.
        self.dir = Path(directory); self.dir.mkdir(parents=True, exist_ok=True)
        self.date = date

    def _file(self) -> Path:
        return self.dir / f"run-{self.date or time.strftime('%Y%m%d')}.jsonl"

    def append(self, event: dict) -> dict:
        row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **redact_obj(event)}
        with open(self._file(), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            fh.flush(); os.fsync(fh.fileno())
        return row

    def read(self, limit: int = 100) -> list:
        rows = []
        for path in sorted(self.dir.glob("run-*.jsonl"), reverse=True):
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    try: rows.append(json.loads(line))
                    except Exception: continue
                if len(rows) >= limit: return rows
        return rows

    def answered_providers(self) -> set:
        """The providers whose call really came back, read once and kept.

        `provider_rows()` asked this question of 10,000 rows on every GET /v1/providers, and
        again for the local row: two full parses of the log per request, and a number that
        grows with the log. The set is computed in one pass and kept until the log changes -
        the files' (name, size, mtime) is the invalidation key, so a row appended by any
        process is seen on the next read.
        """
        files = sorted(self.dir.glob("run-*.jsonl"))
        stamp = tuple((path.name, path.stat().st_size, path.stat().st_mtime_ns) for path in files)
        cached = getattr(self, "_answered", None)
        if cached is not None and cached[0] == stamp:
            return set(cached[1])
        answered = set()
        for path in files:
            try:
                for line in path.read_text(encoding="utf-8").splitlines():
                    if not line.strip() or '"model_call"' not in line:
                        continue
                    try:
                        row = json.loads(line)
                    except Exception:
                        continue
                    if row.get("event") == "model_call" and row.get("answered") is True:
                        answered.add(row.get("provider"))
            except OSError:
                continue
        answered.discard(None)
        self._answered = (stamp, answered)
        return set(answered)

    def search(self, needle: str, limit: int = 50) -> list:
        return [r for r in self.read(limit=10000) if needle.lower() in json.dumps(r, ensure_ascii=False).lower()][-limit:]
