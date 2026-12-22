"""Registry adapters for survey, BIM requirements and digital-twin workflows."""
from .engines.base import BaseEngine
from .core.contracts import Finding
from .stages.survey import validate_control_network
from .stages.survey_adjustment import adjust_distance_network
from .stages.bim import Requirement, validate_requirements
from .stages.digital_twin import validate_telemetry

class SurveyIntelligenceEngine(BaseEngine):
    name='survey_intelligence'
    def run(self,elements,context):
        points=context.options.get('survey_control_points',())
        expected=context.options.get('horizontal_crs')
        findings=[]
        if points and not expected:
            findings.append(Finding('SURVEY_EXPECTED_CRS_MISSING','error','Survey controls exist but project horizontal CRS is not declared.'))
        elif points:
            for msg in validate_control_network(points,expected,context.options.get('max_horizontal_accuracy')):
                findings.append(Finding('SURVEY_CONTROL_VALIDATION','review',msg))
        metrics={'control_points_checked':len(points),'adjustment_performed':False,'scope':'control_quality_not_network_adjustment'}
        adjustment=context.options.get('survey_adjustment')
        if adjustment is not None:
            try:
                result=adjust_distance_network(adjustment['initial_coordinates'],adjustment['fixed_coordinates'],
                    adjustment['distance_observations'],adjustment.get('coordinate_observations',()),
                    max_iterations=adjustment.get('max_iterations',30),
                    coordinate_tolerance=adjustment.get('coordinate_tolerance',1e-9))
                metrics.update({'adjustment_performed':True,'adjustment_result':result,
                                'scope':'weighted_2d_distance_and_coordinate_adjustment'})
                if result.max_standardized_residual > adjustment.get('max_standardized_residual',4.0):
                    findings.append(Finding('SURVEY_LARGE_STANDARDIZED_RESIDUAL','review',
                        'An observation residual exceeds the configured standardized-residual review threshold.',
                        (),{'maximum_standardized_residual':result.max_standardized_residual}))
            except (KeyError,TypeError,ValueError,RuntimeError) as exc:
                findings.append(Finding('SURVEY_ADJUSTMENT_FAILED','error',f'Least-squares adjustment rejected: {exc}'))
        return self.result(findings,metrics=metrics)

