from datetime import date
import json

import pytest

from continuum_mcp.engineering_platform.core.bim_lifecycle import (
    SevenStageBIMLifecycle, STAGE_IDS, STAGE_DEPENDENCIES,
)


def _payloads():
    return {
        "site_survey": {
            "horizontal_crs": "EPSG:32636", "vertical_datum": "project-benchmark-01",
            "max_horizontal_accuracy": 0.05,
            "control_points": [{"id":"CP-01","x":500000,"y":3400000,"z":12.5,
                                "crs":"EPSG:32636","horizontal_accuracy":0.01,"vertical_accuracy":0.02}],
            "boundary_xy": [[0,0],[10000,0],[10000,8000],[0,8000]],
            "alignment_xy": [[0,0],[3000,0],[6000,4000]],
        },
        "architecture": {
            "walls": [{"id":"W-01","axis":[[0,0,0],[5000,0,0]],"base_z_mm":0,
                       "height_mm":3000,"level_id":"L00",
                       "layers":[{"material_id":"brick","thickness_mm":200,"function":"core"}]}],
            "openings": [{"id":"D-01","host_wall_id":"W-01","centre_station_mm":1500,
                           "width_mm":900,"sill_mm":0,"head_mm":2100,"kind":"door"}],
            "spaces": [{"id":"ROOM-01","polygon_xy":[[0,0],[5000,0],[5000,4000],[0,4000]],
                        "level_id":"L00","name":"Office"}],
        },
        "structural": {
            "frame": {"nodes":[{"id":"N1","x":0,"y":0},{"id":"N2","x":4,"y":0}],
                      "members":[{"id":"B1","start":"N1","end":"N2","elastic_modulus":200e9,
                                  "area":0.01,"second_moment":1e-4}],
                      "supports":["N1"],"loads":[{"node_id":"N2","fy":-1000}]}
        },
        "mep": {
            "edges":[{"id":"CHW-01","start":"P-01","end":"AHU-01","system_id":"CHW","discipline":"mechanical"}],
            "declared_nodes":["P-01","AHU-01"],
            "boxes":[{"id":"DUCT-01","minimum":[0,0,0],"maximum":[100,100,100],"discipline":"mechanical"},
                     {"id":"BEAM-01","minimum":[200,0,0],"maximum":[300,100,100],"discipline":"structure"}],
            "segments":[{"id":"PIPE-01","start":[0,0,0],"end":[1000,0,0],"radius":25,"discipline":"mechanical","system_id":"CHW"}],
            "pipes":[{"id":"CHW-01","flow_m3_s":0.002,"diameter_m":0.05,"length_m":30,"roughness_m":0.000045}],
        },
        "bim_exchange": {
            "elements":[{"id":"W-01","properties":{"FireRating":"2HR"},"source_refs":["survey-source"]}],
            "requirements":[{"name":"Wall fire rating","property_name":"FireRating","required":True,
                              "allowed_values":["1HR","2HR","3HR"]}],
        },
        "construction_delivery": {
            "qto_elements":[{"id":"W-01","kind":"wall","properties":{"length":5,"height":3,"thickness":0.2},
                              "evidence_ids":["design-source-r1"]}],
            "quantity_rules":[{"id":"QTO-WALL-VOL","element_kind":"wall","output_name":"gross_volume",
                                "method":"rectangular_volume","unit":"m3","property_names":["length","height","thickness"]}],
            "project_start":"2026-12-28",
            "activities":[{"id":"A-FOUNDATION","duration":3},{"id":"B-FRAME","duration":5,"predecessors":["A-FOUNDATION"]},
                           {"id":"C-MEP-ROUGHIN","duration":4,"predecessors":["B-FRAME"]}],
            "calendar":{"working_weekdays":[0,1,2,3,4,5],"calendar_id":"site-six-day"},
        },
        "digital_twin": {
            "asset_ids":["AHU-01"],"allowed_metrics":["supply_air_temp"],
            "telemetry_points":[{"asset_id":"AHU-01","metric":"supply_air_temp","value":17.5,"unit":"degC",
                                  "timestamp":"2026-12-22T10:00:00+02:00","quality":"good"}],
        },
    }


