"""Deterministic parallel orchestration across discipline engines."""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Sequence
from .core.contracts import EngineeringElement, EngineContext, EngineResult, Finding, Acceptance
from .core.registry import EngineRegistry

@dataclass
class PortfolioResult:
    project_id: str
    results: dict[str,EngineResult]
    findings: list[Finding] = field(default_factory=list)
    acceptance: Acceptance = Acceptance.REVIEW_REQUIRED
    metrics: dict = field(default_factory=dict)

class EngineeringOrchestrator:
    def __init__(self,registry: EngineRegistry,max_workers: int|None=None):
        self.registry=registry
        self.max_workers=max_workers

    def run_all(self,elements: Sequence[EngineeringElement],context: EngineContext,
                engine_names: Sequence[str]|None=None) -> PortfolioResult:
        names=tuple(engine_names or self.registry.names())
        if len(set(names))!=len(names): raise ValueError('duplicate engine requested')
        unknown=set(names)-set(self.registry.names())
        if unknown: raise KeyError(f'unknown engines: {sorted(unknown)}')
        snapshot=tuple(elements)
        results={}
        with ThreadPoolExecutor(max_workers=self.max_workers or max(1,len(names))) as pool:
            futures={pool.submit(self.registry.run,name,snapshot,context):name for name in names}
            for future in as_completed(futures):
                name=futures[future]
                results[name]=future.result()
        ordered={name:results[name] for name in sorted(results)}
        findings=[finding for name in sorted(ordered) for finding in ordered[name].findings]
        if any(f.severity.lower()=='error' for f in findings): acceptance=Acceptance.REJECTED
        elif any(f.severity.lower() in {'warning','review'} for f in findings): acceptance=Acceptance.REVIEW_REQUIRED
        elif all(r.acceptance==Acceptance.STRUCTURE_VALID for r in ordered.values()): acceptance=Acceptance.STRUCTURE_VALID
        else: acceptance=Acceptance.REVIEW_REQUIRED
        return PortfolioResult(context.project_id,ordered,findings,acceptance,
                               {'engines_run':len(ordered),'elements_supplied':len(snapshot),
                                'parallel_execution':len(ordered)>1,
                                'engine_statuses':{name:result.acceptance.value for name,result in ordered.items()}})
