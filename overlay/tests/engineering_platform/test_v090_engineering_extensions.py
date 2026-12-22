from __future__ import annotations

import math
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from continuum_mcp.engineering_platform.adapters.dxf import (
    expand_dxf_inserts, read_dxf_entities, sample_curve_entity)
from continuum_mcp.engineering_platform.stages.shell_fem import (
    Q4Plate, ShellNode, solve_mindlin_reissner_q4)
from continuum_mcp.engineering_platform.stages.three_phase_power import (
    PowerFlowConvergenceError, ThreePhaseBranch, ThreePhaseBus,
    solve_unbalanced_three_phase_power_flow)
from continuum_mcp.engineering_platform.stages.mep_networks import (
    PowerBus, PowerBranch, solve_balanced_ac_power_flow)
from continuum_mcp.engineering_platform.adapters.ifc_interop_lab import IfcInteropLab, probe_ifc_interop_lab
from continuum_mcp.engineering_platform.core.execution_runtime import (
    SQLiteProjectRuntime, StageSpec)


def _plate_mesh(n):
    nodes = [ShellNode(f"N{i}_{j}", i/n, j/n) for j in range(n+1) for i in range(n+1)]
    elements = []
    for j in range(n):
        for i in range(n):
            elements.append(Q4Plate(f"E{i}_{j}", (f"N{i}_{j}",f"N{i+1}_{j}",
                                                   f"N{i+1}_{j+1}",f"N{i}_{j+1}")))
    restraints = {node.id:(node.x_m in (0.0,1.0) or node.y_m in (0.0,1.0),False,False)
                  for node in nodes}
    pressures = {element.id:-1000.0 for element in elements}
    return nodes,elements,restraints,pressures


def _solve_plate(n):
    nodes,elements,restraints,pressures = _plate_mesh(n)
    return solve_mindlin_reissner_q4(nodes,elements,youngs_modulus_pa=30e9,
                                    poisson_ratio=0.2,thickness_m=0.15,
                                    restraints=restraints,element_pressure_n_m2=pressures)


def test_dxf_curve_sampling_is_tolerance_controlled_and_keeps_entity_identity(tmp_path):
    ezdxf = pytest.importorskip("ezdxf")
    doc = ezdxf.new("R2013")
    msp = doc.modelspace()
    arc = msp.add_arc((0,0),radius=10,start_angle=0,end_angle=180)
    path = tmp_path/"curve.dxf"; doc.saveas(path)
    drawing = read_dxf_entities(path)
    assert drawing.entities[0].entity_type == "ARC"
    sampled = sample_curve_entity(arc,max_chord_error=0.01)
    assert sampled.handle == arc.dxf.handle
    assert len(sampled.points) > 10
    assert sampled.points[0] == pytest.approx((10,0,0))
    assert sampled.points[-1] == pytest.approx((-10,0,0))
    circle=msp.add_circle((0,0),radius=3)
    ellipse=msp.add_ellipse((2,3),major_axis=(4,0),ratio=0.5)
    spline=msp.add_spline(fit_points=[(0,0),(1,2),(2,0),(3,1)])
    assert len(sample_curve_entity(circle,max_chord_error=.01).points)>10
    assert len(sample_curve_entity(ellipse,max_chord_error=.01).points)>10
    assert len(sample_curve_entity(spline,max_chord_error=.01).points)>4
    with pytest.raises(ValueError):
        sample_curve_entity(arc,max_chord_error=0)


def test_dxf_bulge_sampling_and_nested_insert_transform_preserve_source_insert(tmp_path):
    ezdxf = pytest.importorskip("ezdxf")
    doc = ezdxf.new("R2013")
    inner = doc.blocks.new("INNER")
    inner.add_line((0,0),(1,0))
    outer = doc.blocks.new("OUTER")
    outer.add_blockref("INNER",(0,0),dxfattribs={"rotation":90})
    insert = doc.modelspace().add_blockref("OUTER",(10,5))
    # A curved LWPOLYLINE segment must be converted into bounded-error samples.
    bulged = doc.modelspace().add_lwpolyline([(0,0,0,0,1),(2,0,0,0,0)])
    path = tmp_path/"nested.dxf"; doc.saveas(path)
    expanded = expand_dxf_inserts(path,max_depth=4)
    assert len(expanded) == 1
    assert expanded[0].source_insert_handle == insert.dxf.handle
    assert expanded[0].insert_path
    line = expanded[0].geometry
    assert line["start"] == pytest.approx((10,5,0))
    assert line["end"] == pytest.approx((10,6,0))
    reread = ezdxf.readfile(path)
    source_bulge = next(e for e in reread.modelspace() if e.dxftype()=="LWPOLYLINE")
    sampled = sample_curve_entity(source_bulge,max_chord_error=0.005)
    assert len(sampled.points) > 4
    assert sampled.points[0][:2] == pytest.approx((0,0))
    assert sampled.points[-1][:2] == pytest.approx((2,0))
    assert bulged.dxf.handle


