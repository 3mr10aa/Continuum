from __future__ import annotations
from .base import BaseEngine
from ..core.contracts import *
from .terrain_model import TerrainSurface

class TerrainEngine(BaseEngine):
    """Validates a surveyed terrain TIN; it does not invent survey or geodetic control."""
    name='terrain'; disciplines=(Discipline.CIVIL,Discipline.GEOTECHNICAL)
    def run(self,elements,context):
        selected=[e for e in elements if e.kind in ('terrain_surface','tin_surface')]
        findings=[]; surfaces=0; triangles=0
        for e in selected:
            surface=e.properties.get('surface')
            if not isinstance(surface,TerrainSurface):
                findings.append(Finding('TERRAIN_SURFACE_OBJECT_MISSING','error','Terrain element requires a validated TerrainSurface object.',(e.id,)))
                continue
            expected_frame=context.reference_frame_id
            expected_crs=context.options.get('horizontal_crs')
            expected_vertical=context.options.get('vertical_datum')
            if expected_frame and surface.reference_frame_id and surface.reference_frame_id != expected_frame:
                findings.append(Finding('TERRAIN_REFERENCE_FRAME_MISMATCH','error','Terrain reference frame ID does not match the project.',(e.id,)))
                continue
            if expected_crs and surface.horizontal_crs != expected_crs:
                findings.append(Finding('TERRAIN_CRS_MISMATCH','error','Terrain horizontal CRS differs from the project CRS.',(e.id,),
                                        {'surface_crs':surface.horizontal_crs,'project_crs':expected_crs}))
                continue
            if expected_vertical and surface.vertical_datum != expected_vertical:
                findings.append(Finding('TERRAIN_VERTICAL_DATUM_MISMATCH','error','Terrain vertical datum differs from the project datum.',(e.id,),
                                        {'surface_datum':surface.vertical_datum,'project_datum':expected_vertical}))
                continue
            topology=surface.topology_report()
            if topology['nonmanifold_edges']:
                findings.append(Finding('TIN_NONMANIFOLD_EDGE','error','Terrain TIN contains edges shared by more than two triangles.',(e.id,),{'edges':topology['nonmanifold_edges']}))
            if topology['duplicate_triangles']:
                findings.append(Finding('TIN_DUPLICATE_TRIANGLE','error','Terrain TIN contains duplicate triangles.',(e.id,)))
            if topology['orphan_vertex_indices']:
                findings.append(Finding('TIN_ORPHAN_SURVEY_POINTS','review','Some survey points are not used by any triangle.',(e.id,),{'indices':topology['orphan_vertex_indices']}))
            if topology['mixed_triangle_orientation']:
                findings.append(Finding('TIN_MIXED_ORIENTATION','review','Triangle winding is inconsistent; normals are not trusted.',(e.id,)))
            if topology.get('breakline_edges_missing'):
                findings.append(Finding('TIN_BREAKLINE_NOT_PRESERVED','error','A declared breakline is absent from the TIN topology.',(e.id,)))
            surfaces+=1; triangles+=len(surface.triangles)
        return self.result(findings,selected,{'surfaces_validated':surfaces,'triangles_validated':triangles,
                                               'triangulation_performed':False,'survey_adjustment_performed':False,
                                               'breakline_edges_validated':sum(len(e.properties['surface'].breaklines) for e in selected if isinstance(e.properties.get('surface'),TerrainSurface)),
                                               'earthwork_computed':False})
