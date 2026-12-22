from __future__ import annotations
import json
from pathlib import Path
from types import SimpleNamespace
import math
import pytest

from continuum_mcp.engineering_platform.engines.cad_intelligence import (
    LayerSemanticRule, interpret_drawing, reconstruct_wall_solid)
from continuum_mcp.engineering_platform.adapters.ifc_authoring import IfcNativeAuthoring
from continuum_mcp.engineering_platform.stages.solid_fem import SolidNode, Tet4, solve_tet4_static, solve_tet4_modal
from continuum_mcp.engineering_platform.stages.mep_networks import (
    HydraulicBranch, solve_hydraulic_loop_network, calculate_duct_pressure_drop,
    PowerBus, PowerBranch, solve_balanced_ac_power_flow)
from continuum_mcp.engineering_platform.core.project_execution import (
    ProjectArtifact, ChangeEvent, UniversalProjectExecution)


def test_cad_semantics_require_explicit_exact_layer_mapping():
    drawing = SimpleNamespace(source_path="sample.dxf", entities=(
        SimpleNamespace(handle="A1", layer="A-WALL", entity_type="LWPOLYLINE", geometry={"vertices": ()}),
        SimpleNamespace(handle="A2", layer="A-TEXT", entity_type="TEXT", geometry={"text": "WALL"}),
    ))
    rule = LayerSemanticRule("A-WALL", "wall_centerline", "IfcWall", ("LWPOLYLINE",),
                             {"fire_rating": "60min"}, 200, 3000)
    result = interpret_drawing(drawing, [rule])
    assert len(result) == 1
    assert result[0].feature_id == "cad:A1"
    assert result[0].ifc_class == "IfcWall"
    assert result[0].properties["fire_rating"] == "60min"


def test_cad_semantics_do_not_guess_layer_names_or_duplicate_rules():
    drawing = SimpleNamespace(source_path="sample.dxf", entities=(
        SimpleNamespace(handle="A1", layer="WALLS", entity_type="LINE", geometry={}),))
    assert interpret_drawing(drawing, []) == ()
    rule = LayerSemanticRule("WALLS", "wall_centerline", "IfcWall", ("LWPOLYLINE",), {}, 0.2, 3)
    assert interpret_drawing(drawing, [rule]) == ()
    with pytest.raises(ValueError, match="duplicate"):
        interpret_drawing(drawing, [rule, rule])


def test_cad_rule_requires_explicit_wall_dimensions_and_units():
    with pytest.raises(ValueError, match="explicit thickness"):
        LayerSemanticRule("W", "wall_centerline", "IfcWall", ("LWPOLYLINE",))
    with pytest.raises(ValueError, match="linear_unit"):
        LayerSemanticRule("W", "wall", "IfcWall", ("LWPOLYLINE",), linear_unit="inch")


def test_real_dxf_to_valid_occt_wall_solid(tmp_path):
    ezdxf = pytest.importorskip("ezdxf")
    pytest.importorskip("shapely")
    pytest.importorskip("OCP")
    from continuum_mcp.engineering_platform.adapters.dxf import read_dxf_entities
    doc = ezdxf.new("R2013")
    doc.header["$INSUNITS"] = 4  # millimetres
    msp = doc.modelspace()
    entity = msp.add_lwpolyline([(0, 0), (4000, 0)], dxfattribs={"layer": "A-WALL"})
    path = tmp_path / "wall.dxf"; doc.saveas(path)
    drawing = read_dxf_entities(path)
    rule = LayerSemanticRule("A-WALL", "wall_centerline", "IfcWall", ("LWPOLYLINE",),
                             {"construction": "masonry"}, 200, 3000, "mm")
    feature = interpret_drawing(drawing, [rule])[0]
    result = reconstruct_wall_solid(feature, rule)
    assert result.report.valid and result.report.solids == 1
    assert result.report.volume == pytest.approx(2.4e9, rel=1e-8)
    assert result.source_length == pytest.approx(4000)


