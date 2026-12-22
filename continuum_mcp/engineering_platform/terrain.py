"""Survey-ground foundation: explicit TIN surfaces, interpolation and earthwork primitives.

This module does not fabricate survey points or assign a CRS/vertical datum. Input Z values
are interpreted in the same declared linear unit as X/Y; outputs are documented in mm.
"""
from __future__ import annotations
from dataclasses import dataclass
from math import atan, atan2, degrees, hypot, isfinite
from typing import Iterable
from .core.units import length_factor_to_mm

@dataclass(frozen=True)
class SurveyVertex:
    x: float
    y: float
    z: float
    point_id: str
    source_ref: str
    def __post_init__(self):
        if not all(isfinite(v) for v in (self.x,self.y,self.z)): raise ValueError("survey coordinates must be finite")
        if not self.point_id or not self.source_ref: raise ValueError("survey point id and source reference are required")

@dataclass(frozen=True)
class SurfaceSample:
    x: float
    y: float
    z: float
    triangle_index: int

@dataclass(frozen=True)
class TerrainSurface:
    id: str
    vertices: tuple[SurveyVertex,...]
    triangles: tuple[tuple[int,int,int],...]
    horizontal_crs: str
    vertical_datum: str
    linear_unit: str
    source_refs: tuple[str,...]
    reference_frame_id: str | None = None
    breaklines: tuple[tuple[int,int], ...] = ()

    def __post_init__(self):
        if not self.id or not self.horizontal_crs or not self.vertical_datum:
            raise ValueError("terrain surface requires id, horizontal CRS and vertical datum")
        length_factor_to_mm(self.linear_unit)
        if len(self.vertices)<3 or not self.triangles: raise ValueError("terrain surface requires vertices and triangles")
        if not self.source_refs: raise ValueError("terrain surface requires survey provenance")
        xy={}
        for v in self.vertices:
            if (v.x,v.y) in xy and abs(xy[(v.x,v.y)]-v.z)>1e-9:
                raise ValueError("conflicting elevations at duplicate XY coordinate")
            xy[(v.x,v.y)]=v.z
        for tri in self.triangles:
            if len(set(tri)) != 3 or any(i<0 or i>=len(self.vertices) for i in tri):
                raise ValueError("triangle has invalid vertex indices")
            a,b,c=(self.vertices[i] for i in tri)
            if abs(self._cross(a,b,c))<1e-12: raise ValueError("degenerate terrain triangle")
        triangle_edges={tuple(sorted(edge)) for tri in self.triangles
                        for edge in ((tri[0],tri[1]),(tri[1],tri[2]),(tri[2],tri[0]))}
        if len(set(tuple(sorted(edge)) for edge in self.breaklines)) != len(self.breaklines):
            raise ValueError("duplicate breakline edges are not allowed")
        for edge in self.breaklines:
            if len(edge)!=2 or edge[0]==edge[1] or any(i<0 or i>=len(self.vertices) for i in edge):
                raise ValueError("breakline has invalid vertex indices")
            if tuple(sorted(edge)) not in triangle_edges:
                raise ValueError("every breakline segment must be an actual TIN edge")

    @staticmethod
    def _cross(a,b,c): return (b.x-a.x)*(c.y-a.y)-(b.y-a.y)*(c.x-a.x)

    def topology_report(self) -> dict:
        edge_use={}; used_vertices=set(); duplicate_triangles=set(); seen_triangles=set(); orientations=[]
        for tri in self.triangles:
            key=tuple(sorted(tri))
            if key in seen_triangles: duplicate_triangles.add(key)
            seen_triangles.add(key)
            used_vertices.update(tri)
            a,b,c=(self.vertices[i] for i in tri)
            orientations.append(self._cross(a,b,c)>0)
            for edge in ((tri[0],tri[1]),(tri[1],tri[2]),(tri[2],tri[0])):
                edge=tuple(sorted(edge)); edge_use[edge]=edge_use.get(edge,0)+1
        nonmanifold=sorted(edge for edge,count in edge_use.items() if count>2)
        boundary=sorted(edge for edge,count in edge_use.items() if count==1)
        return {
            'triangle_count':len(self.triangles),
            'boundary_edge_count':len(boundary),
            'nonmanifold_edges':nonmanifold,
            'duplicate_triangles':sorted(duplicate_triangles),
            'orphan_vertex_indices':sorted(set(range(len(self.vertices)))-used_vertices),
            'mixed_triangle_orientation':bool(orientations and any(orientations) and not all(orientations)),
            'breakline_edge_count':len(self.breaklines),
            'breakline_edges_missing':[],
        }

    def interpolate(self,x: float,y: float,tolerance: float=1e-9) -> SurfaceSample:
        hits=[]
        for ti,tri in enumerate(self.triangles):
            a,b,c=(self.vertices[i] for i in tri)
            den=self._cross(a,b,c)
            u=((b.x-x)*(c.y-y)-(b.y-y)*(c.x-x))/den
            v=((c.x-x)*(a.y-y)-(c.y-y)*(a.x-x))/den
            w=1.0-u-v
            if min(u,v,w)>=-tolerance:
                z=u*a.z+v*b.z+w*c.z
                hits.append((ti,z))
        if not hits: raise ValueError("query point lies outside the triangulated surface")
        zs=[h[1] for h in hits]
        if max(zs)-min(zs)>tolerance*max(1.0,max(abs(z) for z in zs)):
            raise ValueError("surface is discontinuous at the queried shared edge")
        ti,z=hits[0]
        return SurfaceSample(x,y,z,ti)

    def triangle_slope_aspect(self, triangle_index: int) -> dict:
        if triangle_index<0 or triangle_index>=len(self.triangles): raise IndexError(triangle_index)
        tri=self.triangles[triangle_index]
        p1,p2,p3=(self.vertices[i] for i in tri)
        den=self._cross(p1,p2,p3)
        dzdx=((p2.z-p1.z)*(p3.y-p1.y)-(p3.z-p1.z)*(p2.y-p1.y))/den
        dzdy=((p2.x-p1.x)*(p3.z-p1.z)-(p3.x-p1.x)*(p2.z-p1.z))/den
        slope=degrees(atan(hypot(dzdx,dzdy)))
        aspect=(degrees(atan2(-dzdx,-dzdy))+360.0)%360.0 if abs(dzdx)+abs(dzdy)>1e-15 else None
        return {"slope_degrees":slope,"downslope_aspect_degrees":aspect}

    def earthwork_to_plane(self, reference_elevation: float) -> dict:
        """Exact signed fill/cut volume against a horizontal plane, in mm^3.

        Each TIN triangle is clipped by the zero-height contour; triangles crossing the
        reference plane contribute to both cut and fill rather than being classified by
        their mean elevation.
        """
        if not isfinite(reference_elevation): raise ValueError("reference elevation must be finite")
        factor=length_factor_to_mm(self.linear_unit); fill=0.0; cut=0.0

        def clip(poly, keep_positive):
            out=[]
            for i,p in enumerate(poly):
                q=poly[(i+1)%len(poly)]
                pin=p[2]>=0 if keep_positive else p[2]<=0
                qin=q[2]>=0 if keep_positive else q[2]<=0
                if pin: out.append(p)
                if pin != qin:
                    t=p[2]/(p[2]-q[2])
                    out.append((p[0]+t*(q[0]-p[0]),p[1]+t*(q[1]-p[1]),0.0))
            return out

        def integrate(poly):
            if len(poly)<3: return 0.0
            total=0.0; p0=poly[0]
            for i in range(1,len(poly)-1):
                p1,p2=poly[i],poly[i+1]
                area=abs((p1[0]-p0[0])*(p2[1]-p0[1])-(p1[1]-p0[1])*(p2[0]-p0[0]))/2
                total+=area*(p0[2]+p1[2]+p2[2])/3.0
            return total

        for tri in self.triangles:
            a,b,c=(self.vertices[i] for i in tri)
            poly=[(a.x,a.y,a.z-reference_elevation),(b.x,b.y,b.z-reference_elevation),(c.x,c.y,c.z-reference_elevation)]
            pos=integrate(clip(poly,True)); neg=-integrate(clip(poly,False))
            fill+=max(0.0,pos)*(factor**3); cut+=max(0.0,neg)*(factor**3)
        return {"fill_mm3":fill,"cut_mm3":cut,"net_fill_mm3":fill-cut,
                "reference_elevation":reference_elevation,"linear_unit":self.linear_unit,
                "method":"exact_linear_tin_clipping_at_reference_plane"}


