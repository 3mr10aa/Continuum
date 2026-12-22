"""Typed MEP connectivity, conservative AABB screening and 3D clearance kernels."""
from dataclasses import dataclass
from collections import defaultdict, deque
from math import isfinite, pi, sqrt, log10


@dataclass(frozen=True)
class NetworkEdge:
    id: str; start: str; end: str; system_id: str; discipline: str


@dataclass(frozen=True)
class AABB:
    id: str; minimum: tuple[float,float,float]; maximum: tuple[float,float,float]; discipline: str


@dataclass(frozen=True)
class MEPReport:
    components: tuple[tuple[str,...],...]
    dangling_nodes: tuple[str,...]
    mixed_system_edges: tuple[str,...]
    clashes: tuple[tuple[str,str],...]


@dataclass(frozen=True)
class Segment3D:
    id: str
    start: tuple[float,float,float]
    end: tuple[float,float,float]
    radius: float
    discipline: str
    system_id: str = ""

    def __post_init__(self):
        if not self.id or not self.discipline:
            raise ValueError("3D route segment requires ID and discipline")
        if len(self.start) != 3 or len(self.end) != 3 or not all(isfinite(v) for v in self.start+self.end):
            raise ValueError("3D route segment endpoints must be finite XYZ triples")
        if not isfinite(self.radius) or self.radius < 0:
            raise ValueError("route radius must be finite and non-negative")


@dataclass(frozen=True)
class ClearanceFinding:
    first_id: str
    second_id: str
    centreline_distance: float
    available_clearance: float
    required_clearance: float
    deficit: float


def _overlap(a,b,tol):
    # A positive tol is a requested minimum gap: inflate each box by tol/2.
    return all(a.minimum[i] < b.maximum[i] + tol and b.minimum[i] < a.maximum[i] + tol for i in range(3))


def analyze_network(edges, declared_nodes=(), boxes=(), clearance=0.0):
    edges=list(edges); declared=set(declared_nodes); graph=defaultdict(set); node_systems=defaultdict(set); mixed=[]; dangling=set()
    if not isfinite(clearance) or clearance < 0:
        raise ValueError("clearance must be finite and non-negative")
    if len({e.id for e in edges}) != len(edges):
        raise ValueError("network edge IDs must be unique")
    for e in edges:
        if not e.start or not e.end or not e.system_id: dangling.add(e.id); continue
        graph[e.start].add(e.end); graph[e.end].add(e.start)
        node_systems[e.start].add(e.system_id); node_systems[e.end].add(e.system_id)
        if declared and (e.start not in declared or e.end not in declared): dangling.add(e.id)
    unseen=set(graph); comps=[]
    while unseen:
        root=min(unseen); q=deque([root]); unseen.remove(root); comp=[]
        while q:
            n=q.popleft(); comp.append(n)
            for nxt in graph[n]:
                if nxt in unseen: unseen.remove(nxt); q.append(nxt)
        comps.append(tuple(sorted(comp)))
    for e in edges:
        if e.start and e.end and (len(node_systems[e.start])>1 or len(node_systems[e.end])>1): mixed.append(e.id)
    boxes=list(boxes); clashes=[]
    for box in boxes:
        if (len(box.minimum) != 3 or len(box.maximum) != 3 or
            not all(isfinite(v) for v in box.minimum+box.maximum) or
            any(box.minimum[i] >= box.maximum[i] for i in range(3))):
            raise ValueError(f'{box.id}: invalid AABB bounds')
    if len({b.id for b in boxes}) != len(boxes):
        raise ValueError("AABB IDs must be unique")
    for i,a in enumerate(boxes):
        for b in boxes[i+1:]:
            if a.discipline!=b.discipline and _overlap(a,b,clearance): clashes.append(tuple(sorted((a.id,b.id))))
    return MEPReport(tuple(sorted(comps)),tuple(sorted(dangling)),tuple(sorted(set(mixed))),tuple(sorted(clashes)))


def _dot(a,b): return sum(x*y for x,y in zip(a,b))
def _sub(a,b): return tuple(x-y for x,y in zip(a,b))
def _add(a,b): return tuple(x+y for x,y in zip(a,b))
def _scale(a,s): return tuple(x*s for x in a)


def segment_distance_3d(p1, q1, p2, q2):
    """Exact shortest distance between two finite 3D line segments."""
    u, v, w = _sub(q1,p1), _sub(q2,p2), _sub(p1,p2)
    a, b, c = _dot(u,u), _dot(u,v), _dot(v,v)
    d, e = _dot(u,w), _dot(v,w)
    eps = 1e-15
    if a <= eps and c <= eps:
        return sqrt(_dot(w,w))
    if a <= eps:
        s = 0.0; t = max(0.0,min(1.0,e/c))
    elif c <= eps:
        t = 0.0; s = max(0.0,min(1.0,-d/a))
    else:
        denom = a*c-b*b
        s = max(0.0,min(1.0,(b*e-c*d)/denom)) if abs(denom)>eps else 0.0
        t = (b*s+e)/c
        if t < 0.0:
            t = 0.0; s = max(0.0,min(1.0,-d/a))
        elif t > 1.0:
            t = 1.0; s = max(0.0,min(1.0,(b-d)/a))
    delta = _sub(_add(w,_scale(u,s)),_scale(v,t))
    return sqrt(max(0.0,_dot(delta,delta)))


