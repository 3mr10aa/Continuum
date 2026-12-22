"""Weighted differential-level network adjustment with a fixed benchmark datum."""
from __future__ import annotations
from dataclasses import dataclass
from math import isfinite

@dataclass(frozen=True)
class LevelObservation:
    id: str
    from_point: str
    to_point: str
    delta_height: float
    sigma: float
    def __post_init__(self):
        if not self.id or not self.from_point or not self.to_point or self.from_point == self.to_point:
            raise ValueError('level observation requires an ID and distinct endpoints')
        if not isfinite(self.delta_height) or not isfinite(self.sigma) or self.sigma <= 0:
            raise ValueError('height difference must be finite and sigma positive')

@dataclass(frozen=True)
class LevelAdjustment:
    elevations: dict[str, float]
    residuals: dict[str, float]
    variance_factor: float
    redundancy: int
    iterations: int


def _solve(a, b):
    n=len(b); m=[list(map(float,row))+[float(v)] for row,v in zip(a,b)]
    if not n or any(len(r)!=n+1 for r in m): raise ValueError('normal matrix must be non-empty and square')
    scales=[max(abs(x) for x in r[:-1]) for r in m]
    if any(s==0 for s in scales): raise ValueError('level network rank deficient; benchmark datum/connectivity missing')
    for c in range(n):
        p=max(range(c,n),key=lambda r:abs(m[r][c])/scales[r])
        if abs(m[p][c])<1e-13*scales[p]: raise ValueError('level network rank deficient')
        m[c],m[p]=m[p],m[c]; scales[c],scales[p]=scales[p],scales[c]
        q=m[c][c]; m[c]=[x/q for x in m[c]]
        for r in range(n):
            if r==c: continue
            f=m[r][c]; m[r]=[m[r][j]-f*m[c][j] for j in range(n+1)]
    return [m[i][-1] for i in range(n)]

def adjust_level_network(fixed_benchmarks, observations):
    fixed={str(k):float(v) for k,v in fixed_benchmarks.items()}; obs=list(observations)
    if not fixed or any(not isfinite(v) for v in fixed.values()): raise ValueError('finite fixed benchmark elevations are required')
    if len({o.id for o in obs})!=len(obs): raise ValueError('level observation IDs must be unique')
    points=set(fixed)
    for o in obs: points.update((o.from_point,o.to_point))
    unknown=sorted(points-set(fixed)); idx={p:i for i,p in enumerate(unknown)}
    if not unknown: raise ValueError('no unknown benchmark points')
    # Require every unknown to be connected to at least one fixed benchmark.
    graph={p:set() for p in points}
    for o in obs: graph[o.from_point].add(o.to_point); graph[o.to_point].add(o.from_point)
    seen=set(fixed); stack=list(fixed)
    while stack:
        p=stack.pop()
        for q in graph[p]-seen: seen.add(q); stack.append(q)
    if not points<=seen: raise ValueError('disconnected level network contains an undatumed component')
    if len(obs)<=len(unknown): raise ValueError('level network must have positive redundancy')
    n=len(unknown); normal=[[0.0]*n for _ in range(n)]; rhs=[0.0]*n
    for o in obs:
        # H_to - H_from = observed delta; unknown terms are solved after fixed values moved right.
        row=[0.0]*n; const=0.0
        if o.to_point in idx: row[idx[o.to_point]]=1.0
        else: const+=fixed[o.to_point]
        if o.from_point in idx: row[idx[o.from_point]]-=1.0
        else: const-=fixed[o.from_point]
        target=o.delta_height-const; w=1/(o.sigma*o.sigma)
        for i,a in enumerate(row):
            rhs[i]+=w*a*target
            for j,b in enumerate(row): normal[i][j]+=w*a*b
    solution=_solve(normal,rhs); elevations=dict(fixed); elevations.update({p:solution[i] for p,i in idx.items()})
    residuals={o.id:(elevations[o.to_point]-elevations[o.from_point])-o.delta_height for o in obs}
    dof=len(obs)-n; wss=sum((residuals[o.id]/o.sigma)**2 for o in obs)
    return LevelAdjustment(dict(sorted(elevations.items())),dict(sorted(residuals.items())),wss/dof,dof,1)