def delaunay_triangulate(vertices: Iterable[SurveyVertex]) -> tuple[tuple[int,int,int],...]:
    """Deterministic Bowyer-Watson Delaunay triangulation for modest survey point sets.

    Production-scale surveys and breaklines require a constrained-TIN adapter. This routine
    rejects duplicate XY points and does not claim breakline-constrained triangulation.
    """
    pts=list(vertices)
    if len(pts)>5000: raise ValueError("pure-Python triangulation is limited to 5000 points; use a validated TIN adapter")
    if len(pts)<3: raise ValueError("at least three survey points are required")
    seen=set()
    for p in pts:
        if (p.x,p.y) in seen: raise ValueError("duplicate XY survey points must be reconciled explicitly")
        seen.add((p.x,p.y))
    xmin=min(p.x for p in pts); xmax=max(p.x for p in pts)
    ymin=min(p.y for p in pts); ymax=max(p.y for p in pts)
    span=max(xmax-xmin,ymax-ymin)
    if span<=0: raise ValueError("survey points are collinear or coincident")
    cx=(xmin+xmax)/2; cy=(ymin+ymax)/2; r=span*32
    work=[(p.x,p.y) for p in pts]+[(cx-2*r,cy-r),(cx+2*r,cy-r),(cx,cy+2*r)]
    n=len(pts); triangles=[(n,n+1,n+2)]
    def orient(t):
        a,b,c=(work[i] for i in t)
        return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
    def in_circle(t,p):
        a,b,c=(work[i] for i in t); px,py=work[p]
        ax,ay=a[0]-px,a[1]-py; bx,by=b[0]-px,b[1]-py; cx_,cy_=c[0]-px,c[1]-py
        det=(ax*ax+ay*ay)*(bx*cy_-by*cx_)-(bx*bx+by*by)*(ax*cy_-ay*cx_)+(cx_*cx_+cy_*cy_)*(ax*by-ay*bx)
        return det>1e-12*max(1.0,span**4)
    for pi in range(n):
        bad=[t for t in triangles if in_circle(t,pi)]
        edges={}
        for t in bad:
            for edge in ((t[0],t[1]),(t[1],t[2]),(t[2],t[0])):
                key=tuple(sorted(edge)); edges[key]=edges.get(key,0)+1
        triangles=[t for t in triangles if t not in bad]
        for a,b in sorted(e for e,count in edges.items() if count==1):
            t=(a,b,pi)
            if orient(t)<0: t=(b,a,pi)
            if abs(orient(t))>1e-12: triangles.append(t)
    result=[]
    for t in triangles:
        if any(i>=n for i in t): continue
        if orient(t)<0: t=(t[0],t[2],t[1])
        result.append(t)
    # Deduplicate by unoriented key while preserving CCW winding.
    unique={tuple(sorted(t)):t for t in result}
    result=[unique[k] for k in sorted(unique)]
    if not result: raise ValueError("triangulation failed; points may be collinear or ill-conditioned")
    return tuple(result)


