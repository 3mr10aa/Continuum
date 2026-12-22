import pytest
from continuum_mcp.engineering_platform.stages import (
    LevelObservation, adjust_level_network, geodetic_to_enu,
    TrussNode, TrussMember, TrussLoad, solve_truss_3d, solve_tree_network_flows,
    NetworkEdge,
)

def test_level_network_weighted_adjustment_and_redundancy():
    obs=[LevelObservation('a','BM','P1',1.0,0.01),LevelObservation('b','P1','P2',2.0,0.01),
         LevelObservation('c','BM','P2',3.01,0.02)]
    r=adjust_level_network({'BM':100.0},obs)
    assert r.elevations['P1']==pytest.approx(101.002,abs=0.01)
    assert r.elevations['P2']==pytest.approx(103.004,abs=0.01)
    assert r.redundancy==1

def test_level_network_rejects_disconnected_datum():
    with pytest.raises(ValueError,match='disconnected'):
        adjust_level_network({'BM':0},[LevelObservation('x','A','B',1,0.01),LevelObservation('y','A','B',1,0.02)])

def test_wgs84_enu_local_origin_and_east():
    assert geodetic_to_enu(0,0,0,0,0,0)==pytest.approx((0,0,0),abs=1e-8)
    east,north,up=geodetic_to_enu(0,0.001,0,0,0,0)
    assert east==pytest.approx(111.319,rel=0.001) and abs(north)<1e-6 and abs(up)<0.002

def test_3d_tetrahedral_truss_equilibrium():
    nodes=[TrussNode('A',0,0,0),TrussNode('B',1,0,0),TrussNode('C',0,1,0),TrussNode('D',0,0,1)]
    members=[TrussMember('AB','A','B',200e9,0.01),TrussMember('AC','A','C',200e9,0.01),
             TrussMember('AD','A','D',200e9,0.01),TrussMember('BC','B','C',200e9,0.01),
             TrussMember('BD','B','D',200e9,0.01),TrussMember('CD','C','D',200e9,0.01)]
    r=solve_truss_3d(nodes,members,{'A':(1,1,1),'B':(0,1,1),'C':(0,0,1)},[TrussLoad('D',fz=-1000)])
    assert sum(v[2] for v in r['reactions_n'].values())==pytest.approx(1000,abs=1e-5)
    assert r['global_force_residual_n'][2]==pytest.approx(0,abs=1e-5)

def test_3d_truss_rejects_mechanism():
    with pytest.raises(ValueError,match='mechanism'):
        solve_truss_3d([TrussNode('A',0,0,0),TrussNode('B',1,0,0)],
            [TrussMember('AB','A','B',1e9,0.01)],{'A':(1,1,1)},[TrussLoad('B',fy=1)])

def test_tree_mep_continuity_and_flow_direction():
    edges=[NetworkEdge('e1','S','A','W','plumbing'),NetworkEdge('e2','A','B','W','plumbing')]
    r=solve_tree_network_flows(edges,{'S':-10,'A':3,'B':7},source_node='S')
    assert r['edge_flows']=={'e1':10,'e2':7}
    assert r['continuity_residual']==pytest.approx(0)

def test_tree_mep_rejects_loop_network():
    edges=[NetworkEdge('a','S','A','W','p'),NetworkEdge('b','A','B','W','p'),NetworkEdge('c','B','S','W','p')]
    with pytest.raises(ValueError,match='loops'):
        solve_tree_network_flows(edges,{'S':-1,'A':0,'B':1},source_node='S')

def test_ifc_geometry_digest_canonicalizes_triangle_ordering():
    from continuum_mcp.engineering_platform.adapters.ifc import IfcOpenShellAdapter
    class Geometry:
        verts=[0,0,0, 1,0,0, 0,1,0]
        faces=[0,1,2]
    class Shape: geometry=Geometry()
    class Geom:
        @staticmethod
        def settings(): return object()
        @staticmethod
        def create_shape(settings, entity): return Shape()
    adapter=object.__new__(IfcOpenShellAdapter); adapter.geometry_util=Geom
    class Entity: Representation=object()
    first=adapter._representation_digest(Entity())
    class GeometryReordered:
        verts=[0,1,0, 0,0,0, 1,0,0]
        faces=[1,2,0]
    class ShapeReordered: geometry=GeometryReordered()
    class GeomReordered(Geom):
        @staticmethod
        def create_shape(settings, entity): return ShapeReordered()
    adapter.geometry_util=GeomReordered
    assert adapter._representation_digest(Entity())==first

def test_cost_engine_requires_unique_valid_explicit_rate():
    from datetime import date
    from continuum_mcp.engineering_platform.stages import UnitRate, price_quantity_records, QuantityRecord
    q=QuantityRecord('W1','wall_area','wall_area',12.0,'m2','property',{'area':12.0},('survey:1',),'digest')
    rate=UnitRate('R1','wall_area','m2','EGP',150.0,date(2026,1,1),None,'approved-rate-sheet:rev3')
    result=price_quantity_records([q],[rate],as_of=date(2026,12,22))
    assert result['totals_by_currency']=={'EGP':1800.0}
    assert result['items'][0]['rate_source']=='approved-rate-sheet:rev3'

def test_cost_engine_does_not_guess_missing_rate():
    from datetime import date
    from continuum_mcp.engineering_platform.stages import UnitRate, price_quantity_records, QuantityRecord
    q=QuantityRecord('W1','wall_area','wall_area',12.0,'m2','property',{'area':12.0},('survey:1',),'digest')
    r=UnitRate('R1','wall_area','m2','EGP',150.0,date(2027,1,1),None,'future-rate-sheet')
    out=price_quantity_records([q],[r],as_of=date(2026,12,22))
    assert not out['items'] and out['findings'][0]['code']=='NO_UNIQUE_VALID_RATE'

def test_digital_twin_window_reports_gaps_without_imputation():
    from datetime import datetime, timezone, timedelta
    from continuum_mcp.engineering_platform.stages import TelemetryPoint, summarize_telemetry_window
    t=datetime(2026,1,1,tzinfo=timezone.utc)
    points=[TelemetryPoint('AHU-1','temp',20,'degC',t),TelemetryPoint('AHU-1','temp',22,'degC',t+timedelta(seconds=120))]
    out=summarize_telemetry_window(points,asset_id='AHU-1',metric='temp',start=t,end=t+timedelta(minutes=5),max_gap_seconds=60)
    assert out['mean']==21 and out['status']=='GAPS_DETECTED' and out['imputed_samples']==0