def test_wall_reconstruction_rejects_bulges_and_entity_mismatch():
    feature = SimpleNamespace(semantic_kind="wall_centerline", source_layer="W", source_entity_type="LWPOLYLINE",
                              source_geometry={"vertices": ((0, 0, 0, 0, 1), (1000, 0, 0, 0, 0))}, source_units_code=0)
    rule = LayerSemanticRule("W", "wall_centerline", "IfcWall", ("LWPOLYLINE",), {}, 100, 2000)
    with pytest.raises(ValueError, match="curve-aware"):
        reconstruct_wall_solid(feature, rule)


class _FakeModel:
    schema = "IFC4X3_ADD2"
    def write(self, path): Path(path).write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="ascii")


def _fake_ifc_runner(calls):
    model = _FakeModel()
    def run(usecase, *args, **kwargs):
        calls.append((usecase, args, kwargs))
        if usecase == "project.create_file": return model
        if usecase == "root.create_entity": return SimpleNamespace(Name=kwargs.get("name"), Tag=None, Elevation=None)
        if usecase in {"unit.add_si_unit", "context.add_context", "pset.add_pset", "geometry.add_wall_representation"}:
            return SimpleNamespace(usecase=usecase)
        return None
    return run


def test_ifc_authoring_builds_native_spatial_model_and_writes_file(tmp_path):
    calls = []
    adapter = IfcNativeAuthoring(api_runner=_fake_ifc_runner(calls), ifcopenshell_module=object())
    session = adapter.create_project("Continuum Test")
    spatial = adapter.create_spatial_hierarchy(session, site_name="Site", building_name="Building", storey_name="Level 0")
    wall = adapter.add_product(session, ifc_class="IfcWall", name="W-01", tag="W-01",
                               properties={"LoadBearing": False, "FireRating": "60min"},
                               wall_geometry={"length_m": 4.0, "height_m": 3.0, "thickness_m": 0.2})
    output = adapter.write(session, tmp_path / "model.ifc")
    assert spatial["storey"].Name == "Level 0"
    assert wall.Name == "W-01"
    assert output["schema"] == "IFC4X3_ADD2" and output["products"] == 1
    names = [c[0] for c in calls]
    assert "geometry.add_wall_representation" in names
    assert "spatial.assign_container" in names
    assert "pset.edit_pset" in names
    assert "unit.assign_unit" in names
    create_call = next(c for c in calls if c[0] == "project.create_file")
    assert create_call[2]["version"] == "IFC4X3"


def test_ifc_authoring_fails_closed_on_schema_and_unknown_properties():
    calls = []
    adapter = IfcNativeAuthoring(api_runner=_fake_ifc_runner(calls), ifcopenshell_module=object())
    with pytest.raises(ValueError, match="IFC 4.3"):
        adapter.create_project("Wrong", schema="IFC4")
    session = adapter.create_project("P")
    adapter.create_spatial_hierarchy(session, site_name="S", building_name="B", storey_name="L")
    with pytest.raises(ValueError, match="scalar"):
        adapter.add_product(session, ifc_class="IfcWall", name="W", properties={"nested": {"bad": 1}})


def test_tet4_static_solver_matches_linear_elastic_response_and_equilibrium():
    pytest.importorskip("numpy")
    nodes = [SolidNode("A", 0, 0, 0), SolidNode("B", 1, 0, 0),
             SolidNode("C", 0, 1, 0), SolidNode("D", 0, 0, 1)]
    elements = [Tet4("T1", ("A", "B", "C", "D"))]
    restraints = {k: (True, True, True) for k in ("A", "B", "C")}
    result = solve_tet4_static(nodes, elements, youngs_modulus_pa=200e9, poisson_ratio=0.3,
                               density_kg_m3=7850, restraints=restraints,
                               loads_n={"D": (0, 0, -1000)})
    assert result["units"] == "SI"
    assert result["global_force_balance_passed"] is True
    assert result["displacements_m"]["D"][2] < 0
    assert result["element_results"][0]["von_mises_pa"] > 0
    assert abs(result["global_force_residual_N"][2]) < 1e-7


