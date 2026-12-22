"""Tamper-evident append-only evidence chain for decisions and engineering facts."""
import hashlib, json, time
from dataclasses import dataclass, asdict
from typing import Any

@dataclass(frozen=True)
class EvidenceEvent:
    sequence: int
    event_type: str
    subject_id: str
    payload: dict
    source_digest: str|None
    previous_hash: str
    event_hash: str

class EvidenceLedger:
    GENESIS="0"*64
    def __init__(self): self._events=[]
    def append(self,event_type,subject_id,payload,source_digest=None):
        if not event_type or not subject_id: raise ValueError("event type and subject are required")
        if source_digest is not None and (len(source_digest)!=64 or any(c not in "0123456789abcdef" for c in source_digest.lower())): raise ValueError("invalid SHA-256 source digest")
        seq=len(self._events); prev=self._events[-1].event_hash if self._events else self.GENESIS
        body={"sequence":seq,"event_type":event_type,"subject_id":subject_id,"payload":payload,
              "source_digest":source_digest,"previous_hash":prev}
        digest=hashlib.sha256(json.dumps(body,sort_keys=True,separators=(",",":"),default=str).encode()).hexdigest()
        event=EvidenceEvent(**body,event_hash=digest); self._events.append(event); return event
    def verify(self):
        previous=self.GENESIS
        for i,e in enumerate(self._events):
            body={"sequence":e.sequence,"event_type":e.event_type,"subject_id":e.subject_id,
                  "payload":e.payload,"source_digest":e.source_digest,"previous_hash":e.previous_hash}
            actual=hashlib.sha256(json.dumps(body,sort_keys=True,separators=(",",":"),default=str).encode()).hexdigest()
            if e.sequence!=i or e.previous_hash!=previous or e.event_hash!=actual:
                return {"valid":False,"failed_sequence":i}
            previous=e.event_hash
        return {"valid":True,"events":len(self._events),"head":previous}
    def events(self): return tuple(self._events)
