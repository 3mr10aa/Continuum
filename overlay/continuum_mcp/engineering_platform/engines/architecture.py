"""Conservative architectural primitives: closed-loop checks and room candidates.
No wall/opening is invented from a drawing without explicit evidence."""
from __future__ import annotations
from collections import defaultdict
import math
from .base import BaseEngine
from ..core.contracts import *

def polygon_area(points):
    if len(points)<3: return 0.0
    return abs(sum(points[i].x*points[(i+1)%len(points)].y-points[(i+1)%len(points)].x*points[i].y for i in range(len(points)))/2)

def point_in_polygon(point, points):
    inside=False
    for i,a in enumerate(points):
        b=points[(i+1)%len(points)]
        if (a.y>point.y)!=(b.y>point.y) and point.x < a.x+(point.y-a.y)*(b.x-a.x)/(b.y-a.y):
            inside=not inside
    return inside

def _orient(a,b,c):
    return (b.x-a.x)*(c.y-a.y)-(b.y-a.y)*(c.x-a.x)

def _segments_intersect(a,b,c,d,eps=1e-9):
    o1,o2,o3,o4=_orient(a,b,c),_orient(a,b,d),_orient(c,d,a),_orient(c,d,b)
    if ((o1>eps and o2 < -eps) or (o1 < -eps and o2>eps)) and ((o3>eps and o4 < -eps) or (o3 < -eps and o4>eps)):
        return True
    def on(p,q,r):
        return min(p.x,r.x)-eps<=q.x<=max(p.x,r.x)+eps and min(p.y,r.y)-eps<=q.y<=max(p.y,r.y)+eps
    return ((abs(o1)<=eps and on(a,c,b)) or (abs(o2)<=eps and on(a,d,b)) or
            (abs(o3)<=eps and on(c,a,d)) or (abs(o4)<=eps and on(c,b,d)))

def polygon_self_intersects(points):
    n=len(points)
    for i in range(n):
        a,b=points[i],points[(i+1)%n]
        for j in range(i+1,n):
            if j==i or j==(i+1)%n or (j+1)%n==i: continue
            c,d=points[j],points[(j+1)%n]
            if _segments_intersect(a,b,c,d): return True
    return False

