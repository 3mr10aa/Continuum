from .base import BaseEngine
from ..core.contracts import *
from ..ground import GeotechnicalBorehole

class GeotechnicalEngine(BaseEngine):
    name='geotechnical'; disciplines=(Discipline.GEOTECHNICAL,)
    def run(self,elements,context):
        selected=[e for e in elements if e.discipline==Discipline.GEOTECHNICAL]
        findings=[]; boreholes=0; gaps=0
        for e in selected:
            bh=e.properties.get('borehole')
            if e.kind!='borehole' or not isinstance(bh,GeotechnicalBorehole):
                findings.append(Finding('BOREHOLE_DATA_MISSING','error','Geotechnical borehole element requires validated borehole observations.',(e.id,)))
                continue
            boreholes+=1; gaps+=len(bh.strata_gaps)
            if context.options.get('horizontal_crs') and bh.horizontal_crs!=context.options['horizontal_crs']:
                findings.append(Finding('BOREHOLE_CRS_MISMATCH','error','Borehole coordinates use a different horizontal CRS.',(e.id,)))
            if context.options.get('vertical_datum') and bh.vertical_datum!=context.options['vertical_datum']:
                findings.append(Finding('BOREHOLE_DATUM_MISMATCH','error','Borehole collar elevation uses a different vertical datum.',(e.id,)))
            if bh.strata_gaps:
                findings.append(Finding('STRATIGRAPHY_GAPS','review','Unclassified depth intervals remain; they are not interpolated.',(e.id,),{'gaps':bh.strata_gaps}))
        return self.result(findings,selected,{'boreholes_validated':boreholes,'unclassified_depth_intervals':gaps,
                                               'bearing_capacity_calculated':False,'settlement_calculated':False,
                                               'liquefaction_assessed':False})