def test_seven_stage_workflow_executes_all_domains_and_returns_review_boundary(tmp_path):
    workflow = SevenStageBIMLifecycle(tmp_path / "runtime.sqlite", project_id="P-001")
    workflow.create_run("RUN-001", _payloads())
    run = workflow.execute("RUN-001")
    report = workflow.report("RUN-001")
    assert run["status"] == "completed"
    assert [s["stage_id"] for s in report["stages"]] == list(STAGE_IDS)
    assert all(s["status"] == "succeeded" for s in report["stages"])
    assert report["acceptance"] == "software_checks_complete_professional_review_required"
    assert report["professional_engineering_approval"] is False
    assert report["production_certification"] is False
    assert report["stages"][1]["output"]["metrics"]["wall_net_volume_mm3"] == pytest.approx(2.622e9)
    assert report["stages"][2]["output"]["metrics"]["equilibrium"]["equilibrium_passed"] is True
    assert report["stages"][5]["output"]["metrics"]["schedule"]["critical_path"] == ["A-FOUNDATION","B-FRAME","C-MEP-ROUGHIN"]
    assert report["stages"][6]["output"]["metrics"]["telemetry_points_checked"] == 1
    assert len(report["event_history"]) >= 14


def test_human_approval_gate_pauses_downstream_and_resumes(tmp_path):
    workflow = SevenStageBIMLifecycle(tmp_path / "runtime.sqlite", project_id="P-APPROVAL")
    workflow.create_run("RUN", _payloads(), approval_required_stages=(STAGE_IDS[2],))
    first = workflow.execute("RUN")
    assert first["status"] == "awaiting_approval"
    report = workflow.report("RUN")
    stage3 = next(x for x in report["stages"] if x["stage_id"] == STAGE_IDS[2])
    assert stage3["status"] == "awaiting_approval"
    workflow.approve("RUN", STAGE_IDS[2], approver="reviewer-01", reason="Analytical model reviewed",
                     evidence_id="review-record-001")
    final = workflow.execute("RUN")
    assert final["status"] == "completed"
    report = workflow.report("RUN")
    stage3 = next(x for x in report["stages"] if x["stage_id"] == STAGE_IDS[2])
    assert stage3["approved"] is True
    assert stage3["approval_evidence"] == "review-record-001"


def test_stage_failure_blocks_only_its_dependency_descendants(tmp_path):
    workflow = SevenStageBIMLifecycle(tmp_path / "runtime.sqlite", project_id="P-FAIL")
    payloads = _payloads()
    payloads["architecture"]["walls"][0]["layers"] = []
    workflow.create_run("RUN", payloads)
    run = workflow.execute("RUN")
    statuses = {x["stage_id"]:x["status"] for x in run["stages"]}
    assert statuses[STAGE_IDS[0]] == "succeeded"
    assert statuses[STAGE_IDS[1]] == "failed"
    assert statuses[STAGE_IDS[2]] == "blocked"
    assert statuses[STAGE_IDS[3]] == "blocked"


def test_content_cache_is_reused_across_identical_runs(tmp_path):
    workflow = SevenStageBIMLifecycle(tmp_path / "runtime.sqlite", project_id="P-CACHE")
    payload = _payloads()
    workflow.create_run("RUN-1", payload)
    workflow.execute("RUN-1")
    workflow.create_run("RUN-2", payload)
    workflow.execute("RUN-2")
    history = workflow.runtime.event_history("RUN-2")
    assert sum(e["event_type"] == "cache_hit" for e in history) == len(STAGE_IDS)


def test_input_payload_rejects_nonfinite_data_and_unknown_sections(tmp_path):
    workflow = SevenStageBIMLifecycle(tmp_path / "runtime.sqlite", project_id="P-INPUT")
    with pytest.raises(ValueError):
        workflow.create_run("BAD", {"site_survey":{"boundary_xy":[[0,0],[1,0],[1,float("nan")]]}})
    with pytest.raises(ValueError):
        workflow.create_run("BAD-2", {"mystery":{}})


def test_dependencies_are_explicit_and_acyclic():
    assert STAGE_DEPENDENCIES[STAGE_IDS[0]] == ()
    assert STAGE_IDS[1] in STAGE_DEPENDENCIES[STAGE_IDS[2]]
    assert STAGE_IDS[4] in STAGE_DEPENDENCIES[STAGE_IDS[5]]
    assert STAGE_IDS[5] in STAGE_DEPENDENCIES[STAGE_IDS[6]]


