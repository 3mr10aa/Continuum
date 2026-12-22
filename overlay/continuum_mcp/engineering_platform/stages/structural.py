"""Stage 3: structural analytical graph QA; deliberately not a design solver."""
from dataclasses import dataclass
from collections import defaultdict, deque
@dataclass(frozen=True)
class Member:
    id: str; start: str; end: str; kind: str='beam'; material: str|None=None; section: str|None=None
@dataclass(frozen=True)
class StructuralGraphReport:
    connected_components: tuple[tuple[str,...],...]
    unsupported_components: tuple[tuple[str,...],...]
    unassigned_members: tuple[str,...]
    duplicate_members: tuple[str,...]
def analyze_frame(members, supports=()):
    members=list(members); supports=set(supports); graph=defaultdict(set); unassigned=[]; seen={}; duplicates=[]
    for m in members:
        if not m.start or not m.end or m.start==m.end: unassigned.append(m.id); continue
        key=(m.kind,*sorted((m.start,m.end)))
        if key in seen: duplicates.append(m.id)
        else: seen[key]=m.id
        graph[m.start].add(m.end); graph[m.end].add(m.start)
    comps=[]; unsupported=[]; unseen=set(graph)
    while unseen:
        root=min(unseen); q=deque([root]); unseen.remove(root); comp=[]
        while q:
            n=q.popleft(); comp.append(n)
            for nxt in sorted(graph[n]):
                if nxt in unseen: unseen.remove(nxt); q.append(nxt)
        comp=tuple(sorted(comp)); comps.append(comp)
        if not supports.intersection(comp): unsupported.append(comp)
    return StructuralGraphReport(tuple(sorted(comps)),tuple(sorted(unsupported)),tuple(sorted(unassigned)),tuple(sorted(duplicates)))