def analyze_segment_clearances(segments, required_clearance=0.0, *, include_same_discipline=False):
    """Narrow-phase clearance checks between cylindrical route/element centre-lines.

    The returned available clearance is centreline distance minus both radii.
    A deficit is reported when available clearance is less than the explicit rule.
    This models cylinders only; fittings, insulation envelopes and non-circular
    geometry must be represented by conservative radii or a dedicated solid kernel.
    """
    items = list(segments)
    if not isfinite(required_clearance) or required_clearance < 0:
        raise ValueError("required clearance must be finite and non-negative")
    if len({s.id for s in items}) != len(items):
        raise ValueError("segment IDs must be unique")
    findings=[]
    for i, first in enumerate(items):
        for second in items[i+1:]:
            if not include_same_discipline and first.discipline == second.discipline:
                continue
            centre = segment_distance_3d(first.start,first.end,second.start,second.end)
            available = centre-first.radius-second.radius
            deficit = required_clearance-available
            if deficit > 1e-9:
                findings.append(ClearanceFinding(first.id,second.id,centre,available,required_clearance,deficit))
    return tuple(sorted(findings,key=lambda f:(f.first_id,f.second_id)))


def calculate_pipe_headloss(flow_m3_s, diameter_m, length_m, roughness_m,
                            density_kg_m3=998.2, dynamic_viscosity_pa_s=0.001002,
                            minor_loss_coefficient=0.0):
    """Darcy-Weisbach pressure/head loss for one full circular pipe segment."""
    vals=(flow_m3_s,diameter_m,length_m,roughness_m,density_kg_m3,dynamic_viscosity_pa_s,minor_loss_coefficient)
    if not all(isfinite(v) for v in vals): raise ValueError("hydraulic inputs must be finite")
    if diameter_m<=0 or length_m<0 or roughness_m<0 or density_kg_m3<=0 or dynamic_viscosity_pa_s<=0 or minor_loss_coefficient<0:
        raise ValueError("invalid pipe hydraulic dimensions or fluid properties")
    area=pi*diameter_m*diameter_m/4.0
    velocity=flow_m3_s/area
    reynolds=abs(velocity)*diameter_m*density_kg_m3/dynamic_viscosity_pa_s
    relative=roughness_m/diameter_m
    if reynolds <= 1e-12:
        friction=0.0
    elif reynolds < 2300.0:
        friction=64.0/reynolds
    else:
        # Swamee-Jain provides a stable explicit turbulent approximation.
        friction=0.25/(log10(relative/3.7+5.74/(reynolds**0.9))**2)
    velocity_head=velocity*velocity/(2.0*9.80665)
    major=friction*(length_m/diameter_m)*velocity_head
    minor=minor_loss_coefficient*velocity_head
    head=major+minor
    pressure=head*density_kg_m3*9.80665
    return {"velocity_m_s":velocity,"reynolds_number":reynolds,"friction_factor":friction,
            "major_headloss_m":major,"minor_headloss_m":minor,"total_headloss_m":head,
            "pressure_loss_pa":pressure,"friction_model":"laminar_64_over_Re_or_Swamee_Jain"}


def solve_tree_network_flows(edges, demands, *, source_node):
    """Solve continuity on a connected tree network with signed edge flows.

    Positive demand means withdrawal; negative demand means injection. A tree has
    a unique continuity solution. Closed loops are rejected because they require
    an energy/head solver and boundary-condition model, not guessed flow splits.
    """
    edges=list(edges); demand={str(k):float(v) for k,v in demands.items()}
    if not source_node or not edges: raise ValueError('source node and network edges are required')
    if any(not isfinite(v) for v in demand.values()): raise ValueError('demands must be finite')
    if len({e.id for e in edges})!=len(edges): raise ValueError('edge IDs must be unique')
    graph=defaultdict(list); nodes=set()
    for e in edges:
        if not e.start or not e.end or e.start==e.end: raise ValueError(f'{e.id}: invalid edge endpoints')
        graph[e.start].append((e.end,e.id,1)); graph[e.end].append((e.start,e.id,-1)); nodes.update((e.start,e.end))
    if source_node not in nodes or set(demand)-nodes: raise ValueError('source or demand references unknown network node')
    if len(edges)!=len(nodes)-1: raise ValueError('network contains loops or disconnected components; tree continuity solver refuses it')
    parent={source_node:None}; parent_edge={}; order=[source_node]
    for u in order:
        for v,eid,sign in graph[u]:
            if v==parent[u]: continue
            if v in parent: raise ValueError('network cycle detected')
            parent[v]=u; parent_edge[v]=(eid,sign); order.append(v)
    if len(parent)!=len(nodes): raise ValueError('network is disconnected')
    subtree={n:demand.get(n,0.0) for n in nodes}
    for n in reversed(order[1:]): subtree[parent[n]]+=subtree[n]
    if abs(subtree[source_node])>1e-8: raise ValueError('source injection must balance total network demand; set source demand to negative total')
    flows={}
    for n in order[1:]:
        eid,sign=parent_edge[n]
        # sign=+1 means stored edge direction parent -> child; flow positive in edge direction.
        flows[eid]=subtree[n]*sign
    return {'edge_flows':dict(sorted(flows.items())),'node_demands':dict(sorted(demand.items())),
            'source_node':source_node,'continuity_residual':subtree[source_node],
            'solver':'tree_network_continuity','scope':'continuity only; no loop headloss, pump curve, controls or transient analysis'}
