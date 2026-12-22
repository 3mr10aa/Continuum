from datetime import date
import math
import pytest

from continuum_mcp.engineering_platform.stages import (
    WallLayer, CompositeWall, HostedOpening, validate_wall_openings,
    StairFlight, validate_stair_flight,
    FrameNode, FrameMember, NodalLoad, solve_linear_frame_2d, verify_frame_result,
    DistanceObservation, CoordinateObservation, adjust_distance_network,
    Segment3D, analyze_segment_clearances, segment_distance_3d, calculate_pipe_headloss,
    IfcElementSnapshot, audit_round_trip,
    QuantityRule, extract_bim_quantities,
    WorkCalendar, cpm_on_calendar, Activity,
    TelemetryEventStore, TelemetryConflictError,
)
from continuum_mcp.engineering_platform.terrain import (
    SurveyVertex, TerrainSurface, delaunay_triangulate, constrained_delaunay_triangulate,
)


def test_composite_wall_openings_and_net_volume():
    wall = CompositeWall("W1", ((0,0,0),(6000,0,0)), 0, 3000,
                         (WallLayer("brick",200),WallLayer("plaster-a",15),WallLayer("plaster-b",15)), "L1")
    opening = HostedOpening("D1","W1",3000,1000,0,2100,"door")
    report = validate_wall_openings(wall,[opening])
    assert report.findings == ()
    assert report.length_mm == 6000
    assert report.net_volume_mm3 == pytest.approx(4.14e9-2100*1000*230)


def test_wall_opening_out_of_bounds_or_overlapping_is_not_measured():
    wall = CompositeWall("W",((0,0,0),(4000,0,0)),0,3000,(WallLayer("core",200),),"L")
    bad = [HostedOpening("A","W",500,1200,0,2100,"door"),
           HostedOpening("B","W",1200,1000,1000,2200,"window")]
    report=validate_wall_openings(wall,bad)
    assert report.net_volume_mm3 is None
    assert report.findings


def test_stair_checks_require_explicit_project_criteria():
    stair=StairFlight("S1",16,2720,280,1100,2200,1)
    assert stair.riser_height_mm == pytest.approx(170)
    assert validate_stair_flight(stair,min_riser_mm=150,max_riser_mm=180,
                                 min_going_mm=250,min_width_mm=1000,
                                 min_headroom_mm=2100,comfort_range_mm=(600,650)) == ()
    assert "STAIR_COMFORT_SUM_OUTSIDE_PROJECT_CRITERIA" in validate_stair_flight(stair,comfort_range_mm=(630,650))


def test_2d_frame_fem_cantilever_matches_closed_form_and_equilibrium():
    nodes=[FrameNode("A",0,0),FrameNode("B",4,0)]
    members=[FrameMember("AB","A","B",200e9,0.01,8e-6)]
    loads=[NodalLoad("B",fy=-10_000)]
    result=solve_linear_frame_2d(nodes,members,["A"],loads)
    expected=-10_000*4**3/(3*200e9*8e-6)
    assert result.displacements["B"][1] == pytest.approx(expected,rel=1e-9)
    assert result.displacements["B"][2] == pytest.approx(-10_000*4**2/(2*200e9*8e-6),rel=1e-9)
    assert result.reactions["A"][1] == pytest.approx(10_000)
    assert result.reactions["A"][2] == pytest.approx(40_000)
    assert verify_frame_result(nodes,members,["A"],loads,result)["equilibrium_passed"]
    assert result.max_free_dof_residual < 1e-6


def test_frame_fem_rejects_mechanism():
    nodes=[FrameNode("A",0,0),FrameNode("B",1,0)]
    members=[FrameMember("AB","A","B",200e9,0.01,1e-5)]
    with pytest.raises(ValueError,match="singular"):
        solve_linear_frame_2d(nodes,members,[],[NodalLoad("B",fy=-1)])


def test_survey_least_squares_adjustment_with_redundancy():
    fixed={"A":(0.0,0.0),"C":(10.0,0.0),"D":(0.0,10.0)}
    distances=[
        DistanceObservation("AB","A","B",5.0,0.01),
        DistanceObservation("CB","C","B",math.sqrt(65),0.01),
        DistanceObservation("DB","D","B",math.sqrt(45),0.01),
    ]
    coords=[CoordinateObservation("GNSS-B","B",3.0,4.0,0.03,0.03)]
    result=adjust_distance_network({"B":(3.2,3.8)},fixed,distances,coords)
    assert result.converged and result.redundancy==3
    assert result.coordinates["B"] == pytest.approx((3,4),abs=1e-7)
    assert result.variance_factor >= 0
    assert result.covariance["B"][0][0] >= 0


