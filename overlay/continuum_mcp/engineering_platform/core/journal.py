"""Append-only, hash-chained decision journal. It records decisions; it does not silently edit models."""
from __future__ import annotations
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import json
from .contracts import canonical_digest

GENESIS = "0" * 64

@dataclass(frozen=True)
class JournalEvent:
    sequence: int
    event_type: str
    actor_id: str
    reason: str
    subject_ids: tuple[str,...]
    before: Any
    after: Any
    evidence_refs: tuple[str,...]
    previous_hash: str
    created_at: str
    event_hash: str

class DecisionJournal:
    def __init__(self, path: str | Path | None = None):
        self.path=Path(path) if path is not None else None
        self._events: list[JournalEvent]=[]
        if self.path and self.path.exists(): self._load_and_verify()

    @property
    def events(self): return tuple(self._events)

    def append(self, event_type: str, actor_id: str, reason: str, subject_ids,
               before=None, after=None, evidence_refs=()) -> JournalEvent:
        if not actor_id or not reason or not event_type: raise ValueError("journal events require type, actor and reason")
        if not subject_ids: raise ValueError("journal event must identify at least one subject")
        if event_type in {"auto_approve","silent_snap","silent_heal","silent_unit_conversion"}:
            raise ValueError("prohibited implicit decision type")
        prev=self._events[-1].event_hash if self._events else GENESIS
        base={"sequence":len(self._events)+1,"event_type":event_type,"actor_id":actor_id,"reason":reason,
              "subject_ids":tuple(subject_ids),"before":before,"after":after,"evidence_refs":tuple(evidence_refs),
              "previous_hash":prev,"created_at":datetime.now(timezone.utc).isoformat()}
        digest=canonical_digest(base)
        event=JournalEvent(**base,event_hash=digest)
        if self.path:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            with self.path.open("a",encoding="utf-8") as f:
                f.write(json.dumps(asdict(event),ensure_ascii=False,sort_keys=True,default=str)+"\n")
                f.flush()
        self._events.append(event)
        return event

    def _load_and_verify(self):
        previous=GENESIS
        with self.path.open("r",encoding="utf-8") as f:
            for line_no,line in enumerate(f,1):
                if not line.strip(): continue
                data=json.loads(line)
                event_hash=data.pop("event_hash")
                data["subject_ids"]=tuple(data["subject_ids"]); data["evidence_refs"]=tuple(data["evidence_refs"])
                if data["previous_hash"] != previous or data["sequence"] != len(self._events)+1:
                    raise ValueError(f"journal chain broken at line {line_no}")
                if canonical_digest(data) != event_hash:
                    raise ValueError(f"journal event modified at line {line_no}")
                event=JournalEvent(**data,event_hash=event_hash)
                self._events.append(event); previous=event_hash

    def verify(self) -> bool:
        previous=GENESIS
        for i,event in enumerate(self._events,1):
            data=asdict(event); digest=data.pop("event_hash")
            if event.sequence != i or event.previous_hash != previous or canonical_digest(data) != digest:
                return False
            previous=digest
        return True