def test_quality_gate_failure_prevents_downstream_bim_exchange(tmp_path):
    workflow = SevenStageBIMLifecycle(tmp_path / "runtime.sqlite", project_id="P-GATE")
    payloads = _payloads()
    payloads["mep"]["boxes"] = [
        {"id":"DUCT-CLASH","minimum":[0,0,0],"maximum":[100,100,100],"discipline":"mechanical"},
        {"id":"BEAM-CLASH","minimum":[50,50,50],"maximum":[150,150,150],"discipline":"structure"},
    ]
    workflow.create_run("RUN", payloads)
    run = workflow.execute("RUN")
    report = workflow.report("RUN")
    mep = next(s for s in report["stages"] if s["stage_id"] == STAGE_IDS[3])
    exchange = next(s for s in report["stages"] if s["stage_id"] == STAGE_IDS[4])
    construction = next(s for s in report["stages"] if s["stage_id"] == STAGE_IDS[5])
    assert mep["quality_gate"] == "failed"
    assert "MEP_AABB_CROSS_DISCIPLINE_CLASHES" in mep["output"]["findings"]
    assert exchange["status"] == "failed"
    assert construction["status"] == "blocked"
    assert report["acceptance"] == "quality_gate_failed"
    assert STAGE_IDS[3] in report["quality_gate_failures"]


def test_stage_outputs_record_immutable_dependency_digests(tmp_path):
    workflow = SevenStageBIMLifecycle(tmp_path / "runtime.sqlite", project_id="P-CHAIN")
    workflow.create_run("RUN", _payloads())
    workflow.execute("RUN")
    report = workflow.report("RUN")
    by_id = {s["stage_id"]: s for s in report["stages"]}
    site_digest = by_id[STAGE_IDS[0]]["output_digest"]
    assert by_id[STAGE_IDS[1]]["output"]["dependency_digests"][STAGE_IDS[0]] == site_digest
    assert by_id[STAGE_IDS[2]]["output"]["dependency_digests"][STAGE_IDS[1]] == by_id[STAGE_IDS[1]]["output_digest"]
    assert by_id[STAGE_IDS[6]]["output"]["dependency_digests"][STAGE_IDS[5]] == by_id[STAGE_IDS[5]]["output_digest"]


def test_site_stage_applies_explicit_proj_crs_transform_and_records_digest(tmp_path):
    workflow = SevenStageBIMLifecycle(tmp_path / "runtime.sqlite", project_id="P-PROJ")
    payloads = _payloads()
    payloads["site_survey"]["horizontal_crs"] = "EPSG:32636"
    payloads["site_survey"]["control_points"] = [
        {"id":"CP-01","x":31.0,"y":30.0,"z":12.5,"crs":"EPSG:4326",
         "horizontal_accuracy":0.01,"vertical_accuracy":0.02}
    ]
    payloads["site_survey"]["coordinate_transformation"] = {
        "source_crs":"EPSG:4326","target_crs":"EPSG:32636","max_accuracy_m":0.01
    }
    workflow.create_run("RUN", payloads)
    workflow.execute("RUN")
    site = workflow.report("RUN")["stages"][0]["output"]
    proj = site["metrics"]["proj_transformation"]
    assert proj["best_operation_available"] is True
    assert proj["ballpark_allowed"] is False
    assert proj["point_count"] == 1
    assert len(proj["transformation_digest"]) == 64
    assert site["metrics"]["horizontal_crs"] == "EPSG:32636"


def test_mep_stage_executes_unbalanced_three_phase_power_flow_and_tracks_losses(tmp_path):
    workflow = SevenStageBIMLifecycle(tmp_path / "runtime.sqlite", project_id="P-ABC")
    payloads = _payloads()
    payloads["mep"]["three_phase"] = {
        "base_mva": 1.0,
        "buses": [
            {"id":"SLACK","kind":"slack"},
            {"id":"LOAD","kind":"pq","load_pu":[[0.01,0.002],[0.008,0.001],[0.012,0.003]]},
        ],
        "branches": [{"id":"LINE-01","start":"SLACK","end":"LOAD","z_abc_pu":[
            [[0.01,0.02],[0.001,0.002],[0.001,0.002]],
            [[0.001,0.002],[0.01,0.02],[0.001,0.002]],
            [[0.001,0.002],[0.001,0.002],[0.01,0.02]],
        ]}],
        "power_balance_tolerance_pu": 1e-8,
    }
    workflow.create_run("RUN", payloads)
    workflow.execute("RUN")
    mep = workflow.report("RUN")["stages"][3]["output"]["metrics"]["three_phase_power_flow"]
    assert mep["converged"] is True
    assert mep["total_real_losses_pu"] > 0
    assert abs(mep["real_power_balance_residual_pu"]) < 1e-8
    assert mep["model"]["mutual_coupling"] is True