def test_survey_adjustment_rejects_unconstrained_datum_and_zero_redundancy():
    with pytest.raises(ValueError,match="fixed control"):
        adjust_distance_network({"B":(1,0)},{},[DistanceObservation("d","A","B",1,.01)])
    with pytest.raises(ValueError,match="redundancy"):
        adjust_distance_network({"B":(1,0)},{"A":(0,0)},[DistanceObservation("d","A","B",1,.01)])


def test_constrained_tin_recovers_breakline_and_preserves_ccw_orientation():
    points=(SurveyVertex(0,0,0,"a","s"),SurveyVertex(10,0,1,"b","s"),
            SurveyVertex(10,10,2,"c","s"),SurveyVertex(0,10,1,"d","s"))
    triangles=constrained_delaunay_triangulate(points,((1,3),))
    surface=TerrainSurface("surface",points,triangles,"LOCAL","VD","m",("survey",),None,((1,3),))
    assert surface.topology_report()["mixed_triangle_orientation"] is False
    edges={tuple(sorted(e)) for tri in triangles for e in ((tri[0],tri[1]),(tri[1],tri[2]),(tri[2],tri[0]))}
    assert (1,3) in edges


def test_constrained_tin_rejects_crossing_breaklines():
    points=(SurveyVertex(0,0,0,"a","s"),SurveyVertex(10,0,0,"b","s"),
            SurveyVertex(10,10,0,"c","s"),SurveyVertex(0,10,0,"d","s"))
    with pytest.raises(ValueError,match="cross"):
        constrained_delaunay_triangulate(points,((0,2),(1,3)))


def test_aabb_clearance_expands_not_shrinks_bounds():
    from continuum_mcp.engineering_platform.stages import AABB, analyze_network
    a=AABB("a",(0,0,0),(1,1,1),"mechanical")
    b=AABB("b",(1.4,0,0),(2,1,1),"structure")
    assert analyze_network([],boxes=[a,b],clearance=0.5).clashes == (("a","b"),)
    assert analyze_network([],boxes=[a,b],clearance=0.3).clashes == ()


def test_3d_route_clearance_and_darcy_weisbach_calculation():
    assert segment_distance_3d((0,0,0),(1,0,0),(0,1,0),(1,1,0)) == pytest.approx(1)
    a=Segment3D("pipe",(0,0,0),(10,0,0),0.1,"mechanical")
    b=Segment3D("beam",(5,0.35,0),(5,2,0),0.1,"structure")
    findings=analyze_segment_clearances([a,b],required_clearance=0.2)
    assert len(findings)==1 and findings[0].deficit==pytest.approx(0.05)
    result=calculate_pipe_headloss(0.01,0.1,20,0.000045)
    assert result["velocity_m_s"] > 0 and result["reynolds_number"] > 0
    assert result["total_headloss_m"] > 0


def test_bim_roundtrip_detects_semantic_and_geometric_loss():
    gid="0123456789012345678901"
    before=IfcElementSnapshot(gid,"IfcWall","Wall A",placement=(0,0,0),property_sets={"Pset_WallCommon":{"LoadBearing":True}},relationships=("rel-1",))
    after=IfcElementSnapshot(gid,"IfcWall","Wall A",placement=(0,0,0.01),property_sets={"Pset_WallCommon":{"LoadBearing":False}})
    report=audit_round_trip([before],[after],numeric_tolerance=1e-5)
    assert not report.passed
    assert {i.code for i in report.issues} >= {"NUMERIC_VALUE_CHANGED","VALUE_CHANGED","RELATIONSHIP_LOST"}


def test_bim_roundtrip_rejects_duplicate_global_ids():
    item=IfcElementSnapshot("0123456789012345678901","IfcWall")
    with pytest.raises(ValueError,match="duplicate"):
        audit_round_trip([item,item],[item])


def test_bim_qto_uses_explicit_properties_and_source_evidence():
    rules=[QuantityRule("wall-vol","wall","Net Volume","rectangular_volume","m3",("length_m","width_m","height_m"))]
    records,findings=extract_bim_quantities([{"id":"W1","kind":"wall","properties":{"length_m":5,"width_m":0.2,"height_m":3},"evidence_ids":["ifc:W1"]}],rules)
    assert not findings and records[0].value==pytest.approx(3.0)
    records,findings=extract_bim_quantities([{"id":"W2","kind":"wall","properties":{"length_m":5,"width_m":0.2,"height_m":3}}],rules)
    assert not records and findings[0]["code"]=="QUANTITY_SOURCE_EVIDENCE_MISSING"