def test_dxf_insert_depth_limit_fails_closed(tmp_path):
    ezdxf = pytest.importorskip("ezdxf")
    doc = ezdxf.new("R2013")
    b2 = doc.blocks.new("B2"); b2.add_line((0,0),(1,0))
    b1 = doc.blocks.new("B1"); b1.add_blockref("B2",(0,0))
    doc.modelspace().add_blockref("B1",(0,0))
    path=tmp_path/"deep.dxf"; doc.saveas(path)
    with pytest.raises(ValueError,match="max_depth"):
        expand_dxf_inserts(path,max_depth=1)


def test_dxf_recursive_block_reference_is_rejected(tmp_path):
    ezdxf = pytest.importorskip("ezdxf")
    doc=ezdxf.new("R2013")
    block_a=doc.blocks.new("CYCLE_A")
    block_b=doc.blocks.new("CYCLE_B")
    block_a.add_blockref("CYCLE_B",(0,0))
    block_b.add_blockref("CYCLE_A",(0,0))
    doc.modelspace().add_blockref("CYCLE_A",(0,0))
    path=tmp_path/"cycle.dxf"; doc.saveas(path)
    with pytest.raises(ValueError,match="recursive block"):
        expand_dxf_inserts(path,max_depth=5)


def test_mindlin_reissner_q4_simply_supported_mesh_refinement_and_equilibrium():
    coarse = _solve_plate(2)
    refined = _solve_plate(4)
    finest = _solve_plate(8)
    assert coarse["global_equilibrium_passed"]
    assert refined["global_equilibrium_passed"]
    assert finest["global_equilibrium_passed"]
    assert coarse["max_abs_displacement_m"] > 0
    # Deflection approaches a stable value under refinement for this fixed benchmark.
    assert abs(finest["max_abs_displacement_m"]-refined["max_abs_displacement_m"]) < \
           abs(refined["max_abs_displacement_m"]-coarse["max_abs_displacement_m"])
    assert finest["equilibrium"]["force_z_residual_N"] == pytest.approx(0,abs=1e-8)
    assert len(finest["element_results"]) == 64
    assert "MITC4" in finest["integration"]["transverse_shear"]
    assert len(finest["element_results"][0]["mean_shear_resultants_N_per_m"])==2


