"""Cross-discipline impact analysis and guarded project execution planning.

Edges point from a prerequisite artifact to its consumer. Changes invalidate all
transitive consumers; rebuilds are blocked until every prerequisite is current.
This module plans work and records state—it does not autonomously approve design.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timezone
from collections import defaultdict, deque
from typing import Iterable


@dataclass
class ProjectArtifact:
    artifact_id: str
    discipline: str
    kind: str
    digest: str
    dependencies: tuple[str, ...] = ()
    revision: int = 1
    status: str = "current"
    evidence_ids: tuple[str, ...] = ()
    dependency_digests: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        if not all(isinstance(v, str) and v.strip() for v in (self.artifact_id, self.discipline, self.kind)):
            raise ValueError("artifact_id, discipline and kind are required")
        if not _valid_digest(self.digest): raise ValueError("artifact digest must be a 64-character SHA-256 hex string")
        if self.revision < 1 or self.status not in {"current", "stale", "blocked", "review_required"}:
            raise ValueError("invalid artifact revision or status")
        if len(set(self.dependencies)) != len(self.dependencies) or self.artifact_id in self.dependencies:
            raise ValueError("dependencies must be unique and cannot contain the artifact itself")
        if self.dependency_digests and set(self.dependency_digests) != set(self.dependencies):
            raise ValueError("dependency_digests must contain exactly the declared dependency IDs")
        if any(not _valid_digest(value) for value in self.dependency_digests.values()):
            raise ValueError("dependency digest snapshots must be SHA-256 hex strings")


def _valid_digest(value):
    if not isinstance(value, str) or len(value) != 64: return False
    try: int(value, 16); return True
    except ValueError: return False


@dataclass(frozen=True)
class ChangeEvent:
    change_id: str
    artifact_id: str
    new_digest: str
    change_type: str
    evidence_id: str
    timestamp: str
    description: str = ""
    def __post_init__(self):
        if not all(isinstance(v, str) and v.strip() for v in
                   (self.change_id, self.artifact_id, self.change_type, self.evidence_id, self.timestamp)):
            raise ValueError("change identity, artifact, type, evidence and timestamp are required")
        if not _valid_digest(self.new_digest): raise ValueError("new_digest must be a SHA-256 hex string")
        try:
            parsed = datetime.fromisoformat(self.timestamp.replace("Z", "+00:00"))
            if parsed.tzinfo is None: raise ValueError
        except ValueError as exc:
            raise ValueError("timestamp must be ISO-8601 with timezone") from exc


class UniversalProjectExecution:
    def __init__(self, project_id: str):
        if not isinstance(project_id, str) or not project_id.strip(): raise ValueError("project_id is required")
        self.project_id = project_id
        self.artifacts: dict[str, ProjectArtifact] = {}
        self.changes: dict[str, ChangeEvent] = {}

    def add_artifact(self, artifact: ProjectArtifact):
        if artifact.artifact_id in self.artifacts: raise ValueError(f"duplicate artifact {artifact.artifact_id}")
        missing = [dep for dep in artifact.dependencies if dep not in self.artifacts]
        if missing: raise ValueError(f"dependencies must be added before their consumers: {missing}")
        if not artifact.dependency_digests:
            artifact.dependency_digests = {dep: self.artifacts[dep].digest for dep in artifact.dependencies}
        self.artifacts[artifact.artifact_id] = artifact

    def validate(self):
        errors=[]
        for artifact in self.artifacts.values():
            for dep in artifact.dependencies:
                if dep not in self.artifacts: errors.append(f"{artifact.artifact_id}: missing dependency {dep}")
        if errors: return {"valid": False, "errors": errors}
        order=[]; indegree={k:0 for k in self.artifacts}; outgoing=defaultdict(list)
        for artifact in self.artifacts.values():
            for dep in artifact.dependencies:
                outgoing[dep].append(artifact.artifact_id); indegree[artifact.artifact_id]+=1
        ready=deque(sorted(k for k,v in indegree.items() if v==0))
        while ready:
            node=ready.popleft(); order.append(node)
            for nxt in sorted(outgoing[node]):
                indegree[nxt]-=1
                if indegree[nxt]==0: ready.append(nxt)
        if len(order)!=len(self.artifacts): errors.append("dependency cycle detected")
        return {"valid": not errors, "errors": errors, "topological_order": order,
                "artifact_count": len(self.artifacts)}

    def _consumers(self):
        consumers=defaultdict(set)
        for artifact in self.artifacts.values():
            for dep in artifact.dependencies: consumers[dep].add(artifact.artifact_id)
        return consumers

    def apply_change(self, event: ChangeEvent):
        if event.change_id in self.changes: raise ValueError(f"duplicate change_id {event.change_id}")
        if event.artifact_id not in self.artifacts: raise KeyError(event.artifact_id)
        validation=self.validate()
        if not validation["valid"]: raise ValueError("cannot apply change to invalid project graph: " + "; ".join(validation["errors"]))
        source=self.artifacts[event.artifact_id]
        blocked_prerequisites = [dep for dep in source.dependencies if self.artifacts[dep].status != "current" or source.dependency_digests.get(dep) != self.artifacts[dep].digest]
        source.digest=event.new_digest; source.revision+=1; source.status="blocked" if blocked_prerequisites else "current"
        source.evidence_ids=tuple(dict.fromkeys((*source.evidence_ids,event.evidence_id)))
        consumers=self._consumers(); impacted=set(); queue=deque(consumers[event.artifact_id])
        while queue:
            node=queue.popleft()
            if node in impacted: continue
            impacted.add(node)
            queue.extend(consumers[node])
        for artifact_id in impacted: self.artifacts[artifact_id].status="stale"
        self.changes[event.change_id]=event
        layers=self._impact_layers(impacted)
        return {"project_id": self.project_id, "change_id": event.change_id,
                "changed_artifact": event.artifact_id, "changed_revision": source.revision,
                "changed_evidence_id": event.evidence_id,
                "changed_artifact_status": source.status,
                "blocked_prerequisites": blocked_prerequisites,
                "invalidated_artifacts": sorted(impacted),
                "impacted_disciplines": sorted({self.artifacts[k].discipline for k in impacted}),
                "execution_waves": layers, "requires_human_review": True,
                "status": "impact_assessed_rebuild_required"}

    def _impact_layers(self, impacted: set[str]):
        if not impacted: return []
        pending=set(impacted); done=set(); layers=[]
        while pending:
            ready=sorted(k for k in pending if set(self.artifacts[k].dependencies).issubset(done | {d for d in self.artifacts[k].dependencies if d not in impacted}))
            if not ready: raise ValueError("impacted dependency graph cannot be topologically scheduled")
            layers.append(ready); done.update(ready); pending.difference_update(ready)
        return layers

    def rebuild_artifact(self, artifact_id: str, *, new_digest: str, evidence_id: str):
        if artifact_id not in self.artifacts: raise KeyError(artifact_id)
        if not _valid_digest(new_digest) or not evidence_id.strip(): raise ValueError("rebuild digest and evidence are required")
        artifact=self.artifacts[artifact_id]
        stale=[dep for dep in artifact.dependencies if self.artifacts[dep].status != "current"]
        if stale:
            artifact.status="blocked"
            raise RuntimeError(f"cannot rebuild {artifact_id}; prerequisites are not current: {stale}")
        artifact.digest=new_digest; artifact.revision+=1; artifact.status="current"
        artifact.dependency_digests={dep: self.artifacts[dep].digest for dep in artifact.dependencies}
        artifact.evidence_ids=tuple(dict.fromkeys((*artifact.evidence_ids,evidence_id)))
        return {"artifact_id": artifact_id, "revision": artifact.revision,
                "status": artifact.status, "evidence_id": evidence_id}

    def readiness(self):
        blocked={k: [d for d in a.dependencies if self.artifacts[d].status != "current" or a.dependency_digests.get(d) != self.artifacts[d].digest]
                 for k,a in self.artifacts.items() if a.status != "current" or any(
                     self.artifacts[d].status != "current" or a.dependency_digests.get(d) != self.artifacts[d].digest
                     for d in a.dependencies)}
        return {"ready": not blocked, "blocked_artifacts": blocked,
                "current_artifacts": sum(a.status == "current" for a in self.artifacts.values()),
                "total_artifacts": len(self.artifacts),
                "approval_note": "technical freshness does not equal professional approval"}
