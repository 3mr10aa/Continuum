import pytest
from continuum_mcp.engineering_platform import (
    Vec3,AABB,Triangle,Transform3,polyline_length,mesh_topology,
    CanonicalProject,CanonicalObject,Relationship,Relation,
    SolverDescriptor,SolverResult,SolverRegistry,compare_benchmark,
    canonical_snapshot,compare_snapshots,interoperability_gate,EvidenceLedger
)

def test_aabb_expansion_and_clearance():
    a=AABB(Vec3(0,0,0),Vec3(1,1,1))
    b=a.expanded(.5)
    assert b.minimum==Vec3(-.5,-.5,-.5)
    assert a.intersects(b)
    c=AABB(Vec3(2,0,0),Vec3(3,1,1))
    assert a.clearance_to(c)==pytest.approx(1)

def test_triangle_mesh_and_polyline():
    v=[Vec3(0,0,0),Vec3(1,0,0),Vec3(1,1,0),Vec3(0,1,0)]
    assert Triangle(*v[:3]).area()==pytest.approx(.5)
    assert polyline_length(v,closed=True)==pytest.approx(4)
    result=mesh_topology(v,[(0,1,2),(0,2,3)])
    assert result["boundary_edges"]==4
    assert result["nonmanifold_edges"]==0

def test_mesh_rejects_degenerate():
    with pytest.raises(ValueError): mesh_topology([Vec3(0,0,0)]*3,[(0,1,2)])

def test_transform():
    t=Transform3(((1,0,0),(0,1,0),(0,0,1)),Vec3(2,3,4))
    assert t.apply(Vec3(1,1,1))==Vec3(3,4,5)

def test_canonical_model_explicit_and_evidence():
    p=CanonicalProject("P1","m","EPSG:32636")
    p.add_object(CanonicalObject("wall","IfcWall","architecture"))
    p.add_object(CanonicalObject("door","IfcDoor","architecture",evidence_ids=["src"],status="approved"))
    p.relate(Relationship("wall",Relation.HOSTS,"door"))
    assert p.validate()["valid"]
    assert len(p.digest())==64
    with pytest.raises(ValueError): p.add_object(CanonicalObject("wall","IfcWall","architecture"))

def test_canonical_model_blocks_approval_without_evidence():
    p=CanonicalProject("P","m","local")
    p.add_object(CanonicalObject("x","IfcWall","architecture",status="approved"))
    assert not p.validate()["valid"]

def test_solver_registry_and_independent_benchmark():
    r=SolverRegistry()
    r.register(SolverDescriptor("candidate","linear","1","kN"),lambda x: SolverResult({"u":1.001},"mm",{},"candidate"))
    got=r.solve("linear","candidate",{})
    ref=SolverResult({"u":1.0},"mm",{},"reference")
    assert compare_benchmark(got,ref,{"u":.01})["passed"]
    assert compare_benchmark(got,ref,{"u":.0001})["passed"] is False

def test_solver_rejects_nonfinite():
    r=SolverRegistry()
    r.register(SolverDescriptor("bad","x","1","m"),lambda x: SolverResult({"x":float("nan")},"m",{},"bad"))
    with pytest.raises(ValueError): r.solve("x","bad",{})

def test_interop_detects_semantic_loss():
    b=[{"global_id":"g1","class":"IfcWall","properties":{"FireRating":"60"}}]
    a=[{"global_id":"g1","class":"IfcWall","properties":{}}]
    d=compare_snapshots(b,a)
    assert not d["passed"] and d["changes"][0]["field"]=="properties"

def test_interop_gate_fails_closed():
    assert not interoperability_gate({"checks":{"schema":True}},["schema","geometry"])["accepted"]

def test_evidence_chain_and_tamper_detection():
    ledger=EvidenceLedger(); ledger.append("created","wall",{"height":3})
    ledger.append("approved","wall",{"by":"engineer"})
    assert ledger.verify()["valid"]
    object.__setattr__(ledger._events[0],"payload",{"height":4})
    assert not ledger.verify()["valid"]
