import json
import pytest
from continuum_mcp.engineering_platform import (
    UnitContext, ReferenceFrame, CoordinateTransform, DecisionJournal,
    SourceArtifact, DerivationRecord, ApprovalRecord, Fact,
    ProjectModel, ProjectLevel, Site, Building,
    SurveyVertex, TerrainSurface, delaunay_triangulate,
    EngineeringElement, Discipline, EngineContext, default_registry,
    Geometry, Point3, Confidence, ProjectGraph, Acceptance,
    ValidationPolicy, determine_acceptance, Finding,
)


def test_dimension_aware_unit_conversions():
    ft=UnitContext.declared('ft')
    assert ft.length_to_mm(1)==pytest.approx(304.8)
    assert ft.area_to_mm2_value(1)==pytest.approx(92903.04)
    assert ft.volume_to_mm3_value(1)==pytest.approx(304.8**3)
    assert UnitContext.declared('us_survey_ft').length_to_mm(1)==pytest.approx(1200_000/3937)
    with pytest.raises(ValueError): UnitContext('m',to_mm=float('nan'))


def test_unit_conversion_refuses_unknown_unit():
    unknown=UnitContext('unknown',source='unknown')
    with pytest.raises(ValueError): unknown.length_to_mm(1)


def test_coordinate_transform_inverse_and_composition():
    a=ReferenceFrame('local','LOCAL:1','VD-A','m')
    b=ReferenceFrame('site','EPSG:32636','EGM96','m')
    tx=CoordinateTransform('t1','local','site',(1,0,0,100,0,1,0,200,0,0,1,5,0,0,0,1),'translation','survey-control',0.02)
    assert tx.apply((1,2,3))==(101,202,8)
    assert tx.inverse().apply((101,202,8))==pytest.approx((1,2,3))
    require_err=False
    try:
        from continuum_mcp.engineering_platform.core.coordinates import require_transform
        require_transform(a,b,None)
    except ValueError: require_err=True
    assert require_err


def test_coordinate_transform_rejects_singular_matrix():
    with pytest.raises(ValueError):
        CoordinateTransform('bad','a','b',(0,0,0,0,0,0,0,0,0,0,1,0,0,0,0,1),'bad','test')


def test_decision_journal_hash_chain_persists_and_verifies(tmp_path):
    path=tmp_path/'decisions.jsonl'
    j=DecisionJournal(path)
    j.append('geometry_adjustment','reviewer-1','approved 2mm correction after source check',('wall-1',),
             before={'offset_mm':2},after={'offset_mm':0},evidence_refs=('drawing#A12',))
    j.append('unit_calibration','surveyor-1','calibrated against dimension 24500',('drawing-1',),
             before={'unit':'unknown'},after={'unit':'mm'},evidence_refs=('dimension#D4',))
    assert j.verify()
    loaded=DecisionJournal(path)
    assert loaded.verify() and len(loaded.events)==2
    rows=path.read_text().splitlines()
    data=json.loads(rows[0]); data['reason']='tampered'; rows[0]=json.dumps(data)
    path.write_text('\n'.join(rows)+'\n')
    with pytest.raises(ValueError): DecisionJournal(path)


def test_journal_blocks_silent_repair_and_auto_approval():
    j=DecisionJournal()
    with pytest.raises(ValueError): j.append('silent_snap','system','',('x',))
    with pytest.raises(ValueError): j.append('auto_approve','system','because',('x',))


def test_provenance_facts_require_supporting_records():
    with pytest.raises(ValueError): Fact('wall-1','height_mm',3000,(),confidence='observed')
    with pytest.raises(ValueError): Fact('wall-1','height_mm',3000,('dxf#10',),confidence='derived')
    with pytest.raises(ValueError): Fact('wall-1','height_mm',3000,('dxf#10',),confidence='approved')
    d=DerivationRecord('drv1','wall-1','height_from_level',('dxf#10',),{'level':'L1'},'Continuum','0.2','a'*64)
    fact=Fact('wall-1','height_mm',3000,('dxf#10',),'drv1',confidence='derived')
    assert fact.digest and d.output_element_id=='wall-1'


def test_approval_requires_named_approver_reason_scope_and_evidence():
    with pytest.raises(ValueError): ApprovalRecord('a1','x','reviewer','approved','verified',(), 'geometry')
    a=ApprovalRecord('a1','x','reviewer','approved','checked against section',('section#2',),'geometry')
    approved=Fact('x','width_mm',200,('section#2',),approval_ref='a1',confidence='approved')
    assert a.approver_id=='reviewer' and approved.approval_ref=='a1'