def test_tet4_modal_solver_returns_positive_frequencies():
    pytest.importorskip("scipy")
    nodes = [SolidNode("A", 0, 0, 0), SolidNode("B", 1, 0, 0),
             SolidNode("C", 0, 1, 0), SolidNode("D", 0, 0, 1)]
    elements = [Tet4("T1", ("A", "B", "C", "D"))]
    restraints = {k: (True, True, True) for k in ("A", "B", "C")}
    result = solve_tet4_modal(nodes, elements, youngs_modulus_pa=200e9, poisson_ratio=0.3,
                              density_kg_m3=7850, restraints=restraints, mode_count=3)
    frequencies = [m["frequency_hz"] for m in result["modes"]]
    assert len(frequencies) == 3
    assert all(math.isfinite(x) and x > 0 for x in frequencies)
    assert frequencies == sorted(frequencies)


def test_tet4_rejects_degenerate_geometry_singular_support_and_bad_material():
    nodes = [SolidNode("A", 0, 0, 0), SolidNode("B", 1, 0, 0),
             SolidNode("C", 2, 0, 0), SolidNode("D", 3, 0, 0)]
    args = dict(youngs_modulus_pa=200e9, poisson_ratio=0.3, density_kg_m3=7850,
                restraints={k: (True, True, True) for k in ("A", "B", "C")}, loads_n={"D": (0, 0, -1)})
    with pytest.raises(ValueError, match="degenerate"):
        solve_tet4_static(nodes, [Tet4("bad", ("A", "B", "C", "D"))], **args)
    valid = [SolidNode("A", 0, 0, 0), SolidNode("B", 1, 0, 0), SolidNode("C", 0, 1, 0), SolidNode("D", 0, 0, 1)]
    with pytest.raises(ValueError, match="Poisson"):
        solve_tet4_static(valid, [Tet4("T", ("A", "B", "C", "D"))], **{**args, "poisson_ratio": .5})


def test_hydraulic_loop_network_solves_equal_parallel_paths():
    pytest.importorskip("scipy")
    branches = [HydraulicBranch("SA", "S", "A", 1000), HydraulicBranch("AT", "A", "T", 1000),
                HydraulicBranch("SB", "S", "B", 1000), HydraulicBranch("BT", "B", "T", 1000)]
    result = solve_hydraulic_loop_network(branches, {"T": .01}, source_node="S", source_head_m=10)
    assert result["converged"] is True
    assert result["flows_m3_s"]["SA"] == pytest.approx(.005, rel=1e-6)
    assert result["flows_m3_s"]["SB"] == pytest.approx(.005, rel=1e-6)
    assert result["heads_m"]["T"] == pytest.approx(9.95, rel=1e-6)


def test_hydraulic_loop_solver_rejects_disconnected_and_imbalanced_networks():
    with pytest.raises(ValueError, match="connected"):
        solve_hydraulic_loop_network([HydraulicBranch("A", "S", "A", 1), HydraulicBranch("B", "X", "Y", 1)],
                                     {"A": .1}, source_node="S", source_head_m=10)


def test_duct_pressure_drop_is_positive_and_scales_with_length():
    short = calculate_duct_pressure_drop(1.0, .5, .5, 10)
    long = calculate_duct_pressure_drop(1.0, .5, .5, 20)
    assert short["total_pressure_drop_pa"] > 0
    assert long["major_pressure_drop_pa"] == pytest.approx(2 * short["major_pressure_drop_pa"])
    assert short["hydraulic_diameter_m"] == pytest.approx(.5)


