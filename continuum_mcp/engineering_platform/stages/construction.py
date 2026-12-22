"""Stage 6: auditable quantity extensions and deterministic CPM scheduling."""
from dataclasses import dataclass
from datetime import date
@dataclass(frozen=True)
class Activity:
    id: str; duration: float; predecessors: tuple[str,...]=()
@dataclass(frozen=True)
class ScheduleResult:
    early_start: dict; early_finish: dict; late_start: dict; late_finish: dict; total_float: dict; critical_path: tuple[str,...]
def cpm(activities):
    items=list(activities); by={a.id:a for a in items}
    if len(by)!=len(items): raise ValueError('activity IDs must be unique')
    for a in items:
        if a.duration<0: raise ValueError('activity duration cannot be negative')
        missing=set(a.predecessors)-set(by)
        if missing: raise ValueError(f'{a.id}: missing predecessors {sorted(missing)}')
    successors={k:[] for k in by}; indeg={k:len(v.predecessors) for k,v in by.items()}
    for a in items:
        for p in a.predecessors: successors[p].append(a.id)
    ready=sorted(k for k,v in indeg.items() if v==0); order=[]
    while ready:
        n=ready.pop(0); order.append(n)
        for s in sorted(successors[n]):
            indeg[s]-=1
            if indeg[s]==0: ready.append(s); ready.sort()
    if len(order)!=len(items): raise ValueError('schedule contains a dependency cycle')
    es={}; ef={}
    for n in order:
        es[n]=max((ef[p] for p in by[n].predecessors),default=0.0); ef[n]=es[n]+by[n].duration
    project_finish=max(ef.values(),default=0.0); lf={}; ls={}
    for n in reversed(order):
        lf[n]=min((ls[s] for s in successors[n]),default=project_finish); ls[n]=lf[n]-by[n].duration
    tf={n:ls[n]-es[n] for n in by}; critical=tuple(n for n in order if abs(tf[n])<1e-9)
    return ScheduleResult(es,ef,ls,lf,tf,critical)
def measured_quantity(length, width=None, height=None, unit='m'):
    vals=[length]+[v for v in (width,height) if v is not None]
    if any(v<0 for v in vals): raise ValueError('negative quantity dimensions are invalid')
    if width is None: return {'value':length,'dimension':'length','unit':unit,'method':'direct_measurement'}
    if height is None: return {'value':length*width,'dimension':'area','unit':unit+'^2','method':'rectangular_product'}
    return {'value':length*width*height,'dimension':'volume','unit':unit+'^3','method':'rectangular_product'}