def test_architecture_stage_regenerates_parametric_brep_and_maps_bodies_to_bim_elements(tmp_path):
    import hashlib
    from continuum_mcp.engineering_platform.core.parametric_model import ParametricDocument, ParametricFeature
    from continuum_mcp.engineering_platform.core.solid_model import SolidSource

    model = ParametricDocument("P-PARAM", "LOCAL-MM")
    model.register_source(SolidSource("design-r1", hashlib.sha256(b"parametric architecture").hexdigest(),
                                      "application/json", "r1"))
    model.add_feature(ParametricFeature("wall-feature", "box", "wall-body", "Parametric wall",
        {"dx_mm": 5000, "dy_mm": 200, "dz_mm": 3000}, source_refs=("design-r1",)))
    model.recompute()
    workflow = SevenStageBIMLifecycle(tmp_path / "runtime.sqlite", project_id="P-PARAM")
    payloads = _payloads()
    payloads["architecture"]["parametric_manifest"] = model.manifest()
    payloads["architecture"]["parametric_body_to_element"] = {"wall-body": "W-01"}
    payloads["construction_delivery"]["include_parametric_brep_volumes"] = True
    workflow.create_run("RUN", payloads)
    workflow.execute("RUN")
    architecture = workflow.report("RUN")["stages"][1]["output"]["metrics"]["native_parametric_brep"]
    assert architecture["performed"] is True
    assert architecture["body_count"] == 1
    assert architecture["volumes_mm3"]["wall-body"] == pytest.approx(3.0e9)
    assert architecture["brep_integrity_valid"] is True
    assert architecture["body_to_element_mapping"] == {"wall-body": "W-01"}
    report = workflow.report("RUN")
    exchange = report["stages"][4]["output"]["metrics"]
    assert exchange["parametric_bim_links_checked"] == 1
    assert exchange["parametric_bim_link_findings"] == []
    construction = report["stages"][5]["output"]["metrics"]
    assert construction["native_brep_quantity_count"] == 1
    native_qto = next(q for q in construction["quantities"] if q["method"] == "native_brep_volume")
    assert native_qto["element_id"] == "W-01"
    assert native_qto["value"] == pytest.approx(3.0e9)
    assert len(native_qto["source_evidence_ids"][0]) == 64


def test_structural_stage_integrates_mindlin_plate_and_tet4_solid_solvers(tmp_path):
    workflow = SevenStageBIMLifecycle(tmp_path / "runtime.sqlite", project_id="P-FEM-INTEGRATION")
    payloads = _payloads()
    payloads["structural"] = {
        "shell_plate": {
            "nodes": [{"id":f"N{i}_{j}","x_m":i/2,"y_m":j/2}
                      for j in range(3) for i in range(3)],
            "elements": [{"id":f"P{i}_{j}","nodes":[f"N{i}_{j}",f"N{i+1}_{j}",
                           f"N{i+1}_{j+1}",f"N{i}_{j+1}"]}
                         for j in range(2) for i in range(2)],
            "youngs_modulus_pa": 30e9, "poisson_ratio": 0.2, "thickness_m": 0.15,
            "restraints": {f"N{i}_{j}":[True,False,False] for j in range(3) for i in range(3)
                           if i in (0,2) or j in (0,2)},
            "element_pressure_n_m2": {f"P{i}_{j}":-1000.0 for j in range(2) for i in range(2)},
        },
        "solid_tet4": {
            "nodes": [
                {"id":"A","x_m":0,"y_m":0,"z_m":0}, {"id":"B","x_m":1,"y_m":0,"z_m":0},
                {"id":"C","x_m":0,"y_m":1,"z_m":0}, {"id":"D","x_m":0,"y_m":0,"z_m":1},
            ],
            "elements": [{"id":"T1","nodes":["A","B","C","D"]}],
            "youngs_modulus_pa":200e9, "poisson_ratio":0.3, "density_kg_m3":7850,
            "restraints": {k:[True,True,True] for k in ("A","B","C")},
            "loads_n":{"D":[0,0,-1000]},
        },
    }
    workflow.create_run("RUN", payloads)
    workflow.execute("RUN")
    structural = workflow.report("RUN")["stages"][2]["output"]["metrics"]
    assert structural["shell_plate_analysis"]["global_equilibrium_passed"] is True
    assert structural["shell_plate_analysis"]["max_abs_displacement_m"] > 0
    assert structural["solid_tet4_analysis"]["global_force_balance_passed"] is True
    assert structural["solid_tet4_analysis"]["element_results"][0]["von_mises_pa"] > 0


