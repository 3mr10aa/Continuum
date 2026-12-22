"""Evidence-preserving dependency graph for one end-to-end engineering project.

Stages consume explicit artifact references and publish content-digested outputs.
Independent nodes execute in parallel; failures block only dependent nodes. The
pipeline never guesses missing inputs or silently mutates upstream artifacts.
"""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping
from .contracts import canonical_digest


class PipelineIntegrityError(RuntimeError):
    pass


@dataclass(frozen=True)
class PipelineArtifact:
    artifact_id: str
    project_id: str
    kind: str
    payload: Any
    source_refs: tuple[str, ...] = ()
    producer: str = "source"
    digest: str = ""

    def __post_init__(self):
        if not all((self.artifact_id,self.project_id,self.kind,self.producer)):
            raise ValueError("pipeline artifacts require ID, project, kind and producer")
        actual=canonical_digest(self.payload)
        if self.digest and self.digest!=actual:
            raise ValueError("pipeline artifact digest does not match its payload")
        object.__setattr__(self,"digest",actual)


@dataclass(frozen=True)
class PipelineTaskContext:
    project_id: str
    node_id: str
    inputs: Mapping[str, PipelineArtifact]
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PipelineNode:
    id: str
    output_kind: str
    input_bindings: Mapping[str, str]
    executor: Callable[[PipelineTaskContext], Any]
    required_kinds: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self):
        if not self.id or not self.output_kind or not callable(self.executor):
            raise ValueError("pipeline node requires ID, output kind and executor")
        if any(not isinstance(port, str) or not port.strip() for port in self.input_bindings):
            raise ValueError("pipeline input port names must be non-empty strings")
        if any(not isinstance(ref, str) or not ref.strip() for ref in self.input_bindings.values()):
            raise ValueError("pipeline input references must be non-empty artifact/node IDs")
        if any(not isinstance(kind, str) or not kind.strip() for kind in self.required_kinds.values()):
            raise ValueError("required artifact kinds must be non-empty strings")
        if set(self.required_kinds)-set(self.input_bindings):
            raise ValueError("required input kinds must refer to declared input ports")


@dataclass(frozen=True)
class PipelineRunResult:
    project_id: str
    status: str
    statuses: Mapping[str, str]
    artifacts: Mapping[str, PipelineArtifact]
    errors: Mapping[str, str]
    blocked_reasons: Mapping[str, str]
    execution_order: tuple[str, ...]
    manifest_digest: str