def test_calendar_cpm_skips_weekends_and_holidays():
    from datetime import date
    calendar=WorkCalendar(holidays=frozenset({date(2026,1,1)}))
    result=cpm_on_calendar([Activity("A",2),Activity("B",2,("A",))],date(2025,12,31),calendar)
    assert result.early_start["A"]==date(2025,12,31)
    assert result.early_finish["A"]==date(2026,1,2)
    assert result.early_start["B"]==date(2026,1,5)
    assert result.project_finish==date(2026,1,6)
    assert result.critical_path==("A","B")


def test_telemetry_event_store_is_idempotent_and_detects_key_reuse(tmp_path):
    from datetime import datetime, timezone
    store=TelemetryEventStore(tmp_path/"events.sqlite")
    event={"source_system":"BMS-1","external_event_id":"evt-1","asset_id":"AHU-1",
           "metric":"supply_temp","value":18.5,"unit":"degC",
           "timestamp":datetime(2026,1,1,tzinfo=timezone.utc),"quality":"good"}
    assert store.ingest([event])=={"accepted":1,"duplicates":0,"rejected":0,"transactional":True}
    assert store.ingest([event])["duplicates"]==1
    assert store.count()==1
    assert store.latest("AHU-1","supply_temp")["value"]==18.5
    changed=dict(event,value=19.0)
    with pytest.raises(TelemetryConflictError): store.ingest([changed])
    assert store.count()==1


def test_optional_dxf_adapter_preserves_polyline_bulges_and_handles(tmp_path):
    ezdxf=pytest.importorskip("ezdxf")
    from continuum_mcp.engineering_platform.adapters.dxf import read_dxf_entities,map_layers_explicitly
    doc=ezdxf.new("R2010")
    doc.header["$INSUNITS"]=4
    doc.modelspace().add_lwpolyline([(0,0,0,0,1),(10,0,0,0,0),(10,10,0,0,0)],format="xyseb",close=True,dxfattribs={"layer":"A-WALL"})
    path=tmp_path/"plan.dxf"; doc.saveas(path)
    drawing=read_dxf_entities(path)
    assert drawing.units_code==4 and len(drawing.entities)==1
    assert drawing.entities[0].entity_type=="LWPOLYLINE"
    assert drawing.entities[0].geometry["vertices"][0][-1]==1
    mapped=map_layers_explicitly(drawing,{"A-WALL":"wall_candidate"})
    assert mapped[0]["kind"]=="wall_candidate"


def test_project_pipeline_preserves_provenance_and_runs_dependencies():
    from continuum_mcp.engineering_platform.core.pipeline import PipelineArtifact,PipelineNode,run_project_pipeline
    cad=PipelineArtifact("cad-src","P-100","cad_geometry",{"walls":[{"id":"W1","length_mm":5000}]})
    survey=PipelineArtifact("survey-src","P-100","survey_observations",{"control":"CP-1"})
    nodes=[
        PipelineNode("architecture","architectural_model",{"cad":"cad-src"},
                     lambda ctx:{"walls":ctx.inputs["cad"].payload["walls"]},
                     {"cad":"cad_geometry"}),
        PipelineNode("survey","adjusted_control",{"raw":"survey-src"},
                     lambda ctx:{"control":"CP-1","adjusted":True},
                     {"raw":"survey_observations"}),
        PipelineNode("bim","coordinated_project",{"architecture":"architecture","survey":"survey"},
                     lambda ctx:{"wall_ids":[w["id"] for w in ctx.inputs["architecture"].payload["walls"]],
                                 "control":ctx.inputs["survey"].payload["control"]},
                     {"architecture":"architectural_model","survey":"adjusted_control"}),
    ]
    result=run_project_pipeline("P-100",[cad,survey],nodes,max_workers=3)
    assert result.status=="succeeded"
    assert result.statuses=={"architecture":"succeeded","survey":"succeeded","bim":"succeeded"}
    assert result.artifacts["bim"].payload=={"wall_ids":["W1"],"control":"CP-1"}
    assert set(result.artifacts["bim"].source_refs)=={"architecture","survey"}
    assert len(result.manifest_digest)==64