def test_parametric_manifest_file_content_is_part_of_runtime_cache_key(tmp_path):
    import hashlib
    import json
    from continuum_mcp.engineering_platform.core.parametric_model import ParametricDocument, ParametricFeature
    from continuum_mcp.engineering_platform.core.solid_model import SolidSource

    model = ParametricDocument("P-PATH", "LOCAL-MM")
    model.register_source(SolidSource("src", hashlib.sha256(b"source").hexdigest(), "application/json", "r1"))
    model.add_feature(ParametricFeature("wall", "box", "wall", "Wall",
        {"dx_mm": 1000, "dy_mm": 200, "dz_mm": 3000}, source_refs=("src",)))
    manifest_path = tmp_path / "parametric.json"
    manifest_path.write_text(json.dumps(model.manifest()), encoding="utf-8")
    workflow = SevenStageBIMLifecycle(tmp_path / "runtime.sqlite", project_id="P-PATH")
    payloads = _payloads()
    payloads["architecture"].pop("parametric_manifest", None)
    payloads["architecture"]["parametric_manifest_path"] = str(manifest_path)
    workflow.create_run("RUN-1", payloads)
    workflow.execute("RUN-1")
    first = workflow.report("RUN-1")["stages"][1]["output"]["metrics"]["native_parametric_brep"]["volumes_mm3"]["wall"]

    model.update_feature_parameters("wall", {"dx_mm": 2000})
    manifest_path.write_text(json.dumps(model.manifest()), encoding="utf-8")
    workflow.create_run("RUN-2", payloads)
    workflow.execute("RUN-2")
    second_report = workflow.report("RUN-2")
    second = second_report["stages"][1]["output"]["metrics"]["native_parametric_brep"]["volumes_mm3"]["wall"]
    assert first == pytest.approx(600e6)
    assert second == pytest.approx(1200e6)
    architecture_events = [e for e in second_report["event_history"]
                           if e.get("stage_id") == STAGE_IDS[1] and e["event_type"] == "cache_hit"]
    assert architecture_events == []


def test_bim_exchange_stage_invokes_native_ifc_authoring_adapter_when_provided(tmp_path):
    from types import SimpleNamespace
    from continuum_mcp.engineering_platform.adapters.ifc_authoring import IfcNativeAuthoring

    calls = []
    class FakeModel:
        schema = "IFC4X3_ADD2"
        def write(self, path):
            from pathlib import Path
            Path(path).write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="ascii")
    fake_model = FakeModel()
    def runner(usecase, *args, **kwargs):
        calls.append((usecase, args, kwargs))
        if usecase == "project.create_file": return fake_model
        if usecase == "root.create_entity":
            return SimpleNamespace(Name=kwargs.get("name"), Tag=None, Elevation=None)
        if usecase in {"unit.add_si_unit", "context.add_context", "pset.add_pset", "geometry.add_wall_representation"}:
            return SimpleNamespace(usecase=usecase)
        return None
    factory = lambda: IfcNativeAuthoring(api_runner=runner, ifcopenshell_module=object())
    workflow = SevenStageBIMLifecycle(tmp_path / "runtime.sqlite", project_id="P-IFC-AUTHORING",
                                     ifc_authoring_factory=factory)
    payloads = _payloads()
    payloads["bim_exchange"]["ifc_authoring"] = {
        "project_name":"P-IFC-AUTHORING", "site_name":"Site", "building_name":"Building",
        "storey_name":"Ground", "output_path":str(tmp_path / "authored.ifc"),
        "products":[{"ifc_class":"IfcWall","name":"W-01","tag":"W-01",
                      "wall_geometry":{"length_m":5,"height_m":3,"thickness_m":0.2}}],
    }
    workflow.create_run("RUN", payloads)
    workflow.execute("RUN")
    metrics = workflow.report("RUN")["stages"][4]["output"]["metrics"]
    assert metrics["ifc_native_authoring_performed"] is True
    assert metrics["ifc_native_authoring"]["schema"] == "IFC4X3_ADD2"
    assert metrics["ifc_native_authoring"]["products"] == 1
    assert (tmp_path / "authored.ifc").is_file()
    assert any(call[0] == "spatial.assign_container" for call in calls)
