from .base import BaseEngine
from ..core.contracts import *
from ..stages.mep import analyze_segment_clearances, calculate_pipe_headloss
class MEPEngine(BaseEngine):
    name='mep'; disciplines=(Discipline.MECHANICAL,Discipline.ELECTRICAL,Discipline.PLUMBING,Discipline.FIRE)
    def run(self,elements,context):
        selected=[e for e in elements if e.discipline in self.disciplines]; findings=[]
        adjacency={}
        declared_nodes=set(context.options.get('mep_node_ids',()))
        for e in selected:
            src=e.properties.get('from_node'); dst=e.properties.get('to_node')
            if e.kind in ('duct','pipe','cable','cable_tray','sprinkler_branch'):
                if not src or not dst: findings.append(Finding('NETWORK_ENDPOINT_MISSING','review',f'{e.kind} lacks explicit connectivity endpoints.',(e.id,)))
                elif src==dst: findings.append(Finding('SELF_LOOP','warning',f'{e.kind} connects a node to itself.',(e.id,)))
                else:
                    adjacency.setdefault(src,set()).add(dst); adjacency.setdefault(dst,set()).add(src)
                    if declared_nodes and (src not in declared_nodes or dst not in declared_nodes):
                        findings.append(Finding('NETWORK_NODE_REFERENCE_INVALID','error',f'{e.kind} references an undeclared network node.',(e.id,),{'from_node':src,'to_node':dst}))
            if e.properties.get('system_id') is None: findings.append(Finding('SYSTEM_ID_MISSING','review',f'{e.kind} has no system identifier.',(e.id,)))
        unseen=set(adjacency); components=0
        while unseen:
            components+=1; stack=[unseen.pop()]
            while stack:
                node=stack.pop()
                for nxt in adjacency.get(node,()):
                    if nxt in unseen: unseen.remove(nxt); stack.append(nxt)
        metrics={'mep_elements':len(selected),'network_nodes':len(adjacency),'network_components':components,
                 'hydraulic_calculation':False,'electrical_load_calculation':False,'clash_detection':False}
        segments=context.options.get('mep_clearance_segments',())
        if segments:
            try:
                results=analyze_segment_clearances(segments,context.options.get('mep_required_clearance',0.0),
                                                   include_same_discipline=bool(context.options.get('mep_include_same_discipline',False)))
                metrics.update({'geometric_clearance_checked':True,'clearance_findings':results,
                                'clearance_pairs_checked':len(segments)*(len(segments)-1)//2})
                for issue in results:
                    findings.append(Finding('MEP_CLEARANCE_DEFICIT','review',
                        f'{issue.first_id} to {issue.second_id} has {issue.available_clearance:g} available clearance; {issue.required_clearance:g} required.',
                        (issue.first_id,issue.second_id),{'deficit':issue.deficit,'centreline_distance':issue.centreline_distance}))
            except (TypeError,ValueError) as exc:
                findings.append(Finding('MEP_CLEARANCE_ANALYSIS_FAILED','error',str(exc)))
        pipe_cases=context.options.get('mep_pipe_calculations',())
        if pipe_cases:
            calculated=[]
            for case in pipe_cases:
                try:
                    calculated.append({'id':case['id'],'result':calculate_pipe_headloss(
                        case['flow_m3_s'],case['diameter_m'],case['length_m'],case.get('roughness_m',0.0),
                        case.get('density_kg_m3',998.2),case.get('dynamic_viscosity_pa_s',0.001002),
                        case.get('minor_loss_coefficient',0.0))})
                except (KeyError,TypeError,ValueError) as exc:
                    findings.append(Finding('PIPE_HEADLOSS_INPUT_INVALID','error',f'Pipe calculation rejected: {exc}',(str(case.get('id','')),)))
            metrics['pipe_headloss_results']=calculated
            metrics['hydraulic_calculation']=bool(calculated) and len(calculated)==len(pipe_cases)
            metrics['hydraulic_scope']='single_pipe_Darcy_Weisbach_not_network_solver'
        return self.result(findings,selected,metrics)
