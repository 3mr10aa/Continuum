"""Evidence, derivation and human approval records for auditable engineering facts."""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping
from .contracts import canonical_digest

@dataclass(frozen=True)
class SourceArtifact:
    id: str
    uri_or_path: str
    media_type: str
    sha256: str
    revision: str | None = None
    captured_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    def __post_init__(self):
        if not self.id or not self.uri_or_path or not self.media_type: raise ValueError("source identity and media type are required")
        if len(self.sha256) != 64 or any(c not in "0123456789abcdefABCDEF" for c in self.sha256):
            raise ValueError("sha256 must be a 64-character hexadecimal digest")

@dataclass(frozen=True)
class DerivationRecord:
    id: str
    output_element_id: str
    method: str
    input_refs: tuple[str,...]
    parameters: Mapping[str,Any]
    software: str
    software_version: str
    result_digest: str
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    def __post_init__(self):
        if not self.id or not self.output_element_id or not self.method or not self.software:
            raise ValueError("derivation identity, method and software are required")
        if not self.input_refs: raise ValueError("derived facts require at least one input reference")
        if len(self.result_digest) != 64 or any(c not in "0123456789abcdefABCDEF" for c in self.result_digest):
            raise ValueError("derivation result_digest must be a SHA-256 hex digest")

@dataclass(frozen=True)
class ApprovalRecord:
    id: str
    subject_id: str
    approver_id: str
    decision: str
    reason: str
    evidence_refs: tuple[str,...]
    scope: str
    approved_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    def __post_init__(self):
        if not all((self.id,self.subject_id,self.approver_id,self.reason,self.scope)):
            raise ValueError("approval requires id, subject, approver, reason and scope")
        if self.decision not in {"approved","rejected","conditional"}: raise ValueError("invalid approval decision")
        if self.decision == "approved" and not self.evidence_refs:
            raise ValueError("approval requires evidence references")

@dataclass(frozen=True)
class Fact:
    subject_id: str
    predicate: str
    value: Any
    source_refs: tuple[str,...]
    derivation_ref: str | None = None
    approval_ref: str | None = None
    confidence: str = "observed"
    def __post_init__(self):
        if self.confidence not in {"observed","derived","inferred","assumed","approved"}:
            raise ValueError("unknown confidence state")
        if self.confidence == "observed" and not self.source_refs:
            raise ValueError("observed facts require source evidence")
        if self.confidence == "derived" and not self.derivation_ref:
            raise ValueError("derived facts require a derivation record")
        if self.confidence == "approved" and not self.approval_ref:
            raise ValueError("approved facts require an approval record")

    @property
    def digest(self) -> str:
        return canonical_digest({"subject":self.subject_id,"predicate":self.predicate,"value":self.value,
                                 "sources":self.source_refs,"derivation":self.derivation_ref,
                                 "approval":self.approval_ref,"confidence":self.confidence})