def test_project_requires_site_level_and_explicit_reference():
    p=ProjectModel('p1','Project',UnitContext.declared('mm'))
    site=Site('s1','Site',ReferenceFrame('rf1','EPSG:32636','EGM96','m'))
    p.add_site(site)
    p.add_level(ProjectLevel('L0','Ground',0,UnitContext.declared('m')))
    p.add_building(Building('b1','Building','s1',('L0',)))
    assert p.validate()==[] and p.revision==3
    with pytest.raises(KeyError): p.add_building(Building('b2','Bad','missing',('L0',)))


def test_project_allows_levels_to_share_elevation_when_projected_that_way():
    p=ProjectModel('p1','Project',UnitContext.declared('m'))
    p.add_level(ProjectLevel('L0','Ground',0,UnitContext.declared('m')))
    p.add_level(ProjectLevel('L1','Mezzanine-East',0,UnitContext.declared('m')))
    assert p.validate()==[]


def test_graph_rejects_containment_cycles_and_multiple_parents():
    g=ProjectGraph()
    for id in ('site','building','level','room'): g.add_element(EngineeringElement(id,Discipline.ARCHITECTURE,id,None))
    g.relate('building','contained_in','site')
    g.relate('level','contained_in','building')
    g.relate('room','contained_in','level')
    assert g.validate()==[]
    g.relate('site','contained_in','room')
    assert any(f.code=='RELATION_CYCLE' for f in g.validate())


def test_tin_triangulation_interpolation_slope_and_earthwork():
    pts=(SurveyVertex(0,0,0,'p1','survey'),SurveyVertex(10,0,0,'p2','survey'),
         SurveyVertex(10,10,10,'p3','survey'),SurveyVertex(0,10,10,'p4','survey'))
    tris=delaunay_triangulate(pts)
    surface=TerrainSurface('existing-ground',pts,tris,'EPSG:32636','EGM96','m',('survey-001',),'rf-site')
    sample=surface.interpolate(5,5)
    assert sample.z==pytest.approx(5)
    assert surface.triangle_slope_aspect(sample.triangle_index)['slope_degrees']==pytest.approx(45)
    vol=surface.earthwork_to_plane(0)
    assert vol['fill_mm3']==pytest.approx(500_000_000_000)
    assert vol['cut_mm3']==pytest.approx(0)


def test_tin_cut_fill_splits_triangles_crossing_reference_plane():
    pts=(SurveyVertex(0,0,-1,'p1','survey'),SurveyVertex(10,0,1,'p2','survey'),SurveyVertex(0,10,1,'p3','survey'))
    surface=TerrainSurface('mixed',pts,((0,1,2),),'LOCAL','LOCAL_DATUM','m',('survey',))
    report=surface.earthwork_to_plane(0)
    assert report['fill_mm3']>0 and report['cut_mm3']>0
    assert report['method']=='exact_linear_tin_clipping_at_reference_plane'


def test_tin_rejects_duplicate_xy_and_unknown_datum():
    pts=(SurveyVertex(0,0,0,'a','s'),SurveyVertex(0,0,2,'b','s'),SurveyVertex(1,0,0,'c','s'))
    with pytest.raises(ValueError): delaunay_triangulate(pts)
    with pytest.raises(ValueError): TerrainSurface('t',pts,((0,1,2),),'','m','m',('s',))


def test_terrain_engine_checks_crs_and_vertical_datum():
    pts=(SurveyVertex(0,0,0,'a','s'),SurveyVertex(1,0,0,'b','s'),SurveyVertex(0,1,0,'c','s'))
    surface=TerrainSurface('t',pts,((0,1,2),),'EPSG:32636','EGM96','m',('s',),'rf')
    element=EngineeringElement('terrain',Discipline.CIVIL,'terrain_surface',None,{'surface':surface})
    ctx=EngineContext('p',UnitContext.declared('m'),{'horizontal_crs':'EPSG:32636','vertical_datum':'EGM96'},'rf')
    result=default_registry().run('terrain',[element],ctx)
    assert result.metrics['surfaces_validated']==1
    bad=EngineContext('p',UnitContext.declared('m'),{'horizontal_crs':'EPSG:4326'},'rf')
    assert any(x.code=='TERRAIN_CRS_MISMATCH' for x in default_registry().run('terrain',[element],bad).findings)


