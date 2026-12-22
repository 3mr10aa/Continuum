"""Small linear-elastic 3D pin-jointed truss FEM with explicit six-DOF restraint flags."""
from dataclasses import dataclass
from math import sqrt, isfinite
@dataclass(frozen=True)
class TrussNode:
    id:str; x:float; y:float; z:float
    def __post_init__(self):
        if not self.id or not all(isfinite(v) for v in (self.x,self.y,self.z)): raise ValueError('invalid truss node')
@dataclass(frozen=True)
class TrussMember:
    id:str; start:str; end:str; elastic_modulus:float; area:float
    def __post_init__(self):
        if not self.id or self.start==self.end or min(self.elastic_modulus,self.area)<=0 or not all(isfinite(v) for v in (self.elastic_modulus,self.area)): raise ValueError('invalid truss member')
@dataclass(frozen=True)
class TrussLoad:
    node_id:str; fx:float=0.; fy:float=0.; fz:float=0.

def _solve(a,b):
    n=len(b); m=[list(map(float,r))+[float(v)] for r,v in zip(a,b)]; scale=[max(map(abs,r[:-1])) for r in m]
    if any(s==0 for s in scale): raise ValueError('3D truss mechanism: singular stiffness')
    for c in range(n):
        p=max(range(c,n),key=lambda r:abs(m[r][c])/scale[r])
        if abs(m[p][c])<1e-12*scale[p]: raise ValueError('3D truss mechanism or ill-conditioned stiffness')
        m[c],m[p]=m[p],m[c]; scale[c],scale[p]=scale[p],scale[c]
        q=m[c][c]; m[c]=[v/q for v in m[c]]
        for r in range(n):
            if r!=c:
                f=m[r][c]; m[r]=[m[r][j]-f*m[c][j] for j in range(n+1)]
    return [m[i][-1] for i in range(n)]

def solve_truss_3d(nodes,members,restraints,loads=()):
    nodes=list(nodes); members=list(members); loads=list(loads); nd={n.id:n for n in nodes}
    if not nodes or not members or len(nd)!=len(nodes) or len({m.id for m in members})!=len(members): raise ValueError('unique nodes and members required')
    dof={k:tuple(range(3*i,3*i+3)) for i,k in enumerate(sorted(nd))}; size=3*len(nd); K=[[0.]*size for _ in range(size)]; F=[0.]*size
    for m in members:
        if m.start not in nd or m.end not in nd: raise ValueError(f'{m.id}: unknown node')
        a,b=nd[m.start],nd[m.end]; d=(b.x-a.x,b.y-a.y,b.z-a.z); L=sqrt(sum(v*v for v in d))
        if L<=1e-12: raise ValueError(f'{m.id}: zero length')
        n=[v/L for v in d]; k=m.elastic_modulus*m.area/L
        ids=dof[m.start]+dof[m.end]; v=n+[-x for x in n]
        for i,gi in enumerate(ids):
            for j,gj in enumerate(ids): K[gi][gj]+=k*v[i]*v[j]
    for load in loads:
        if load.node_id not in dof or not all(isfinite(v) for v in (load.fx,load.fy,load.fz)): raise ValueError('invalid nodal load')
        for i,v in zip(dof[load.node_id],(load.fx,load.fy,load.fz)): F[i]+=v
    fixed=set()
    for node,flags in restraints.items():
        if node not in dof or len(flags)!=3: raise ValueError('restraints require known node and 3 booleans')
        fixed.update(i for i,flag in zip(dof[node],flags) if flag)
    free=[i for i in range(size) if i not in fixed]
    if not fixed: raise ValueError('3D truss has no restraints')
    u=[0.]*size
    if free:
        uf=_solve([[K[i][j] for j in free] for i in free],[F[i] for i in free])
        for i,v in zip(free,uf): u[i]=v
    Ku=[sum(K[i][j]*u[j] for j in range(size)) for i in range(size)]; residual=[Ku[i]-F[i] for i in range(size)]
    disp={node:tuple(u[i] for i in dof[node]) for node in sorted(nd)}
    reactions={node:tuple(residual[i] if i in fixed else 0. for i in dof[node]) for node in sorted(nd)}
    axial={}
    for m in members:
        a,b=nd[m.start],nd[m.end]; d=(b.x-a.x,b.y-a.y,b.z-a.z); L=sqrt(sum(v*v for v in d)); n=[v/L for v in d]
        rel=[disp[m.end][i]-disp[m.start][i] for i in range(3)]; axial[m.id]=m.elastic_modulus*m.area/L*sum(n[i]*rel[i] for i in range(3))
    balance=tuple(sum(getattr(l,k) for l in loads)+sum(r[i] for r in reactions.values()) for i,k in enumerate(('fx','fy','fz')))
    return {'displacements_m':disp,'reactions_n':reactions,'member_axial_forces_n':axial,'global_force_residual_n':balance,'max_free_dof_residual_n':max((abs(residual[i]) for i in free),default=0.),'solver':'continuum_dense_linear_truss_3d','scope':'linear elastic pin-jointed truss; no buckling, connections, code design or dynamics'}
