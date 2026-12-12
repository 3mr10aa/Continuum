"""Local append-only run log: every model call, every decision, redacted before writing."""
from __future__ import annotations
import json, os, time
from pathlib import Path
from .redaction import redact_obj

class RunLog:
    def __init__(self, directory: Path):
        self.dir = Path(directory); self.dir.mkdir(parents=True, exist_ok=True)

    def _file(self) -> Path:
        return self.dir / f"run-{time.strftime('%Y%m%d')}.jsonl"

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

    def search(self, needle: str, limit: int = 50) -> list:
        return [r for r in self.read(limit=10000) if needle.lower() in json.dumps(r, ensure_ascii=False).lower()][-limit:]