class ArchitecturalEngine(BaseEngine):
    name='architecture'; disciplines=(Discipline.ARCHITECTURE,)
    def run(self,elements,context):
        findings=[]; rooms=[]; metrics=defaultdict(int)
        if context.units.to_mm is None:
            findings.append(Finding('UNIT_UNRESOLVED','error','Architectural metric calculations require declared or calibrated length units.'))
            return self.result(findings,metrics={'input_elements':len(elements)})
        scale=context.units.to_mm
        selected=[e for e in elements if e.discipline == Discipline.ARCHITECTURE]
        by_id={e.id:e for e in selected}
        for e in selected:
            metrics[e.kind]+=1
            if e.kind in ('door','window','opening'):
                host_id=e.properties.get('host_wall_id')
                if not host_id:
                    findings.append(Finding('OPENING_HOST_UNRESOLVED','review','Opening has no explicit host wall association.',(e.id,)))
                elif host_id not in by_id or by_id[host_id].kind!='wall':
                    findings.append(Finding('OPENING_HOST_INVALID','error','Opening references a missing or non-wall host element.',(e.id,host_id)))
                else:
                    width=e.properties.get('width_mm')
                    station=e.properties.get('station_mm')
                    host=by_id[host_id]
                    if not isinstance(width,(int,float)) or not math.isfinite(width) or width<=0:
                        findings.append(Finding('OPENING_WIDTH_INVALID','error','Opening width must be an explicit positive millimetre value.',(e.id,)))
                    if station is not None and (not isinstance(station,(int,float)) or not math.isfinite(station) or station<0):
                        findings.append(Finding('OPENING_STATION_INVALID','error','Opening station must be a finite non-negative distance.',(e.id,)))
                    if station is not None and isinstance(width,(int,float)) and width>0 and host.geometry and len(host.geometry.points)>=2:
                        points=host.geometry.points
                        host_length=sum(math.hypot(points[i+1].x-points[i].x,points[i+1].y-points[i].y) for i in range(len(points)-1))
                        if station-width/2 < -1e-6 or station+width/2 > host_length+1e-6:
                            findings.append(Finding('OPENING_OUTSIDE_HOST','error','Opening extends beyond the host wall axis.',(e.id,host_id),{'host_length_mm':host_length,'station_mm':station,'width_mm':width}))
                    sill=e.properties.get('sill_mm',0)
                    head=e.properties.get('head_mm')
                    if head is not None and (not isinstance(head,(int,float)) or not math.isfinite(head) or head<=sill):
                        findings.append(Finding('OPENING_VERTICAL_EXTENT_INVALID','error','Opening head must be above its sill.',(e.id,)))
            if e.kind == 'wall':
                thickness=e.properties.get('thickness_mm')
                if thickness is not None and (not isinstance(thickness,(int,float)) or not math.isfinite(thickness) or thickness<=0):
                    findings.append(Finding('WALL_THICKNESS_INVALID','error','Wall thickness must be a positive millimetre value.',(e.id,)))
            if e.kind in ('room_boundary','space_boundary','closed_polyline'):
                if not e.geometry or not e.geometry.closed or len(e.geometry.points)<3:
                    findings.append(Finding('BOUNDARY_NOT_CLOSED','review',f'Boundary {e.id} is not a validated closed loop.',(e.id,)))
                    continue
                if polygon_self_intersects(e.geometry.points):
                    findings.append(Finding('BOUNDARY_SELF_INTERSECTION','error',f'Boundary {e.id} self-intersects; area is not trusted.',(e.id,)))
                    continue
                gross_area=polygon_area(e.geometry.points)
                holes=e.geometry.raw.get('holes',()) if e.geometry.raw else ()
                hole_area=0.0
                for ring in holes:
                    if len(ring)<3:
                        findings.append(Finding('ROOM_HOLE_INVALID','error','Room boundary contains an invalid hole ring.',(e.id,)))
                        hole_area=None; break
                    converted=[Point3(float(p[0]),float(p[1])) for p in ring]
                    if not all(point_in_polygon(p,e.geometry.points) for p in converted):
                        findings.append(Finding('ROOM_HOLE_OUTSIDE','error','Room hole is not inside its outer boundary.',(e.id,)))
                        hole_area=None; break
                    if polygon_self_intersects(converted):
                        findings.append(Finding('ROOM_HOLE_SELF_INTERSECTION','error','Room hole self-intersects.',(e.id,)))
                        hole_area=None; break
                    if any(point_in_polygon(converted[0],other) or point_in_polygon(other[0],converted)
                           for other in [ [Point3(float(q[0]),float(q[1])) for q in h] for h in holes if h is not ring and len(h)>=3 ]):
                        findings.append(Finding('ROOM_HOLES_OVERLAP','error','Room interior holes overlap or nest ambiguously.',(e.id,)))
                        hole_area=None; break
                    hole_area+=polygon_area(converted)
                if hole_area is None: continue
                net_area=gross_area-hole_area
                if net_area<=0:
                    findings.append(Finding('ROOM_NET_AREA_INVALID','error','Room holes consume or exceed the outer boundary area.',(e.id,)))
                    continue
                area_mm2=net_area*scale*scale
                if area_mm2 <= 1:
                    findings.append(Finding('AREA_TOO_SMALL','review',f'Boundary {e.id} has negligible area.',(e.id,),{'area_mm2':area_mm2}))
                    continue
                room=EngineeringElement(stable_id('room',context.project_id,e.id),Discipline.ARCHITECTURE,'room_candidate',e.geometry,{'area_mm2':area_mm2,'gross_area_mm2':gross_area*scale*scale,'hole_area_mm2':hole_area*scale*scale,'source_boundary_id':e.id,'name':e.properties.get('name')},list(e.evidence),Confidence.DERIVED)
                rooms.append(room)
        metrics['room_candidates']=len(rooms)
        metrics['area_method']='shoelace_2d_on_declared_units'
        if not rooms: findings.append(Finding('NO_ROOM_CANDIDATES','review','No validated closed architectural boundaries were supplied.'))
        return self.result(findings,rooms,dict(metrics))