def _proper_cross_xy(a,b,c,d,eps=1e-10):
    def cross(p,q,r): return (q[0]-p[0])*(r[1]-p[1])-(q[1]-p[1])*(r[0]-p[0])
    o1,o2,o3,o4=cross(a,b,c),cross(a,b,d),cross(c,d,a),cross(c,d,b)
    return ((o1>eps and o2 < -eps) or (o1 < -eps and o2>eps)) and ((o3>eps and o4 < -eps) or (o3 < -eps and o4>eps))


def _normalise_triangle(tri, vertices):
    a,b,c=(vertices[i] for i in tri)
    cross=TerrainSurface._cross(a,b,c)
    if abs(cross)<=1e-12: return None
    return tri if cross>0 else (tri[0],tri[2],tri[1])


def _edge_adjacency(triangles):
    adjacency={}
    for ti,tri in enumerate(triangles):
        for edge in ((tri[0],tri[1]),(tri[1],tri[2]),(tri[2],tri[0])):
            adjacency.setdefault(tuple(sorted(edge)),[]).append(ti)
    return adjacency


def constrained_delaunay_triangulate(vertices: Iterable[SurveyVertex],
                                     breaklines: Iterable[tuple[int,int]]) -> tuple[tuple[int,int,int],...]:
    """Create a constrained Delaunay TIN by recovering non-crossing breakline edges.

    Breakline vertices must be indices in the supplied survey vertex sequence. A
    breakline crossing another breakline in its interior is rejected; points that
    lie on a segment are inserted as intermediate vertices automatically. The
    routine is intended for modest clean survey sets, not massive corridor TINs.
    """
    pts=list(vertices)
    raw=list(breaklines)
    if not raw: return delaunay_triangulate(pts)
    for edge in raw:
        if len(edge)!=2 or edge[0]==edge[1] or any(not isinstance(i,int) or i<0 or i>=len(pts) for i in edge):
            raise ValueError("breakline endpoints must be two valid, distinct vertex indices")
    base=delaunay_triangulate(pts)
    xy=[(p.x,p.y) for p in pts]
    # Expand constraints through any survey vertices lying strictly on a segment.
    atomic=[]
    for a,b in raw:
        ax,ay=xy[a]; bx,by=xy[b]; dx,dy=bx-ax,by-ay; den=dx*dx+dy*dy
        along=[]
        for idx,(px,py) in enumerate(xy):
            if idx in (a,b): continue
            area=dx*(py-ay)-dy*(px-ax)
            t=((px-ax)*dx+(py-ay)*dy)/den
            if abs(area)<=1e-9*max(1.0,den) and 1e-10<t<1.0-1e-10:
                along.append((t,idx))
        chain=[a]+[idx for _,idx in sorted(along)]+[b]
        atomic.extend((chain[i],chain[i+1]) for i in range(len(chain)-1))
    constraints=[]
    for a,b in atomic:
        key=tuple(sorted((a,b)))
        if key not in constraints: constraints.append(key)
    # Crossing constraints are ambiguous for a terrain breakline network.
    for i,(a,b) in enumerate(constraints):
        for c,d in constraints[i+1:]:
            if len({a,b,c,d})<4:
                continue
            if _proper_cross_xy(xy[a],xy[b],xy[c],xy[d]):
                raise ValueError("breakline constraints cross; split/reconcile the survey network explicitly")
    triangles=[_normalise_triangle(t,pts) for t in base]
    triangles=[t for t in triangles if t is not None]
    recovered=[]
    for target_a,target_b in constraints:
        target=tuple(sorted((target_a,target_b)))
        limit=max(100,20*len(triangles)*len(triangles))
        steps=0
        while target not in _edge_adjacency(triangles):
            steps+=1
            if steps>limit:
                raise RuntimeError(f"could not recover breakline edge {target}; use a validated constrained-TIN library")
            adjacency=_edge_adjacency(triangles)
            candidates=[]
            for edge,owners in adjacency.items():
                u,v=edge
                if target_a in edge or target_b in edge or len(owners)!=2:
                    continue
                if _proper_cross_xy(xy[target_a],xy[target_b],xy[u],xy[v]):
                    candidates.append(edge)
            candidates.sort(key=lambda e:((xy[e[0]][0]+xy[e[1]][0])/2-xy[target_a][0])**2+
                                         ((xy[e[0]][1]+xy[e[1]][1])/2-xy[target_a][1])**2)
            flipped=False
            for u,v in candidates:
                t1,t2=(triangles[k] for k in adjacency[(u,v)])
                p=next(i for i in t1 if i not in (u,v))
                q=next(i for i in t2 if i not in (u,v))
                if p==q or tuple(sorted((p,q))) in adjacency:
                    continue
                # The quadrilateral must be convex; old and new diagonals intersect.
                if not _proper_cross_xy(xy[u],xy[v],xy[p],xy[q]):
                    continue
                if any(_proper_cross_xy(xy[p],xy[q],xy[c],xy[d])
                       for c,d in constraints[:constraints.index(target)] if len({p,q,c,d})==4):
                    continue
                nt1=_normalise_triangle((p,q,u),pts)
                nt2=_normalise_triangle((q,p,v),pts)
                if nt1 is None or nt2 is None:
                    continue
                i1,i2=adjacency[(u,v)]
                triangles[i1],triangles[i2]=nt1,nt2
                flipped=True
                break
            if not flipped:
                raise RuntimeError(f"breakline edge {target} cannot be recovered with safe edge flips; use a validated constrained-TIN library")
        recovered.append(target)
    # Every output triangle is CCW and every requested constraint is a mesh edge.
    triangles=tuple(sorted(triangles,key=lambda t:tuple(sorted(t))))
    mesh_edges=_edge_adjacency(triangles)
    missing=[edge for edge in recovered if edge not in mesh_edges]
    if missing:
        raise RuntimeError(f"constrained triangulation lost breakline edges: {missing}")
    return triangles
