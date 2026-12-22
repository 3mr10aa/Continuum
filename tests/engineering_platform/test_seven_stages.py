from datetime import datetime, timezone
import pytest
from continuum_mcp.engineering_platform.stages import *
from continuum_mcp.engineering_platform.stages.bim import exchange_gate

def test_architecture_space_area_and_adjacency():
    a=Space('A',((0,0),(4,0),(4,3),(0,3)),'L1')
    b=Space('B',((4,0),(8,0),(8,3),(4,3)),'L1')
    r=analyze_spaces([a,b])
    assert r.metrics['A'].area==12
    assert r.adjacency==(('A','B'),)

def test_architecture_rejects_bowtie():
    r=analyze_spaces([Space('X',((0,0),(2,2),(0,2),(2,0)),'L')])
    assert 'X' not in r.metrics and r.warnings

def test_architecture_does_not_connect_different_levels():
    a=Space('A',((0,0),(1,0),(1,1),(0,1)),'L1')
    b=Space('B',((1,0),(2,0),(2,1),(1,1)),'L2')
    assert analyze_spaces([a,b]).adjacency==()

def test_structural_frame_component_and_support():
    r=analyze_frame([Member('b1','n1','n2'),Member('b2','n2','n3')],supports=['n1'])
    assert r.connected_components==( ('n1','n2','n3'), )
    assert not r.unsupported_components

def test_structural_unsupported_component():
    r=analyze_frame([Member('b','a','b')])
    assert r.unsupported_components==( ('a','b'), )

def test_structural_duplicate_member():
    r=analyze_frame([Member('b1','a','b'),Member('b2','b','a')])
    assert r.duplicate_members==('b2',)

def test_mep_network_components_and_dangling():
    r=analyze_network([NetworkEdge('p1','a','b','CHW','mechanical'),NetworkEdge('p2','b','c','CHW','mechanical')],declared_nodes=['a','b'])
    assert r.components==( ('a','b','c'), ) and r.dangling_nodes==('p2',)

def test_mep_aabb_cross_discipline_clash():
    a=AABB('duct',(0,0,0),(2,2,2),'mechanical')
    b=AABB('beam',(1,1,1),(3,3,3),'structure')
    assert analyze_network([],boxes=[a,b]).clashes==( ('beam','duct'), )

def test_survey_crs_and_accuracy():
    p=ControlPoint('P1',0,0,0,'EPSG:32636',0.02,0.03)
    assert validate_control_network([p],'EPSG:32636',0.01)==('P1: horizontal accuracy absent or outside tolerance',)

def test_alignment_chainage():
    assert alignment_chainages([(0,0),(3,4),(6,8)])==(0,5,10)

def test_alignment_zero_leg_rejected():
    with pytest.raises(ValueError): alignment_chainages([(0,0),(0,0)])

def test_bim_required_and_allowed_values():
    req=[Requirement('Fire rating','fire_rating'),Requirement('Status','status',allowed_values=('new','existing'))]
    f=validate_requirements([{'id':'W1','properties':{'status':'unknown'}}],req)
    assert {x.code for x in f}=={'REQUIRED_PROPERTY_MISSING','VALUE_OUTSIDE_ALLOWED_SET'}

def test_bim_exchange_fails_closed():
    with pytest.raises(NotImplementedError): exchange_gate('IFC4.3','export',{'IFC4.3':{'operations':['validate']}})

def test_cpm_critical_path():
    r=cpm([Activity('A',3),Activity('B',2,('A',)),Activity('C',5,('A',)),Activity('D',1,('B','C'))])
    assert r.early_finish['D']==9
    assert r.critical_path==('A','C','D')

def test_cpm_cycle_rejected():
    with pytest.raises(ValueError): cpm([Activity('A',1,('B',)),Activity('B',1,('A',))])

def test_quantity_dimension_and_negative_rejection():
    assert measured_quantity(2,3,4)['value']==24
    with pytest.raises(ValueError): measured_quantity(-2,3)

def test_digital_twin_telemetry_quality_and_duplicate():
    ts=datetime(2026,1,1,tzinfo=timezone.utc)
    p=TelemetryPoint('AHU-1','supply_temp',18,'degC',ts)
    assert validate_telemetry([p,p],['AHU-1'],['supply_temp'])==(('AHU-1','DUPLICATE_TELEMETRY_SAMPLE'),)

def test_lifecycle_requires_evidence():
    with pytest.raises(ValueError): lifecycle_transition('installed','commissioned')
    assert lifecycle_transition('installed','commissioned',['commissioning-report'])['to']=='commissioned'

def test_mep_mixed_system_junction_detected():
    edges=[NetworkEdge('e1','n1','n2','CHW','mechanical'),NetworkEdge('e2','n2','n3','CW','plumbing')]
    r=analyze_network(edges)
    assert r.mixed_system_edges==('e1','e2')

def test_mep_invalid_bounding_box_rejected():
    with pytest.raises(ValueError):
        analyze_network([],boxes=[AABB('bad',(2,0,0),(1,1,1),'mechanical')])

def test_survey_nonfinite_coordinate_flagged():
    p=ControlPoint('P',float('nan'),0,0,'EPSG:1')
    assert 'P: non-finite coordinate' in validate_control_network([p],'EPSG:1')

def test_stage_engines_registered_and_callable():
    from continuum_mcp.engineering_platform import default_registry, EngineContext, UnitContext
    registry=default_registry()
    assert {'survey_intelligence','bim_requirements','digital_twin_intelligence'} <= set(registry.names())
    ctx=EngineContext('p',UnitContext.declared('m'),options={'horizontal_crs':'EPSG:32636'})
    result=registry.run('survey_intelligence',[],ctx)
    assert result.metrics['control_points_checked']==0
