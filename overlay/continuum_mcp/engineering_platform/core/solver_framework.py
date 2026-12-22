"""Solver plugin contracts and benchmark harness; never labels a solver certified."""
from dataclasses import dataclass
from typing import Any, Callable
import math, time, hashlib, json

@dataclass(frozen=True)
class SolverDescriptor:
    name: str
    domain: str
    version: str
    units: str
    assumptions: tuple[str,...]=()
    limitations: tuple[str,...]=()

@dataclass
class SolverResult:
    values: dict[str,float]
    units: str
    diagnostics: dict[str,Any]
    solver: str
    converged: bool=True

class SolverRegistry:
    def __init__(self): self._solvers={}
    def register(self,descriptor: SolverDescriptor, solve: Callable):
        key=(descriptor.domain,descriptor.name)
        if key in self._solvers: raise ValueError("solver already registered")
        self._solvers[key]=(descriptor,solve)
    def describe(self):
        return [d for d,_ in self._solvers.values()]
    def solve(self,domain,name,problem):
        try: d,fn=self._solvers[(domain,name)]
        except KeyError: raise KeyError(f"solver not registered: {domain}/{name}")
        result=fn(problem)
        if not isinstance(result,SolverResult): raise TypeError("solver must return SolverResult")
        if result.solver!=d.name: raise ValueError("solver identity mismatch")
        if any(not math.isfinite(v) for v in result.values.values()): raise ValueError("solver returned non-finite value")
        return result

def compare_benchmark(candidate: SolverResult, reference: SolverResult, tolerances: dict[str,float]):
    """Independent reference comparison. Missing values or missing tolerances fail closed."""
    diffs={}
    for key,ref in reference.values.items():
        if key not in candidate.values or key not in tolerances: diffs[key]={"passed":False,"reason":"missing candidate or tolerance"}; continue
        tol=tolerances[key]
        if tol<0 or not math.isfinite(tol): raise ValueError("tolerances must be finite and nonnegative")
        delta=abs(candidate.values[key]-ref)
        diffs[key]={"absolute_error":delta,"tolerance":tol,"passed":delta<=tol}
    return {"passed":candidate.converged and reference.converged and bool(diffs) and all(x["passed"] for x in diffs.values()),
            "candidate_solver":candidate.solver,"reference_solver":reference.solver,"metrics":diffs,
            "certification":"not_certified"}