class BIMRequirementsEngine(BaseEngine):
    name='bim_requirements'
    def run(self,elements,context):
        requirements=context.options.get('bim_requirements',())
        payload=[{'id':e.id,'properties':e.properties} for e in elements]
        findings=[]
        for f in validate_requirements(payload,requirements):
            findings.append(Finding(f.code.lower(), 'review', f'{f.requirement}: {f.code}', (f.element_id,), {'actual':f.actual}))
        metrics={'elements_checked':len(payload),'requirements_checked':len(requirements),
                 'official_ids_schema_validation':False,'ifc_exchange_performed':False,
                 'bcf_exchange_performed':False,'cobie_export_performed':False}
        ifc_path=context.options.get('ifc_path')
        ids_path=context.options.get('ids_path')
        if ifc_path:
            try:
                from .adapters.ifc import IfcOpenShellAdapter
                adapter=IfcOpenShellAdapter()
                model=adapter.open(ifc_path,require_ifc43=True)
                snapshots=adapter.snapshot(model)
                output_path=context.options.get('ifc_roundtrip_output')
                if output_path:
                    roundtrip=adapter.write_and_audit_round_trip(model,output_path)
                    metrics['ifc_round_trip']=roundtrip['report']
                    if not roundtrip['report'].passed:
                        findings.append(Finding('IFC_ROUNDTRIP_LOSS','error','IFC write/read round-trip lost or changed normalized element data.'))
                else:
                    validation=adapter.validate_schema(ifc_path,express_rules=True)
                    metrics['ifc_schema_validation']=validation
                    if not validation['passed']:
                        findings.append(Finding('IFC_SCHEMA_VALIDATION_FAILED','error','IfcOpenShell schema/EXPRESS validation failed.',(),{'stderr':validation['stderr'][-2000:]}))
                metrics.update({'ifc_exchange_performed':True,'ifc_schema':getattr(model,'schema',None),
                                'ifc_products_snapshotted':len(snapshots)})
            except (RuntimeError,ValueError,FileNotFoundError) as exc:
                findings.append(Finding('IFC_ADAPTER_FAILED','error',str(exc)))
        if ids_path:
            if not ifc_path:
                findings.append(Finding('IDS_IFC_MODEL_MISSING','error','Official IDS checking requires an IFC model path.'))
            else:
                try:
                    from .adapters.ids import validate_ids_file
                    result=validate_ids_file(ids_path,ifc_path,output_path=context.options.get('ids_report_path'))
                    metrics.update({'official_ids_schema_validation':True,'ids_validation_result':result})
                    if not result['passed']:
                        findings.append(Finding('IDS_REQUIREMENTS_FAILED','review','IfcTester reports IDS requirements that did not pass.'))
                except (RuntimeError,ValueError,FileNotFoundError) as exc:
                    findings.append(Finding('IDS_VALIDATION_UNAVAILABLE','error',str(exc)))
        bcf_import=context.options.get('bcf_import_path')
        bcf_export=context.options.get('bcf_export')
        if bcf_import or bcf_export:
            try:
                from .adapters.bcf import BcfXmlAdapter
                adapter=BcfXmlAdapter()
                if bcf_import:
                    metrics['bcf_import']=adapter.read_issue_package(bcf_import)
                if bcf_export:
                    metrics['bcf_export']=adapter.create_issue_package(
                        bcf_export['output_path'],bcf_export['project_name'],bcf_export['topics'])
                metrics['bcf_exchange_performed']=True
            except (RuntimeError,ValueError,FileNotFoundError,AttributeError) as exc:
                findings.append(Finding('BCF_EXCHANGE_FAILED','error',str(exc)))
        cobie_export=context.options.get('cobie_export')
        if cobie_export:
            try:
                from .adapters.cobie import export_cobie_workbook
                metrics['cobie_export']=export_cobie_workbook(
                    cobie_export['ifc_path'],cobie_export['output_path'],preset=cobie_export.get('preset','cobie24'))
                metrics['cobie_export_performed']=True
            except (RuntimeError,ValueError,FileNotFoundError,KeyError) as exc:
                findings.append(Finding('COBIE_EXPORT_FAILED','error',str(exc)))
        return self.result(findings,metrics=metrics)

class DigitalTwinIntelligenceEngine(BaseEngine):
    name='digital_twin_intelligence'
    def run(self,elements,context):
        points=context.options.get('telemetry_points',())
        assets=[e.properties.get('asset_tag') for e in elements if e.properties.get('asset_tag')]
        findings=[]
        if len(set(assets)) != len(assets):
            findings.append(Finding('duplicate_asset_tag','error','Asset tags must be unique across the project.'))
        for asset_id,code in validate_telemetry(points,assets,context.options.get('allowed_telemetry_metrics')):
            findings.append(Finding(code.lower(),'review',code,(),{'asset_id':asset_id}))
        metrics={'assets_registered':len(assets),'telemetry_samples_checked':len(points),'live_connector_active':False,
                 'durable_event_store_active':False}
        store_path=context.options.get('telemetry_event_store_path')
        event_batch=context.options.get('telemetry_event_batch',())
        if store_path is not None:
            try:
                from .stages.digital_twin_stream import TelemetryEventStore
                store=TelemetryEventStore(store_path)
                ingested=store.ingest(event_batch,known_assets=assets,
                    allowed_metrics=context.options.get('allowed_telemetry_metrics'))
                metrics.update({'durable_event_store_active':True,'telemetry_ingest':ingested,
                                'stored_event_count':store.count()})
            except (ValueError,RuntimeError,TypeError) as exc:
                findings.append(Finding('TELEMETRY_INGEST_FAILED','error',str(exc)))
        return self.result(findings,metrics=metrics)
