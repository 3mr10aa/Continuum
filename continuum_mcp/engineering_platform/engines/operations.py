from .base import BaseEngine
from ..core.contracts import *
class OperationsEngine(BaseEngine):
    name='operations'; disciplines=(Discipline.OPERATIONS,)
    def run(self,elements,context):
        selected=[e for e in elements if e.discipline==Discipline.OPERATIONS]; findings=[]
        for e in selected:
            if not e.properties.get('asset_tag'): findings.append(Finding('ASSET_TAG_MISSING','review','Operational asset lacks a unique asset tag.',(e.id,)))
            if e.properties.get('commissioned') and not e.properties.get('commissioning_evidence'): findings.append(Finding('COMMISSIONING_EVIDENCE_MISSING','error','Asset is marked commissioned without evidence.',(e.id,)))
        return self.result(findings,selected,{'assets':len(selected),'live_telemetry_connected':False})
