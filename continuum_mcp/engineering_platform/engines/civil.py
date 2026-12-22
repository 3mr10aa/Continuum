from .base import BaseEngine
from ..core.contracts import *
class CivilEngine(BaseEngine):
    name='civil'; disciplines=(Discipline.CIVIL,Discipline.GEOTECHNICAL)
    def run(self,elements,context):
        selected=[e for e in elements if e.discipline in self.disciplines]; findings=[]
        for e in selected:
            if e.kind in ('terrain_surface','tin_surface'):
                if len(e.geometry.points)<3 if e.geometry else True: findings.append(Finding('SURFACE_INSUFFICIENT_POINTS','error','Terrain surface requires at least three points.',(e.id,)))
            if e.kind in ('road_alignment','pipe_network') and not e.properties.get('coordinate_reference_system'):
                findings.append(Finding('CRS_MISSING','review',f'{e.kind} has no declared coordinate reference system.',(e.id,)))
        return self.result(findings,selected,{'civil_elements':len(selected),'surface_triangulation_performed':False,'survey_adjustment_performed':False})