def test_project_pipeline_blocks_dependents_but_continues_independent_work():
    from continuum_mcp.engineering_platform.core.pipeline import PipelineArtifact,PipelineNode,run_project_pipeline
    source=PipelineArtifact("source","P","input",{"x":1})
    def fail(_ctx): raise RuntimeError("known failure")
    nodes=[
        PipelineNode("bad","bad_result",{"src":"source"},fail),
        PipelineNode("downstream","must_block",{"parent":"bad"},lambda ctx:{"ok":True}),
        PipelineNode("independent","good_result",{"src":"source"},lambda ctx:{"ok":True}),
    ]
    result=run_project_pipeline("P",[source],nodes,max_workers=2)
    assert result.status=="partial_failure"
    assert result.statuses["bad"]=="failed"
    assert result.statuses["downstream"]=="blocked"
    assert result.statuses["independent"]=="succeeded"
    assert "known failure" in result.errors["bad"]


def test_project_pipeline_rejects_cycles_wrong_project_and_wrong_artifact_type():
    from continuum_mcp.engineering_platform.core.pipeline import PipelineArtifact,PipelineNode,run_project_pipeline
    item=PipelineArtifact("src","P","cad",{"x":1})
    cycle=[PipelineNode("A","x",{"b":"B"},lambda ctx:1),PipelineNode("B","y",{"a":"A"},lambda ctx:2)]
    with pytest.raises(ValueError,match="cycle"):
        run_project_pipeline("P",[item],cycle)
    wrong=PipelineArtifact("other","Q","cad",{"x":1})
    with pytest.raises(ValueError,match="different project"):
        run_project_pipeline("P",[wrong],[])
    node=PipelineNode("wall","wall_model",{"src":"src"},lambda ctx:1,{"src":"ifc_model"})
    with pytest.raises(Exception,match="expected ifc_model"):
        run_project_pipeline("P",[item],[node])


def test_project_pipeline_deepcopies_input_to_prevent_silent_source_mutation():
    from continuum_mcp.engineering_platform.core.pipeline import PipelineArtifact,PipelineNode,run_project_pipeline
    payload={"items":[1,2]}
    source=PipelineArtifact("src","P","input",payload)
    node=PipelineNode("mutator","output",{"src":"src"},
                      lambda ctx:(ctx.inputs["src"].payload["items"].append(3) or ctx.inputs["src"].payload))
    result=run_project_pipeline("P",[source],[node])
    assert result.status=="succeeded"
    assert source.payload=={"items":[1,2]}
    assert result.artifacts["mutator"].payload=={"items":[1,2,3]}


def test_structural_engine_can_execute_and_audit_explicit_frame_case():
    from continuum_mcp.engineering_platform import default_registry,EngineContext,UnitContext
    nodes=[FrameNode("A",0,0),FrameNode("B",2,0)]
    members=[FrameMember("AB","A","B",30e9,0.02,1e-4)]
    ctx=EngineContext("P",UnitContext.declared("m"),{"structural_frame":{"nodes":nodes,"members":members,"supports":["A"],"loads":[NodalLoad("B",fy=-1000)]}})
    result=default_registry().run("structure",[],ctx)
    assert result.metrics["analysis_performed"] is True
    assert result.metrics["independent_equilibrium_audit"]["equilibrium_passed"] is True


def test_survey_engine_executes_adjustment_option():
    from continuum_mcp.engineering_platform import default_registry,EngineContext,UnitContext
    from continuum_mcp.engineering_platform.stages import DistanceObservation,CoordinateObservation
    options={"survey_adjustment":{"initial_coordinates":{"B":(3.2,3.8)},
        "fixed_coordinates":{"A":(0,0),"C":(10,0),"D":(0,10)},
        "distance_observations":[DistanceObservation("AB","A","B",5,.01),
            DistanceObservation("CB","C","B",math.sqrt(65),.01),DistanceObservation("DB","D","B",math.sqrt(45),.01)],
        "coordinate_observations":[CoordinateObservation("GNSS","B",3,4,.03,.03)]}}
    result=default_registry().run("survey_intelligence",[],EngineContext("P",UnitContext.declared("m"),options))
    assert result.metrics["adjustment_performed"] is True
    assert result.metrics["adjustment_result"].coordinates["B"]==pytest.approx((3,4),abs=1e-7)