def run_project_pipeline(project_id: str, initial_artifacts, nodes, *, max_workers=None, metadata=None):
    """Execute the DAG for a project, retaining every output and source digest.

    ``input_bindings`` maps a local input port to an initial artifact ID or a
    producer node ID. Every referenced artifact must exist in the declared plan.
    """
    if not project_id:
        raise ValueError("project ID is required")
    sources=list(initial_artifacts); tasks=list(nodes)
    artifact_map={a.artifact_id:a for a in sources}
    if len(artifact_map)!=len(sources): raise ValueError("initial artifact IDs must be unique")
    for artifact in sources:
        if artifact.project_id!=project_id:
            raise ValueError(f"artifact {artifact.artifact_id} belongs to a different project")
    node_map={n.id:n for n in tasks}
    if len(node_map)!=len(tasks): raise ValueError("pipeline node IDs must be unique")
    if set(node_map)&set(artifact_map): raise ValueError("pipeline node IDs cannot shadow initial artifact IDs")
    refs={ref for node in tasks for ref in node.input_bindings.values()}
    unknown=refs-set(artifact_map)-set(node_map)
    if unknown: raise KeyError(f"pipeline references unknown artifacts/nodes: {sorted(unknown)}")
    dependencies={node_id:{ref for ref in node.input_bindings.values() if ref in node_map}
                  for node_id,node in node_map.items()}
    # Validate cycles before any executor is invoked.
    degree={node_id:len(deps) for node_id,deps in dependencies.items()}
    children={node_id:[] for node_id in node_map}
    for node_id,deps in dependencies.items():
        for parent in deps: children[parent].append(node_id)
    ready=sorted(k for k,v in degree.items() if v==0); topo=[]
    while ready:
        current=ready.pop(0); topo.append(current)
        for child in sorted(children[current]):
            degree[child]-=1
            if degree[child]==0: ready.append(child); ready.sort()
    if len(topo)!=len(tasks): raise ValueError("pipeline dependency graph contains a cycle")

    statuses={}; errors={}; blocked={}; order=[]; pending=set(node_map)
    workers=max(1,min(32,len(tasks) or 1)) if max_workers is None else max_workers
    if not isinstance(workers, int) or isinstance(workers, bool) or workers < 1:
        raise ValueError("max_workers must be a positive integer")
    try:
        metadata_template=deepcopy(dict(metadata or {}))
    except Exception as exc:
        raise PipelineIntegrityError(f"pipeline metadata cannot be isolated: {exc}") from exc
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while pending:
            # A failed dependency deterministically blocks this node; independent work continues.
            newly_blocked=[]
            for node_id in sorted(pending):
                failed=sorted(dep for dep in dependencies[node_id] if statuses.get(dep) in {"failed","blocked"})
                if failed:
                    newly_blocked.append((node_id,failed))
            for node_id,failed in newly_blocked:
                statuses[node_id]="blocked"
                blocked[node_id]=f"upstream stages failed or were blocked: {', '.join(failed)}"
                pending.remove(node_id)
            batch=[node_id for node_id in sorted(pending)
                   if all(dep in statuses and statuses[dep]=="succeeded" for dep in dependencies[node_id])]
            if not batch:
                if pending:
                    raise PipelineIntegrityError(f"pipeline made no progress; unresolved nodes: {sorted(pending)}")
                break
            futures={}
            original_digests={}
            for node_id in batch:
                node=node_map[node_id]
                input_artifacts={}
                for port,ref in node.input_bindings.items():
                    artifact=artifact_map.get(ref)
                    if artifact is None:
                        raise PipelineIntegrityError(f"{node_id}.{port}: upstream artifact {ref!r} is absent")
                    expected=node.required_kinds.get(port)
                    if expected and artifact.kind!=expected:
                        raise PipelineIntegrityError(f"{node_id}.{port}: expected {expected}, received {artifact.kind}")
                    original_digests[ref]=artifact.digest
                    try:
                        copied=deepcopy(artifact)
                    except Exception as exc:
                        raise PipelineIntegrityError(f"artifact {ref!r} cannot be isolated for safe execution: {exc}") from exc
                    input_artifacts[port]=copied
                try:
                    isolated_metadata=deepcopy(metadata_template)
                except Exception as exc:
                    raise PipelineIntegrityError(f"pipeline metadata cannot be isolated for {node_id}: {exc}") from exc
                context=PipelineTaskContext(project_id,node_id,input_artifacts,isolated_metadata)
                futures[node_id]=pool.submit(node.executor,context)
            # Gather the batch in ID order, not completion order, for reproducible manifests.
            for node_id in batch:
                node=node_map[node_id]
                try:
                    payload=futures[node_id].result()
                    for ref,digest in original_digests.items():
                        if artifact_map[ref].digest!=digest or canonical_digest(artifact_map[ref].payload)!=digest:
                            raise PipelineIntegrityError(f"upstream artifact {ref!r} changed during stage execution")
                    input_refs=tuple(sorted(set(node.input_bindings.values())))
                    artifact=PipelineArtifact(node.id,project_id,node.output_kind,payload,input_refs,node.id)
                    artifact_map[node.id]=artifact
                    statuses[node_id]="succeeded"
                    order.append(node_id)
                except Exception as exc:
                    statuses[node_id]="failed"
                    errors[node_id]=f"{type(exc).__name__}: {exc}"
                finally:
                    pending.remove(node_id)
    # Artifact references in the manifest are explicit, ordered and digest-bound.
    manifest={"project_id":project_id,
              "metadata_digest":canonical_digest(metadata_template),
              "initial_artifacts":[{"id":a.artifact_id,"kind":a.kind,"digest":a.digest} for a in sorted(sources,key=lambda a:a.artifact_id)],
              "stages":[{"id":node_id,"status":statuses[node_id],
                         "inputs":dict(sorted(node_map[node_id].input_bindings.items())),
                         "output_digest":artifact_map[node_id].digest if node_id in artifact_map else None,
                         "error":errors.get(node_id),"blocked_reason":blocked.get(node_id)} for node_id in topo]}
    success=all(value=="succeeded" for value in statuses.values())
    overall="succeeded" if success else "partial_failure" if any(v=="succeeded" for v in statuses.values()) else "failed"
    outputs={node_id:artifact_map[node_id] for node_id in sorted(node_map) if node_id in artifact_map}
    return PipelineRunResult(project_id,overall,dict(statuses),outputs,dict(errors),dict(blocked),
                             tuple(order),canonical_digest(manifest))
