"""Dependency-free 3D geometry kernel. Coordinates are finite; units/CRS stay explicit."""
from __future__ import annotations
from dataclasses import dataclass
from math import sqrt, isfinite
from typing import Iterable, Sequence

@dataclass(frozen=True, order=True)
class Vec3:
    x: float; y: float; z: float
    def __post_init__(self):
        if not all(isfinite(v) for v in (self.x,self.y,self.z)): raise ValueError("non-finite coordinate")
    def __iter__(self): return iter((self.x,self.y,self.z))
    def __add__(self,o): return Vec3(self.x+o.x,self.y+o.y,self.z+o.z)
    def __sub__(self,o): return Vec3(self.x-o.x,self.y-o.y,self.z-o.z)
    def __mul__(self,s): return Vec3(self.x*s,self.y*s,self.z*s)
    __rmul__=__mul__
    def dot(self,o): return self.x*o.x+self.y*o.y+self.z*o.z
    def cross(self,o): return Vec3(self.y*o.z-self.z*o.y,self.z*o.x-self.x*o.z,self.x*o.y-self.y*o.x)
    def norm(self): return sqrt(self.dot(self))
    def distance(self,o): return (self-o).norm()

@dataclass(frozen=True)
class AABB:
    minimum: Vec3; maximum: Vec3
    def __post_init__(self):
        if any(a>b for a,b in zip(self.minimum,self.maximum)): raise ValueError("invalid bounds")
    def expanded(self,d):
        if d<0 or not isfinite(d): raise ValueError("expansion must be finite and nonnegative")
        v=Vec3(d,d,d); return AABB(self.minimum-v,self.maximum+v)
    def intersects(self,o):
        return all(a<=d and c<=b for a,b,c,d in zip(self.minimum,self.maximum,o.minimum,o.maximum))
    def clearance_to(self,o):
        gaps=[max(o.minimum.x-self.maximum.x,self.minimum.x-o.maximum.x,0),
              max(o.minimum.y-self.maximum.y,self.minimum.y-o.maximum.y,0),
              max(o.minimum.z-self.maximum.z,self.minimum.z-o.maximum.z,0)]
        return sqrt(sum(x*x for x in gaps))

@dataclass(frozen=True)
class Triangle:
    a: Vec3; b: Vec3; c: Vec3
    def area(self): return self.b.__sub__(self.a).cross(self.c.__sub__(self.a)).norm()/2
    def normal(self):
        n=(self.b-self.a).cross(self.c-self.a); length=n.norm()
        if length==0: raise ValueError("degenerate triangle")
        return n*(1/length)

@dataclass(frozen=True)
class Transform3:
    """Rigid/uniform affine transform: 3x3 matrix plus translation; no hidden CRS conversion."""
    matrix: tuple[tuple[float,float,float],...]
    translation: Vec3
    def __post_init__(self):
        if len(self.matrix)!=3 or any(len(r)!=3 for r in self.matrix): raise ValueError("matrix must be 3x3")
        if not all(isfinite(v) for row in self.matrix for v in row): raise ValueError("non-finite matrix")
    def apply(self,p):
        m=self.matrix
        return Vec3(*(sum(m[i][j]*tuple(p)[j] for j in range(3))+tuple(self.translation)[i] for i in range(3)))

def polyline_length(points: Sequence[Vec3], closed=False):
    if len(points)<2: return 0.0
    total=sum(a.distance(b) for a,b in zip(points,points[1:]))
    return total+(points[-1].distance(points[0]) if closed else 0.0)

def mesh_topology(vertices: Sequence[Vec3], faces: Sequence[tuple[int,int,int]]):
    """Reports manifold edge incidence; does not claim solid validity or perform booleans."""
    if not vertices or not faces: raise ValueError("mesh requires vertices and faces")
    edges={}
    for f in faces:
        if len(set(f))!=3 or any(i<0 or i>=len(vertices) for i in f): raise ValueError("invalid face indices")
        if Triangle(*(vertices[i] for i in f)).area()<=1e-12: raise ValueError("degenerate face")
        for a,b in ((f[0],f[1]),(f[1],f[2]),(f[2],f[0])):
            e=tuple(sorted((a,b))); edges[e]=edges.get(e,0)+1
    counts={}
    for n in edges.values(): counts[n]=counts.get(n,0)+1
    return {"vertices":len(vertices),"faces":len(faces),"edges":len(edges),
            "boundary_edges":sum(n==1 for n in edges.values()),
            "nonmanifold_edges":sum(n>2 for n in edges.values()),
            "closed_two_manifold":all(n==2 for n in edges.values())}
