from __future__ import annotations
from typing import Iterable
from .contracts import EngineeringEngine, EngineeringElement, EngineContext, EngineResult, Finding, Acceptance

class EngineRegistry:
    """Explicit engine registry; duplicate names are rejected, never overwritten."""
    def __init__(self): self._engines: dict[str,EngineeringEngine]={}
    def register(self, engine: EngineeringEngine):
        if engine.name in self._engines: raise ValueError(f'Engine already registered: {engine.name}')
        self._engines[engine.name]=engine
    def names(self): return tuple(sorted(self._engines))
    def run(self, name: str, elements: Iterable[EngineeringElement], context: EngineContext) -> EngineResult:
        if name not in self._engines: raise KeyError(name)
        result=self._engines[name].run(tuple(elements),context)
        if result.acceptance == Acceptance.GEOMETRY_CHECKS_PASSED and any(f.severity=='error' for f in result.findings):
            raise RuntimeError('Engine contract violation: passed result contains errors')
        return result