def test_mindlin_q4_thin_plate_matches_independent_navier_series_reference():
    # Simply-supported square plate, uniform load; thin limit compared to the
    # independent Kirchhoff/Navier double Fourier series at the plate centre.
    nodes,elements,restraints,_ = _plate_mesh(8)
    thickness=0.03; young=30e9; poisson=.2; pressure=-1000.0; side=1.0
    pressures={element.id:pressure for element in elements}
    result=solve_mindlin_reissner_q4(nodes,elements,youngs_modulus_pa=young,
        poisson_ratio=poisson,thickness_m=thickness,restraints=restraints,
        element_pressure_n_m2=pressures)
    series=0.0
    for m in range(1,101,2):
        for n in range(1,101,2):
            series += ((-1)**((m-1)//2+(n-1)//2))/(m*n*(m*m+n*n)**2)
    rigidity=young*thickness**3/(12*(1-poisson**2))
    reference=16*abs(pressure)*side**4/(math.pi**6*rigidity)*series
    assert result["max_abs_displacement_m"] == pytest.approx(reference,rel=.015)
    assert result["global_equilibrium_passed"]


def test_mindlin_reissner_q4_cantilever_reacts_load_and_rejects_invalid_mesh():
    nodes,elements,_,_ = _plate_mesh(2)
    # Cantilever: clamp x=0, leave all other DOFs free and apply a vertical tip load.
    restraints = {node.id:(True,True,True) for node in nodes if node.x_m==0}
    result = solve_mindlin_reissner_q4(nodes,elements,youngs_modulus_pa=30e9,
        poisson_ratio=.2,thickness_m=.15,restraints=restraints,
        nodal_loads={"N2_1":(1000,0,0)})
    assert result["global_equilibrium_passed"]
    assert result["displacements"]["N2_1"][0] > 0
    bad_nodes=[ShellNode("a",0,0),ShellNode("b",1,0),ShellNode("c",2,0),ShellNode("d",3,0)]
    with pytest.raises(ValueError,match="inverted, degenerate"):
        solve_mindlin_reissner_q4(bad_nodes,[Q4Plate("bad",("a","b","c","d"))],
            youngs_modulus_pa=1e9,poisson_ratio=.2,thickness_m=.1,
            restraints={k:(True,True,True) for k in ("a","b","c")})


def _phase_z(mutual=0.0):
    return ((0.01+0.05j,mutual+0j,mutual+0j),
            (mutual+0j,0.01+0.05j,mutual+0j),
            (mutual+0j,mutual+0j,0.01+0.05j))


def test_unbalanced_three_phase_solver_balanced_limit_and_losses():
    buses=[ThreePhaseBus("S","slack"),ThreePhaseBus("L","pq",(.10+.03j,)*3)]
    branches=[ThreePhaseBranch("L1","S","L",_phase_z())]
    result=solve_unbalanced_three_phase_power_flow(buses,branches,base_mva=1.0)
    phases=result["buses"]["L"]["phases"]
    mags=[phases[p]["voltage_pu"] for p in "ABC"]
    angles=[phases[p]["angle_deg"] for p in "ABC"]
    assert max(mags)-min(mags) < 1e-9
    assert (angles[1]-angles[0]) == pytest.approx(-120,abs=1e-7)
    assert (angles[2]-angles[0]) == pytest.approx(120,abs=1e-7)
    assert result["total_real_losses_mw"] > 0
    assert result["total_real_load_mw"] == pytest.approx(0.1,abs=1e-8)
    assert result["real_power_balance_residual_pu"] == pytest.approx(0,abs=1e-8)
    assert result["buses"]["L"]["voltage_unbalance_factor_percent"] < 1e-8
    # Independent balanced positive-sequence limit from the v0.8.0 AC solver.
    reference=solve_balanced_ac_power_flow(
        [PowerBus("S","slack"),PowerBus("L","pq",p_load_mw=.1,q_load_mvar=.03)],
        [PowerBranch("L1","S","L",.01,.05)],base_mva=1.0)
    assert mags[0] == pytest.approx(reference["buses"]["L"]["voltage_pu"],rel=1e-8)


def test_unbalanced_load_and_mutual_coupling_change_phase_voltages():
    buses=[ThreePhaseBus("S","slack"),ThreePhaseBus("L","pq",(.18+.06j,.04+.01j,.09+.02j))]
    uncoupled=solve_unbalanced_three_phase_power_flow(buses,[ThreePhaseBranch("X","S","L",_phase_z())],base_mva=1)
    coupled=solve_unbalanced_three_phase_power_flow(buses,[ThreePhaseBranch("X","S","L",_phase_z(.002+0.004j))],base_mva=1)
    mags=[uncoupled["buses"]["L"]["phases"][p]["voltage_pu"] for p in "ABC"]
    assert max(mags)-min(mags) > 1e-4
    assert uncoupled["buses"]["L"]["voltage_unbalance_factor_percent"] > 0.01
    coupled_mags=[coupled["buses"]["L"]["phases"][p]["voltage_pu"] for p in "ABC"]
    assert coupled_mags != pytest.approx(mags,abs=1e-8)
    assert coupled["model"]["mutual_coupling"] is True


def test_three_phase_solver_rejects_singular_disconnected_and_nonconvergent_cases():
    singular=((1+0j,1+0j,0j),(1+0j,1+0j,0j),(0j,0j,1+0j))
    with pytest.raises(ValueError,match="singular or ill-conditioned"):
        solve_unbalanced_three_phase_power_flow(
            [ThreePhaseBus("S","slack"),ThreePhaseBus("L","pq",(.01j,)*3)],
            [ThreePhaseBranch("X","S","L",singular)],base_mva=1)
    active_resistance=((-.01+.05j,0j,0j),(0j,.01+.05j,0j),(0j,0j,.01+.05j))
    with pytest.raises(ValueError,match="positive semidefinite"):
        solve_unbalanced_three_phase_power_flow(
            [ThreePhaseBus("S","slack"),ThreePhaseBus("L","pq",(.01j,)*3)],
            [ThreePhaseBranch("X","S","L",active_resistance)],base_mva=1)
    with pytest.raises(ValueError,match="connected"):
        solve_unbalanced_three_phase_power_flow(
            [ThreePhaseBus("S","slack"),ThreePhaseBus("L","pq"),ThreePhaseBus("X","pq")],
            [ThreePhaseBranch("X1","S","L",_phase_z())],base_mva=1)
    with pytest.raises(PowerFlowConvergenceError):
        solve_unbalanced_three_phase_power_flow(
            [ThreePhaseBus("S","slack"),ThreePhaseBus("L","pq",(.7+.35j,.7+.35j,.7+.35j))],
            [ThreePhaseBranch("X","S","L",_phase_z(.001))],base_mva=1,
            max_iterations=1,tolerance=1e-12)


def test_ifc_interop_probe_is_explicit_about_optional_dependencies():
    result=probe_ifc_interop_lab()
    assert result["certification"] == "not_claimed"
    assert set(result["dependencies"]) == {"ifcopenshell","ifctester","openpyxl"}
    # This environment's IFC native engine is known to be unavailable; no mock is presented as native validation.
    if not result["dependencies"]["ifcopenshell"]["available"]:
        from tempfile import NamedTemporaryFile
        with NamedTemporaryFile(suffix=".ifc") as source:
            with pytest.raises(RuntimeError,match="ifcopenshell"):
                IfcInteropLab().inspect_ifc(source.name)


def test_cobie_workbook_contract_validation_reports_required_columns_and_values(tmp_path):
    openpyxl=pytest.importorskip("openpyxl")
    path=tmp_path/"cobie.xlsx"
    workbook=openpyxl.Workbook(); sheet=workbook.active; sheet.title="Component"
    sheet.append(["Name","AssetIdentifier","Status"])
    sheet.append(["Pump 01","GID-01","Active"])
    sheet.append(["Fan 02",None,"Unknown"])
    workbook.save(path)
    contract={"sheets":{"Component":{"required_columns":["Name","AssetIdentifier","Status"],
              "required_nonempty":["AssetIdentifier"],"allowed_values":{"Status":["Active","Inactive"]}}}}
    result=IfcInteropLab.validate_cobie_workbook(path,contract)
    assert not result["passed"]
    assert any("blank" in error for error in result["errors"])
    assert any("outside the contract" in error for error in result["errors"])
    workbook.close()


def test_runtime_dag_cache_invalidation_and_durable_event_history(tmp_path):
    db=tmp_path/"runtime.sqlite"
    runtime=SQLiteProjectRuntime(db,project_id="P1")
    calls={"source":0,"consumer":0}
    def source(payload,ctx):
        calls["source"]+=1
        return {"value":payload["inputs"]["value"]}
    def consumer(payload,ctx):
        calls["consumer"]+=1
        return {"total":payload["dependencies"]["source"]["value"]+payload["inputs"]["add"]}
    runtime.register_executor("source",source); runtime.register_executor("consumer",consumer)
    plan=[StageSpec("source","source","1",inputs={"value":10}),
          StageSpec("consumer","consumer","1",dependencies=("source",),inputs={"add":5})]
    assert runtime.create_run("R1",plan)["status"] == "pending"
    assert runtime.execute("R1")["status"] == "completed"
    outputs={stage["stage_id"]:stage["output"] for stage in runtime.get_run("R1")["stages"]}
    assert outputs["consumer"] == {"total":15}
    runtime.create_run("R2",plan)
    assert runtime.execute("R2")["status"] == "completed"
    assert calls == {"source":1,"consumer":1}  # both stages served from the persistent content cache
    events=runtime.event_history("R2")
    assert any(event["event_type"]=="cache_hit" for event in events)
    changed=[StageSpec("source","source","1",inputs={"value":11}),
             StageSpec("consumer","consumer","1",dependencies=("source",),inputs={"add":5})]
    runtime.create_run("R3",changed); runtime.execute("R3")
    assert calls == {"source":2,"consumer":2}  # changed input invalidates the content-addressed chain


def test_runtime_isolates_failures_blocks_only_dependents_and_retries(tmp_path):
    runtime=SQLiteProjectRuntime(tmp_path/"failure.sqlite",project_id="P")
    def fail(payload,ctx): raise RuntimeError("deliberate stage failure")
    runtime.register_executor("fail",fail)
    runtime.register_executor("ok",lambda payload,ctx:{"ok":True})
    runtime.register_executor("join",lambda payload,ctx:{"joined":True})
    runtime.create_run("F",[
        StageSpec("bad","fail","1"),StageSpec("dependent","join","1",dependencies=("bad",)),
        StageSpec("independent","ok","1")])
    result=runtime.execute("F")
    status={stage["stage_id"]:stage["status"] for stage in result["stages"]}
    assert result["status"]=="failed"
    assert status=={"bad":"failed","dependent":"blocked","independent":"succeeded"}


def test_runtime_manual_retry_requeues_blocked_descendants(tmp_path):
    runtime=SQLiteProjectRuntime(tmp_path/"retry.sqlite",project_id="P")
    attempts={"count":0}
    def unstable(payload,ctx):
        attempts["count"]+=1
        if attempts["count"]==1:
            raise RuntimeError("temporary failure")
        return {"ready":True}
    runtime.register_executor("unstable",unstable)
    runtime.register_executor("downstream",lambda payload,ctx:{"consumed":payload["dependencies"]["root"]["ready"]})
    runtime.create_run("R",[StageSpec("root","unstable","1"),
                             StageSpec("child","downstream","1",dependencies=("root",))])
    assert runtime.execute("R")["status"]=="failed"
    runtime.retry_failed("R",stage_ids=["root"])
    assert runtime.execute("R")["status"]=="completed"
    states={s["stage_id"]:s["status"] for s in runtime.get_run("R")["stages"]}
    assert states=={"child":"succeeded","root":"succeeded"}


def test_runtime_approval_gate_and_interrupted_run_recovery(tmp_path):
    db=tmp_path/"approval.sqlite"
    runtime=SQLiteProjectRuntime(db,project_id="P")
    calls=[]
    runtime.register_executor("design",lambda payload,ctx:(calls.append(ctx.idempotency_key) or {"approved":True}))
    runtime.create_run("A",[StageSpec("design","design","1",approval_required=True)])
    assert runtime.execute("A")["status"]=="awaiting_approval"
    assert not calls
    with pytest.raises(ValueError,match="approver"):
        runtime.approve_stage("A","design",approver="",reason="reviewed",evidence_id="E1")
    runtime.approve_stage("A","design",approver="Engineer A",reason="Reviewed package",evidence_id="E1")
    assert runtime.execute("A")["status"]=="completed"
    # Simulate process termination after a stage moved to 'running'.
    runtime.create_run("B",[StageSpec("design","design","1")])
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE project_stages SET status='running' WHERE project_id='P' AND run_id='B' AND stage_id='design'")
    recovered=SQLiteProjectRuntime(db,project_id="P")
    assert recovered.get_run("B")["stages"][0]["status"]=="pending"
    assert any(e["event_type"]=="interrupted_run_recovered" for e in recovered.event_history("B"))
    assert recovered.execute("B")["status"]=="completed"


def test_runtime_cache_corruption_is_detected_and_recomputed(tmp_path):
    db=tmp_path/"tamper.sqlite"
    runtime=SQLiteProjectRuntime(db,project_id="P")
    calls={"n":0}
    def work(payload,ctx):
        calls["n"]+=1
        return {"result":42}
    runtime.register_executor("work",work)
    spec=[StageSpec("work","work","1")]
    runtime.create_run("A",spec); runtime.execute("A")
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE stage_content_cache SET output_json='not-json'")
    runtime.create_run("B",spec)
    assert runtime.execute("B")["status"]=="completed"
    assert calls["n"]==2
    assert any(event["event_type"]=="cache_integrity_failure" for event in runtime.event_history("B"))


def test_runtime_atomic_stage_claim_prevents_duplicate_worker_execution(tmp_path):
    db=tmp_path/"concurrent.sqlite"
    first=SQLiteProjectRuntime(db,project_id="P")
    second=SQLiteProjectRuntime(db,project_id="P")
    calls={"n":0}; lock=threading.Lock()
    def slow_work(payload,ctx):
        with lock: calls["n"]+=1
        time.sleep(.15)
        return {"done":True}
    first.register_executor("slow",slow_work); second.register_executor("slow",slow_work)
    spec=[StageSpec("slow","slow","1")]
    first.create_run("R",spec)
    barrier=threading.Barrier(2); results=[]
    def run(runtime):
        barrier.wait(); results.append(runtime.execute("R")["status"])
    t1=threading.Thread(target=run,args=(first,)); t2=threading.Thread(target=run,args=(second,))
    t1.start(); t2.start(); t1.join(timeout=5); t2.join(timeout=5)
    assert not t1.is_alive() and not t2.is_alive()
    assert calls["n"]==1
    assert first.get_run("R")["status"]=="completed"


def test_runtime_rejects_cycle_and_changed_immutable_run_plan(tmp_path):
    runtime=SQLiteProjectRuntime(tmp_path/"invalid.sqlite",project_id="P")
    with pytest.raises(ValueError,match="cycle"):
        runtime.create_run("C",[StageSpec("a","a","1",dependencies=("b",)),
                                StageSpec("b","b","1",dependencies=("a",))])
    runtime.create_run("R",[StageSpec("a","a","1",inputs={"x":1})])
    with pytest.raises(ValueError,match="different immutable plan"):
        runtime.create_run("R",[StageSpec("a","a","1",inputs={"x":2})])