def test_acceptance_never_says_geometry_passed_without_required_checks():
    result=determine_acceptance([],('source_integrity',),ValidationPolicy(('source_integrity','topology','units')))
    assert result==Acceptance.REVIEW_REQUIRED
    result=determine_acceptance([],('source_integrity','topology','units'),ValidationPolicy(('source_integrity','topology','units')))
    assert result==Acceptance.GEOMETRY_CHECKS_PASSED
    result=determine_acceptance([Finding('ERR','error','bad')],('a',),ValidationPolicy())
    assert result==Acceptance.REJECTED


def test_architecture_room_holes_reduce_net_area():
    outer=(Point3(0,0),Point3(4000,0),Point3(4000,3000),Point3(0,3000))
    hole=((1000,1000),(2000,1000),(2000,2000),(1000,2000))
    e=EngineeringElement('room-boundary',Discipline.ARCHITECTURE,'room_boundary',Geometry('polyline',outer,True,{'holes':(hole,)}))
    result=default_registry().run('architecture',[e],EngineContext('p',UnitContext.declared('mm')))
    assert result.elements[0].properties['area_mm2']==pytest.approx(11_000_000)
    assert result.elements[0].properties['hole_area_mm2']==pytest.approx(1_000_000)


def test_project_store_atomic_revision_hash_chain_and_conflict(tmp_path):
    from continuum_mcp.engineering_platform import ProjectStore, RevisionConflict
    store=ProjectStore(tmp_path/'project.db')
    store.create_project('P-1','Test',{'units':'mm','elements':[]})
    revision=store.commit('P-1',0,'event-1','element_created','author-1','created level',('L0',),
                          {'units':'mm','elements':['L0']},before={'elements':[]},after={'elements':['L0']},evidence_refs=('source#1',))
    assert revision==1
    assert store.load_snapshot('P-1')['snapshot']['elements']==['L0']
    assert store.verify_chain('P-1')
    with pytest.raises(RevisionConflict):
        store.commit('P-1',0,'event-2','element_updated','author-1','stale change',('L0',),{'elements':[]})
    assert store.load_snapshot('P-1')['revision']==1 and len(store.events('P-1'))==1


def test_project_store_events_are_database_immutable(tmp_path):
    import sqlite3
    from continuum_mcp.engineering_platform import ProjectStore
    store=ProjectStore(tmp_path/'project.db')
    store.create_project('P-1','Test',{})
    store.commit('P-1',0,'e1','element_created','a','created',('x',),{'x':1})
    with sqlite3.connect(tmp_path/'project.db') as con:
        with pytest.raises(sqlite3.IntegrityError): con.execute("UPDATE project_events SET reason='changed'")


def test_geotechnical_borehole_records_strata_gaps_without_fabrication():
    from continuum_mcp.engineering_platform import GeotechnicalBorehole, SoilStratum, GroundwaterObservation
    layers=(SoilStratum('S1',0,2,'Topsoil',properties={'SPT_N':4},evidence_refs=('BH01-log',)),
            SoilStratum('S2',3,6,'Dense sand',classification_system='USCS',classification_code='SP',evidence_refs=('BH01-log',)))
    gw=GroundwaterObservation(2.5,'2026-12-01','standpipe reading',('BH01-gw',),False)
    bh=GeotechnicalBorehole('BH01',100,200,15.5,10,'EPSG:32636','EGM96','m',layers,('BH01-log',),(gw,))
    assert bh.strata_gaps==((2,3),(6,10))
    assert bh.depth_to_elevation(2)==pytest.approx(13.5)
    element=EngineeringElement('BH01',Discipline.GEOTECHNICAL,'borehole',None,{'borehole':bh})
    result=default_registry().run('geotechnical',[element],EngineContext('p',UnitContext.declared('m')))
    assert result.metrics['boreholes_validated']==1
    assert result.metrics['settlement_calculated'] is False
    assert any(f.code=='STRATIGRAPHY_GAPS' for f in result.findings)


def test_geotechnical_borehole_rejects_overlapping_strata():
    from continuum_mcp.engineering_platform import GeotechnicalBorehole, SoilStratum
    layers=(SoilStratum('S1',0,4,'Clay',evidence_refs=('log',)),SoilStratum('S2',3,6,'Sand',evidence_refs=('log',)))
    with pytest.raises(ValueError): GeotechnicalBorehole('BH',0,0,0,8,'EPSG:32636','VD','m',layers,('log',))


