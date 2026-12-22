from .base import BaseEngine
from ..core.contracts import *
from ..stages.fem import solve_linear_frame_2d, verify_frame_result

class StructuralEngine(BaseEngine):
    name='structure'; disciplines=(Discipline.STRUCTURE,)
    def run(self,elements,context):
        findings=[]; selected=[e for e in elements if e.discipline==Discipline.STRUCTURE]
        adjacency={}
        for e in selected:
            if e.kind in ('column','beam','slab','wall') and not e.geometry:
                findings.append(Finding('STRUCTURAL_GEOMETRY_MISSING','error',f'{e.kind} has no geometry.',(e.id,)))
            if e.kind in ('beam','column','slab') and e.properties.get('material') is None:
                findings.append(Finding('MATERIAL_UNSPECIFIED','review',f'{e.kind} material is unspecified.',(e.id,)))
            if e.kind in ('beam','brace','truss_member'):
                start=e.properties.get('start_node'); end=e.properties.get('end_node')
                if not start or not end:
                    findings.append(Finding('ANALYTICAL_ENDPOINTS_MISSING','review','Linear structural member lacks explicit analytical endpoints.',(e.id,)))
                elif start==end:
                    findings.append(Finding('ANALYTICAL_SELF_LOOP','error','Structural member begins and ends at the same analytical node.',(e.id,)))
                else:
                    adjacency.setdefault(start,set()).add(end); adjacency.setdefault(end,set()).add(start)
            if e.kind in ('beam','column','slab') and e.properties.get('design_status')=='approved' and not e.approved_by:
                findings.append(Finding('FALSE_APPROVAL','error','Design approval lacks an approver.',(e.id,)))
        metrics={'structural_elements':len(selected),'analytical_nodes':len(adjacency),
            'analytical_edges':sum(len(v) for v in adjacency.values())//2,
            'analysis_performed':False,'solver_scope':'model_qa_only'}
        frame=context.options.get('structural_frame')
        if frame is not None:
            try:
                result=solve_linear_frame_2d(frame['nodes'],frame['members'],frame['supports'],frame.get('loads',()))
                audit=verify_frame_result(frame['nodes'],frame['members'],frame['supports'],frame.get('loads',()),result)
                metrics.update({'analysis_performed':True,'analysis_type':'linear_elastic_2d_frame',
                                'frame_result':result,'independent_equilibrium_audit':audit})
                if not audit['equilibrium_passed']:
                    findings.append(Finding('FEM_EQUILIBRIUM_CHECK_FAILED','error','Independent global force/moment balance failed.'))
            except (KeyError,TypeError,ValueError,RuntimeError) as exc:
                findings.append(Finding('FEM_ANALYSIS_FAILED','error',f'2D frame solver rejected the analytical model: {exc}'))
                metrics['analysis_performed']=False
        metrics['warning']='Linear 2D frame response only; not code design, capacity verification, 3D analysis, or nonlinear analysis.'
        return self.result(findings,selected,metrics)
