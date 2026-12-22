"""Stage 1: conservative architectural topology and room/adjacency analysis."""
from __future__ import annotations
from dataclasses import dataclass
from math import hypot
from typing import Iterable, Sequence

@dataclass(frozen=True)
class Space:
    id: str
    polygon: tuple[tuple[float,float], ...]
    level_id: str
    name: str = ""

@dataclass(frozen=True)
class SpaceMetrics:
    area: float
    perimeter: float
    centroid: tuple[float,float]

@dataclass(frozen=True)
class ArchitectureReport:
    metrics: dict[str,SpaceMetrics]
    adjacency: tuple[tuple[str,str], ...]
    warnings: tuple[str,...]

def _cross(a,b,c): return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
def _segments_touch(a,b,c,d,eps):
    def on(p,q,r): return min(p[0],r[0])-eps<=q[0]<=max(p[0],r[0])+eps and min(p[1],r[1])-eps<=q[1]<=max(p[1],r[1])+eps
    x1,x2,x3,x4=_cross(a,b,c),_cross(a,b,d),_cross(c,d,a),_cross(c,d,b)
    return ((x1* x2 < -eps*eps and x3*x4 < -eps*eps) or
            (abs(x1)<=eps and on(a,c,b)) or (abs(x2)<=eps and on(a,d,b)) or
            (abs(x3)<=eps and on(c,a,d)) or (abs(x4)<=eps and on(c,b,d)))
def _validate(poly):
    if len(poly)<3: return "fewer than three vertices"
    if len(set(poly))<3: return "fewer than three distinct vertices"
    n=len(poly)
    for i in range(n):
        a,b=poly[i],poly[(i+1)%n]
        if hypot(b[0]-a[0],b[1]-a[1])==0: return "zero-length edge"
        for j in range(i+1,n):
            if j in (i,(i+1)%n) or (j+1)%n==i: continue
            if _segments_touch(a,b,poly[j],poly[(j+1)%n],1e-9): return "self-intersecting boundary"
    return None
def _metrics(poly):
    cross=[poly[i][0]*poly[(i+1)%len(poly)][1]-poly[(i+1)%len(poly)][0]*poly[i][1] for i in range(len(poly))]
    twice=sum(cross); area=abs(twice)/2
    if abs(twice)<1e-12: return SpaceMetrics(0,0,(float('nan'),float('nan')))
    cx=sum((poly[i][0]+poly[(i+1)%len(poly)][0])*cross[i] for i in range(len(poly)))/(3*twice)
    cy=sum((poly[i][1]+poly[(i+1)%len(poly)][1])*cross[i] for i in range(len(poly)))/(3*twice)
    perimeter=sum(hypot(poly[(i+1)%len(poly)][0]-poly[i][0],poly[(i+1)%len(poly)][1]-poly[i][1]) for i in range(len(poly)))
    return SpaceMetrics(area,perimeter,(cx,cy))
def _shared_boundary(a,b,eps):
    # Adjacency is established only by overlapping collinear boundary segments.
    for i in range(len(a)):
        p,q=a[i],a[(i+1)%len(a)]
        for j in range(len(b)):
            r,s=b[j],b[(j+1)%len(b)]
            if abs(_cross(p,q,r))>eps or abs(_cross(p,q,s))>eps: continue
            dx,dy=q[0]-p[0],q[1]-p[1]; den=dx*dx+dy*dy
            t1=((r[0]-p[0])*dx+(r[1]-p[1])*dy)/den; t2=((s[0]-p[0])*dx+(s[1]-p[1])*dy)/den
            if min(1,max(t1,t2))-max(0,min(t1,t2))>eps: return True
    return False
def analyze_spaces(spaces: Iterable[Space], adjacency_tolerance: float=1e-6) -> ArchitectureReport:
    items=list(spaces); metrics={}; warnings=[]
    if len({s.id for s in items})!=len(items): raise ValueError('space IDs must be unique')
    for s in items:
        err=_validate(s.polygon)
        if err: warnings.append(f'{s.id}: {err}'); continue
        m=_metrics(s.polygon)
        if m.area<=0: warnings.append(f'{s.id}: zero area'); continue
        metrics[s.id]=m
    links=[]
    valid=[s for s in items if s.id in metrics]
    for i,a in enumerate(valid):
        for b in valid[i+1:]:
            if a.level_id==b.level_id and _shared_boundary(a.polygon,b.polygon,adjacency_tolerance): links.append(tuple(sorted((a.id,b.id))))
    return ArchitectureReport(metrics,tuple(sorted(links)),tuple(warnings))
