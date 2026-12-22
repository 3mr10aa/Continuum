import pytest
from continuum_mcp.engineering_platform import *
from continuum_mcp.engineering_platform.core.contracts import Evidence
from continuum_mcp.engineering_platform.adapters.standards import capability_report

def ctx(to_mm=1.0):
    return EngineContext('project-test',UnitContext('mm',to_mm=to_mm))

def test_registry_has_parallel_domain_engines():
    r=default_registry()
    assert set(r.names())=={'architecture','structure','mep','civil','terrain','geotechnical','construction','operations','survey_intelligence','bim_requirements','digital_twin_intelligence'}

def test_architecture_derives_room_candidate_only_from_closed_loop():
    e=EngineeringElement('b1',Discipline.ARCHITECTURE,'room_boundary',Geometry('polyline',(Point3(0,0),Point3(4000,0),Point3(4000,3000),Point3(0,3000)),True),evidence=[Evidence('drawing1','DXF','A1')])
    result=default_registry().run('architecture',[e],ctx())
    assert len(result.elements)==1
    assert result.elements[0].properties['area_mm2']==12_000_000
    assert result.elements[0].confidence==Confidence.DERIVED
    assert result.elements[0].approved_by is None

def test_architecture_rejects_unknown_units():
    e=EngineeringElement('b1',Discipline.ARCHITECTURE,'room_boundary',Geometry('polyline',(Point3(0,0),Point3(1,0),Point3(1,1)),True))
    result=default_registry().run('architecture',[e],EngineContext('p',UnitContext('unknown',source='unknown')))
    assert result.acceptance==Acceptance.REJECTED
    assert result.findings[0].code=='UNIT_UNRESOLVED'

def test_structural_engine_does_not_claim_design_analysis():
    e=EngineeringElement('c1',Discipline.STRUCTURE,'column',None)
    result=default_registry().run('structure',[e],ctx())
    assert result.acceptance==Acceptance.REJECTED
    assert result.metrics['analysis_performed'] is False

def test_mep_engine_requires_explicit_connectivity():
    e=EngineeringElement('p1',Discipline.PLUMBING,'pipe',None,{'system_id':'CW'})
    result=default_registry().run('mep',[e],ctx())
    assert any(x.code=='NETWORK_ENDPOINT_MISSING' for x in result.findings)

def test_civil_engine_requires_crs():
    e=EngineeringElement('r1',Discipline.CIVIL,'road_alignment',None,{})
    result=default_registry().run('civil',[e],ctx())
    assert any(x.code=='CRS_MISSING' for x in result.findings)

def test_construction_engine_requires_currency():
    e=EngineeringElement('cost1',Discipline.CONSTRUCTION,'cost_item',None,{'quantity':3})
    result=default_registry().run('construction',[e],ctx())
    assert any(x.code=='CURRENCY_MISSING' for x in result.findings)

def test_operations_engine_requires_commissioning_evidence():
    e=EngineeringElement('asset1',Discipline.OPERATIONS,'equipment',None,{'asset_tag':'AHU-01','commissioned':True})
    result=default_registry().run('operations',[e],ctx())
    assert any(x.code=='COMMISSIONING_EVIDENCE_MISSING' for x in result.findings)

def test_approval_cannot_be_claimed_without_approver():
    with pytest.raises(ValueError): EngineeringElement('x',Discipline.STRUCTURE,'beam',None,confidence=Confidence.APPROVED)

def test_standards_report_does_not_overclaim():
    report={x['name']:x for x in capability_report()}
    assert report['DXF']['implemented'] is True
    assert report['IFC 4.3']['implemented'] is False

def test_project_graph_enforces_referential_integrity():
    from continuum_mcp.engineering_platform import ProjectGraph
    a=EngineeringElement('a',Discipline.ARCHITECTURE,'level',None)
    b=EngineeringElement('b',Discipline.ARCHITECTURE,'room',None)
    g=ProjectGraph(); g.add_element(a); g.add_element(b); g.relate('b','contained_in','a')
    assert g.neighbors('a','contained_in')==[b]
    assert g.validate()==[]

def test_architecture_rejects_self_intersecting_room_boundary():
    points=(Point3(0,0),Point3(4000,3000),Point3(0,3000),Point3(4000,0))
    e=EngineeringElement('bowtie',Discipline.ARCHITECTURE,'room_boundary',Geometry('polyline',points,True))
    result=default_registry().run('architecture',[e],ctx())
    assert not result.elements
    assert any(f.code=='BOUNDARY_SELF_INTERSECTION' for f in result.findings)