def test_mep_engine_reports_explicit_3d_clearance_deficit():
    from continuum_mcp.engineering_platform import default_registry,EngineContext,UnitContext
    segments=[Segment3D("duct",(0,0,0),(5,0,0),.1,"mechanical"),
              Segment3D("beam",(2,.25,0),(2,2,0),.1,"structure")]
    ctx=EngineContext("P",UnitContext.declared("m"),{"mep_clearance_segments":segments,"mep_required_clearance":.2})
    result=default_registry().run("mep",[],ctx)
    assert result.metrics["geometric_clearance_checked"] is True
    assert any(f.code=="MEP_CLEARANCE_DEFICIT" for f in result.findings)


def test_construction_engine_runs_calendar_and_bim_qto_options():
    from continuum_mcp.engineering_platform import default_registry,EngineContext,UnitContext
    from continuum_mcp.engineering_platform.core.contracts import EngineeringElement,Discipline,Evidence,Confidence
    from continuum_mcp.engineering_platform.stages import QuantityRule,Activity
    wall=EngineeringElement("W1",Discipline.ARCHITECTURE,"wall",None,
        {"length_m":5,"width_m":.2,"height_m":3},[Evidence("ifc-W1","ifc")],Confidence.OBSERVED)
    ctx=EngineContext("P",UnitContext.declared("m"),{
        "quantity_rules":[QuantityRule("wall-volume","wall","Volume","rectangular_volume","m3",("length_m","width_m","height_m"))],
        "schedule_activities":[Activity("A",2),Activity("B",1,("A",))],"schedule_project_start":"2026-01-05"})
    result=default_registry().run("construction",[wall],ctx)
    assert result.metrics["bim_quantity_takeoff_performed"] is True
    assert result.metrics["quantity_records_data"][0].value==pytest.approx(3)
    assert result.metrics["schedule_network_calculated"] is True
    assert result.metrics["critical_path"]==("A","B")


def test_digital_twin_engine_ingests_only_registered_assets(tmp_path):
    from datetime import datetime,timezone
    from continuum_mcp.engineering_platform import default_registry,EngineContext,UnitContext
    from continuum_mcp.engineering_platform.core.contracts import EngineeringElement,Discipline
    asset=EngineeringElement("e1",Discipline.OPERATIONS,"asset",None,{"asset_tag":"AHU-1"})
    event={"source_system":"BMS","external_event_id":"1","asset_id":"AHU-1","metric":"temp",
           "value":20,"unit":"degC","timestamp":datetime(2026,1,1,tzinfo=timezone.utc),"quality":"good"}
    ctx=EngineContext("P",UnitContext.declared("m"),{"telemetry_event_store_path":str(tmp_path/"twin.db"),
        "telemetry_event_batch":[event],"allowed_telemetry_metrics":["temp"]})
    result=default_registry().run("digital_twin_intelligence",[asset],ctx)
    assert result.metrics["durable_event_store_active"] is True
    assert result.metrics["stored_event_count"]==1


def test_digital_twin_engine_rejects_unregistered_asset_event(tmp_path):
    from datetime import datetime,timezone
    from continuum_mcp.engineering_platform import default_registry,EngineContext,UnitContext
    event={"source_system":"BMS","external_event_id":"1","asset_id":"UNKNOWN","metric":"temp",
           "value":20,"unit":"degC","timestamp":datetime(2026,1,1,tzinfo=timezone.utc),"quality":"good"}
    ctx=EngineContext("P",UnitContext.declared("m"),{"telemetry_event_store_path":str(tmp_path/"twin.db"),
        "telemetry_event_batch":[event]})
    result=default_registry().run("digital_twin_intelligence",[],ctx)
    assert any(f.code=="TELEMETRY_INGEST_FAILED" for f in result.findings)
    assert result.metrics["durable_event_store_active"] is False


def test_project_pipeline_requires_positive_worker_count():
    from continuum_mcp.engineering_platform.core.pipeline import run_project_pipeline
    with pytest.raises(ValueError, match="positive integer"):
        run_project_pipeline("P", [], [], max_workers=0)
    with pytest.raises(ValueError, match="positive integer"):
        run_project_pipeline("P", [], [], max_workers=-1)


def test_project_pipeline_isolates_metadata_between_parallel_stages():
    from continuum_mcp.engineering_platform.core.pipeline import PipelineArtifact, PipelineNode, run_project_pipeline
    source=PipelineArtifact("src", "P", "input", {})
    metadata={"nested":{"values":[1]}}
    def mutate(context):
        context.metadata["nested"]["values"].append(99)
        return len(context.metadata["nested"]["values"])
    nodes=[PipelineNode("first", "count", {"src":"src"}, mutate),
           PipelineNode("second", "count", {"src":"src"},
                        lambda context:len(context.metadata["nested"]["values"]))]
    result=run_project_pipeline("P", [source], nodes, metadata=metadata, max_workers=2)
    assert result.status=="succeeded"
    assert metadata=={"nested":{"values":[1]}}
    assert result.artifacts["first"].payload in (1, 2)
    assert result.artifacts["second"].payload==1