def test_architecture_opening_must_fit_explicit_host_wall():
    wall=EngineeringElement('W1',Discipline.ARCHITECTURE,'wall',Geometry('polyline',(Point3(0,0),Point3(10000,0))),{'thickness_mm':200})
    door=EngineeringElement('D1',Discipline.ARCHITECTURE,'door',None,{'host_wall_id':'W1','width_mm':1000,'station_mm':5000,'head_mm':2100})
    result=default_registry().run('architecture',[wall,door],EngineContext('p',UnitContext.declared('mm')))
    assert not any(f.code=='OPENING_OUTSIDE_HOST' for f in result.findings)
    bad=EngineeringElement('D2',Discipline.ARCHITECTURE,'door',None,{'host_wall_id':'W1','width_mm':1200,'station_mm':500,'head_mm':2100})
    result=default_registry().run('architecture',[wall,bad],EngineContext('p',UnitContext.declared('mm')))
    assert any(f.code=='OPENING_OUTSIDE_HOST' for f in result.findings)


def test_architecture_rejects_room_hole_outside_outer_boundary():
    outer=(Point3(0,0),Point3(100,0),Point3(100,100),Point3(0,100))
    hole=((90,90),(120,90),(120,120),(90,120))
    e=EngineeringElement('R',Discipline.ARCHITECTURE,'room_boundary',Geometry('polyline',outer,True,{'holes':(hole,)}))
    result=default_registry().run('architecture',[e],EngineContext('p',UnitContext.declared('mm')))
    assert any(f.code=='ROOM_HOLE_OUTSIDE' for f in result.findings)
    assert result.elements==[]


def test_orchestrator_runs_all_domain_engines_and_is_deterministic():
    from continuum_mcp.engineering_platform import EngineeringOrchestrator
    registry=default_registry()
    elements=[EngineeringElement('r1',Discipline.ARCHITECTURE,'room_boundary',Geometry('polyline',
              (Point3(0,0),Point3(100,0),Point3(100,100),Point3(0,100)),True))]
    orchestrator=EngineeringOrchestrator(registry,max_workers=4)
    result=orchestrator.run_all(elements,EngineContext('p',UnitContext.declared('mm')))
    assert set(result.results)==set(registry.names())
    assert result.metrics['parallel_execution'] is True
    assert list(result.results)==sorted(result.results)


def test_mep_engine_detects_undeclared_network_nodes():
    pipe=EngineeringElement('P1',Discipline.PLUMBING,'pipe',None,{'system_id':'CW','from_node':'N1','to_node':'N2'})
    ctx=EngineContext('p',UnitContext.declared('mm'),{'mep_node_ids':['N1']})
    result=default_registry().run('mep',[pipe],ctx)
    assert any(f.code=='NETWORK_NODE_REFERENCE_INVALID' for f in result.findings)


def test_terrain_topology_report_identifies_orphan_vertices():
    pts=(SurveyVertex(0,0,0,'a','s'),SurveyVertex(1,0,0,'b','s'),SurveyVertex(0,1,0,'c','s'),SurveyVertex(5,5,0,'unused','s'))
    surface=TerrainSurface('t',pts,((0,1,2),),'LOCAL','VD','m',('s',))
    report=surface.topology_report()
    assert report['orphan_vertex_indices']==[3]


def test_project_graph_digest_changes_when_element_properties_change():
    g=ProjectGraph(); e=EngineeringElement('a',Discipline.ARCHITECTURE,'wall',None,{'thickness_mm':200})
    g.add_element(e); before=g.snapshot_digest()
    e.properties['thickness_mm']=250
    assert g.snapshot_digest()!=before


def test_stable_ids_are_deterministic_and_collision_safe_for_delimiters():
    from continuum_mcp.engineering_platform.core.contracts import stable_id
    assert stable_id('wall','a','b')==stable_id('wall','a','b')
    assert stable_id('wall','a|b','c')!=stable_id('wall','a','b|c')


def test_project_store_optimistic_concurrency_allows_only_one_writer(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from continuum_mcp.engineering_platform import ProjectStore, RevisionConflict
    path=tmp_path/'concurrent.db'
    ProjectStore(path).create_project('P','Concurrent',{'v':0})
    def write(event_id,value):
        return ProjectStore(path).commit('P',0,event_id,'concurrent_update','worker',
                                         'optimistic revision test',('P',),{'v':value})
    results=[]
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(write,'e1',1),pool.submit(write,'e2',2)]
        for future in futures:
            try: results.append(('ok',future.result()))
            except RevisionConflict: results.append(('conflict',None))
    assert sorted(x[0] for x in results)==['conflict','ok']
    assert ProjectStore(path).verify_chain('P')
