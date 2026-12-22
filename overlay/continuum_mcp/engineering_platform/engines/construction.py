from datetime import date
from .base import BaseEngine
from ..core.contracts import *
class ConstructionEngine(BaseEngine):
    name='construction'; disciplines=(Discipline.CONSTRUCTION,)
    def run(self,elements,context):
        selected=[e for e in elements if e.discipline==Discipline.CONSTRUCTION]; findings=[]
        for e in selected:
            if e.kind in ('quantity','cost_item') and e.properties.get('quantity') is None: findings.append(Finding('QUANTITY_MISSING','review','Quantity/cost item has no measured quantity.',(e.id,)))
            if e.kind=='cost_item' and e.properties.get('currency') is None: findings.append(Finding('CURRENCY_MISSING','review','Cost item has no declared currency.',(e.id,)))
            if e.kind=='schedule_activity' and (not e.properties.get('start') or not e.properties.get('finish')): findings.append(Finding('SCHEDULE_DATES_MISSING','review','Schedule activity lacks start/finish.',(e.id,)))
        metrics={'construction_elements':len(selected),'cost_estimate_performed':False,'schedule_network_calculated':False,
                 'bim_quantity_takeoff_performed':False,'quantity_records':0}
        quantity_rules=context.options.get('quantity_rules',())
        if quantity_rules:
            from ..stages.quantity_takeoff import extract_bim_quantities
            payload=[]
            for e in elements:
                payload.append({'id':e.id,'kind':e.kind,'properties':e.properties,
                    'evidence_ids':[ev.source_id for ev in e.evidence],
                    'axis_points':([(p.x,p.y,p.z) for p in e.geometry.points] if e.geometry else None)})
            records,qfindings=extract_bim_quantities(payload,quantity_rules)
            metrics.update({'bim_quantity_takeoff_performed':True,'quantity_records':len(records),
                            'quantity_records_data':records})
            for finding in qfindings:
                findings.append(Finding(finding['code'],'review',finding['detail'],
                                         (finding['element_id'],),{'rule_id':finding['rule_id']}))
        activities=context.options.get('schedule_activities',())
        start_value=context.options.get('schedule_project_start')
        calendar=context.options.get('work_calendar')
        if activities:
            try:
                from ..stages.calendar_schedule import WorkCalendar,cpm_on_calendar
                if isinstance(start_value,str): start_value=date.fromisoformat(start_value)
                if not isinstance(start_value,date): raise ValueError('schedule_project_start must be an ISO date or date object')
                calendar=calendar or WorkCalendar()
                schedule=cpm_on_calendar(activities,start_value,calendar)
                metrics.update({'schedule_network_calculated':True,'schedule_result':schedule,
                                'critical_path':schedule.critical_path,'project_finish':schedule.project_finish.isoformat(),
                                'calendar_id':schedule.calendar_id})
            except (TypeError,ValueError) as exc:
                findings.append(Finding('SCHEDULE_CALCULATION_FAILED','error',str(exc)))
        return self.result(findings,selected,metrics)