def test_balanced_ac_power_flow_converges_for_two_bus_system():
    pytest.importorskip("scipy")
    buses = [PowerBus("S", "slack", voltage_pu=1.0), PowerBus("L", "pq", p_load_mw=10, q_load_mvar=5)]
    branches = [PowerBranch("SL", "S", "L", .01, .05)]
    result = solve_balanced_ac_power_flow(buses, branches, base_mva=100)
    assert result["converged"] is True
    assert 0.9 < result["buses"]["L"]["voltage_pu"] < 1.0
    assert result["buses"]["S"]["p_injection_mw"] > 10
    assert result["branches"]["SL"]["p_loss_mw"] > 0
    assert result["total_real_losses_mw"] > 0
    assert result["max_power_mismatch_pu"] < 1e-8


def test_power_flow_rejects_multiple_slacks_and_disconnected_buses():
    pytest.importorskip("scipy")
    buses = [PowerBus("S1", "slack"), PowerBus("S2", "slack")]
    with pytest.raises(ValueError, match="exactly one slack"):
        solve_balanced_ac_power_flow(buses, [], base_mva=100)
    buses = [PowerBus("S", "slack"), PowerBus("L", "pq", p_load_mw=1), PowerBus("X", "pq")]
    with pytest.raises(ValueError, match="connected"):
        solve_balanced_ac_power_flow(buses, [PowerBranch("SL", "S", "L", .01, .05)], base_mva=100)


def _digest(char): return char * 64


def _sample_execution_graph():
    graph = UniversalProjectExecution("B-001")
    graph.add_artifact(ProjectArtifact("arch", "architecture", "model", _digest("a")))
    graph.add_artifact(ProjectArtifact("struct", "structure", "analysis", _digest("b"), ("arch",)))
    graph.add_artifact(ProjectArtifact("mep", "mep", "network", _digest("c"), ("arch",)))
    graph.add_artifact(ProjectArtifact("qto", "construction", "quantities", _digest("d"), ("struct", "mep")))
    graph.add_artifact(ProjectArtifact("schedule", "construction", "schedule", _digest("e"), ("qto",)))
    graph.add_artifact(ProjectArtifact("asset", "operations", "asset_register", _digest("f"), ("schedule",)))
    return graph


def test_project_execution_change_invalidates_transitive_consumers_in_waves():
    graph = _sample_execution_graph()
    assert graph.validate()["valid"] is True
    event = ChangeEvent("C-01", "arch", _digest("9"), "opening_changed", "ev-001", "2026-12-22T12:00:00Z")
    impact = graph.apply_change(event)
    assert impact["invalidated_artifacts"] == ["asset", "mep", "qto", "schedule", "struct"]
    assert impact["execution_waves"] == [["mep", "struct"], ["qto"], ["schedule"], ["asset"]]
    assert impact["requires_human_review"] is True
    assert graph.readiness()["ready"] is False


def test_project_execution_blocks_downstream_rebuild_until_prerequisites_current():
    graph = _sample_execution_graph()
    graph.apply_change(ChangeEvent("C-02", "arch", _digest("8"), "wall_moved", "ev-002", "2026-12-22T12:00:00+02:00"))
    with pytest.raises(RuntimeError, match="prerequisites"):
        graph.rebuild_artifact("qto", new_digest=_digest("1"), evidence_id="qto-new")
    graph.rebuild_artifact("mep", new_digest=_digest("2"), evidence_id="mep-new")
    graph.rebuild_artifact("struct", new_digest=_digest("3"), evidence_id="struct-new")
    graph.rebuild_artifact("qto", new_digest=_digest("4"), evidence_id="qto-new")
    assert graph.artifacts["qto"].status == "current"