def test_project_pipeline_manifest_binds_metadata_that_can_affect_execution():
    from continuum_mcp.engineering_platform.core.pipeline import PipelineArtifact, PipelineNode, run_project_pipeline
    source=PipelineArtifact("src", "P", "input", {"x": 1})
    node=PipelineNode("stage", "result", {"src": "src"},
                      lambda context: {"mode": context.metadata["mode"]})
    first=run_project_pipeline("P", [source], [node], metadata={"mode": "fast"})
    second=run_project_pipeline("P", [source], [node], metadata={"mode": "strict"})
    assert first.manifest_digest != second.manifest_digest
    assert first.artifacts["stage"].payload != second.artifacts["stage"].payload


def test_pipeline_node_rejects_blank_bindings_and_kinds():
    from continuum_mcp.engineering_platform.core.pipeline import PipelineNode
    with pytest.raises(ValueError, match="port names"):
        PipelineNode("stage", "result", {"": "src"}, lambda context: None)
    with pytest.raises(ValueError, match="references"):
        PipelineNode("stage", "result", {"src": " "}, lambda context: None)
    with pytest.raises(ValueError, match="artifact kinds"):
        PipelineNode("stage", "result", {"src": "src"}, lambda context: None, {"src": ""})


def test_unified_project_demo_runs_all_eight_stages(tmp_path):
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path
    overlay_root=Path(__file__).resolve().parents[2]
    script=overlay_root/"examples"/"unified_project_demo.py"
    env=dict(os.environ)
    env["PYTHONPATH"] = str(overlay_root)
    completed=subprocess.run(
        [sys.executable, str(script), "--telemetry-db", str(tmp_path/"demo.db")],
        cwd=overlay_root, env=env, capture_output=True, text=True, check=False,
    )
    assert completed.returncode==0, completed.stderr + "\n" + completed.stdout
    summary=json.loads(completed.stdout)
    assert summary["status"]=="succeeded"
    assert len(summary["stage_statuses"])==8
    assert all(status=="succeeded" for status in summary["stage_statuses"].values())
    assert summary["structural_equilibrium_passed"] is True
    assert summary["qto_records"]==1
    assert summary["digital_twin_events"]==1

    # A replay against the same durable event store must not create a second row.
    replay = subprocess.run(
        [sys.executable, str(script), "--telemetry-db", str(tmp_path/"demo.db")],
        cwd=overlay_root, env=env, capture_output=True, text=True, check=False,
    )
    assert replay.returncode == 0, replay.stderr + "\n" + replay.stdout
    replay_summary = json.loads(replay.stdout)
    assert replay_summary["status"] == "succeeded"
    assert replay_summary["digital_twin_events"] == 1


def test_bcf_reader_uses_version_dispatch_loader_and_closes_package(tmp_path, monkeypatch):
    import sys
    import types
    from continuum_mcp.engineering_platform.adapters.bcf import BcfXmlAdapter

    package = tmp_path / "issues.bcf"
    package.write_bytes(b"synthetic-bcf-package-placeholder")
    topic = types.SimpleNamespace(title="Clash", description="Duct intersects beam",
                                  topic_status="Open", topic_type="Issue")
    handler = types.SimpleNamespace(topic=topic, comments=[object()], viewpoints=[object(), object()])
    opened = {"closed": False, "path": None}

    class LoadedPackage:
        topics = {"guid-1": handler}
        version = types.SimpleNamespace(version_id="3.0")
        project = types.SimpleNamespace(name="Demo")

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            opened["closed"] = True

    def load(path):
        opened["path"] = path
        return LoadedPackage()

    bcf_module = types.ModuleType("bcf.bcfxml")
    bcf_module.load = load
    monkeypatch.setitem(sys.modules, "bcf.bcfxml", bcf_module)
    adapter = object.__new__(BcfXmlAdapter)
    result = adapter.read_issue_package(package)

    assert opened["path"] == package
    assert opened["closed"] is True
    assert result["version"] == "3.0"
    assert result["project_name"] == "Demo"
    assert result["topics"] == [{"guid": "guid-1", "title": "Clash",
                                  "description": "Duct intersects beam", "status": "Open",
                                  "type": "Issue", "comment_count": 1, "viewpoint_count": 2}]