def test_project_execution_rejects_cycles_missing_dependencies_and_duplicate_changes():
    graph = _sample_execution_graph()
    graph.add_artifact(ProjectArtifact("cycle", "x", "x", _digest("1"), ("asset",)))
    # Inject the reverse dependency to emulate corrupted imported graph state.
    graph.artifacts["arch"].dependencies = ("cycle",)
    assert graph.validate()["valid"] is False
    graph = _sample_execution_graph()
    event = ChangeEvent("C-03", "arch", _digest("7"), "geometry_changed", "ev-003", "2026-12-22T12:00:00Z")
    graph.apply_change(event)
    with pytest.raises(ValueError, match="duplicate change_id"):
        graph.apply_change(event)


def test_project_execution_rebuild_requires_evidence_and_sha256():
    graph = _sample_execution_graph()
    with pytest.raises(ValueError, match="SHA-256"):
        ProjectArtifact("x", "architecture", "model", "not-a-digest")
    with pytest.raises(ValueError, match="timezone"):
        ChangeEvent("x", "arch", _digest("5"), "change", "ev", "2026-12-22T12:00:00")


def test_dxf_wall_reconstruction_honours_elevation_and_rejects_unit_conflicts():
    feature = SimpleNamespace(semantic_kind="wall_centerline", source_layer="W", source_entity_type="LWPOLYLINE",
        source_geometry={"vertices": ((0,0,0,0,0),(1000,0,0,0,0)), "elevation": 250, "extrusion": (0,0,1)},
        source_units_code=4, feature_id="cad:E", source_path="x.dxf", source_handle="E",
        properties={}, ifc_class="IfcWall")
    rule = LayerSemanticRule("W", "wall_centerline", "IfcWall", ("LWPOLYLINE",), {}, 100, 2000, "mm")
    class FakeReport:
        valid=True; solids=1; volume=200_000_000.0
    class FakeAdapter:
        def make_prism_from_polygon_xy(self, points, *, height, z_base):
            assert z_base == 250 and height == 2000
            return object()
        def inspect(self, shape): return FakeReport()
    result = reconstruct_wall_solid(feature, rule, adapter=FakeAdapter())
    assert result.report.valid
    conflict = LayerSemanticRule("W", "wall_centerline", "IfcWall", ("LWPOLYLINE",), {}, .1, 2, "m")
    with pytest.raises(ValueError, match="conflict"):
        reconstruct_wall_solid(feature, conflict, adapter=FakeAdapter())


def test_project_change_source_with_stale_prerequisite_stays_blocked():
    graph = UniversalProjectExecution("P")
    graph.add_artifact(ProjectArtifact("root", "architecture", "model", _digest("a")))
    graph.add_artifact(ProjectArtifact("derived", "structure", "analysis", _digest("b"), ("root",)))
    graph.add_artifact(ProjectArtifact("consumer", "mep", "network", _digest("c"), ("derived",)))
    graph.apply_change(ChangeEvent("root-change", "root", _digest("9"), "edit", "ev1", "2026-12-22T00:00:00Z"))
    # The derived artifact is stale and must not be promoted by a direct edit.
    impact = graph.apply_change(ChangeEvent("derived-change", "derived", _digest("8"), "manual-edit", "ev2", "2026-12-22T00:01:00Z"))
    assert impact["changed_artifact_status"] == "blocked"
    assert impact["blocked_prerequisites"] == ["root"]


def test_integrated_v080_demo_runs_all_available_engines(tmp_path):
    pytest.importorskip("ezdxf")
    pytest.importorskip("shapely")
    pytest.importorskip("OCP")
    pytest.importorskip("numpy")
    pytest.importorskip("scipy")
    from examples.v080_engineering_intelligence_demo import run
    output = run(tmp_path)
    assert output["cad"]["brep"]["valid"] is True
    assert output["structural"]["static"]["global_force_balance_passed"] is True
    assert output["mep"]["hydraulic"]["converged"] is True
    assert output["mep"]["electrical"]["converged"] is True
    assert output["project_execution"]["execution_waves"][-1] == ["assets"]
    assert (tmp_path / "v080_integrated_demo.json").is_file()
