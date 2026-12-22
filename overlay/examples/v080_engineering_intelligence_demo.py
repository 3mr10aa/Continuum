"""Integrated v0.8.0 demo: CAD -> BREP, solid FEM, MEP and change-impact planning.

Run from overlay: PYTHONPATH=. python examples/v080_engineering_intelligence_demo.py
IfcOpenShell authoring is included only when its optional dependency is present.
"""
from __future__ import annotations
import argparse
import json
from dataclasses import asdict
from pathlib import Path

import ezdxf

from continuum_mcp.engineering_platform.adapters.dxf import read_dxf_entities
from continuum_mcp.engineering_platform.adapters.ifc_authoring import IfcNativeAuthoring, probe_ifc_authoring
from continuum_mcp.engineering_platform.engines.cad_intelligence import LayerSemanticRule, interpret_drawing, reconstruct_wall_solid
from continuum_mcp.engineering_platform.stages.solid_fem import SolidNode, Tet4, solve_tet4_static, solve_tet4_modal
from continuum_mcp.engineering_platform.stages.mep_networks import (
    HydraulicBranch, solve_hydraulic_loop_network, calculate_duct_pressure_drop,
    PowerBus, PowerBranch, solve_balanced_ac_power_flow)
from continuum_mcp.engineering_platform.core.project_execution import (
    ProjectArtifact, ChangeEvent, UniversalProjectExecution)


def run(output_dir: Path):
    output_dir.mkdir(parents=True, exist_ok=True)
    # 1) CAD interpretation is driven by an explicit, auditable layer rule.
    dxf_path = output_dir / "source_plan.dxf"
    doc = ezdxf.new("R2013"); doc.header["$INSUNITS"] = 4
    doc.modelspace().add_lwpolyline([(0, 0), (4000, 0)], dxfattribs={"layer": "A-WALL-CENTER"})
    doc.saveas(dxf_path)
    drawing = read_dxf_entities(dxf_path)
    rule = LayerSemanticRule("A-WALL-CENTER", "wall_centerline", "IfcWall", ("LWPOLYLINE",),
                             {"source": "explicit CAD layer contract"}, 200, 3000, "mm")
    feature = interpret_drawing(drawing, [rule])[0]
    wall = reconstruct_wall_solid(feature, rule)

    # 2) Native IFC authoring is optional and truthfully reported if unavailable.
    ifc_probe = probe_ifc_authoring()
    ifc_result = {"status": "skipped_optional_dependency_missing"}
    if ifc_probe["available"]:
        adapter = IfcNativeAuthoring()
        session = adapter.create_project("CONTINUUM v0.8.0 demo")
        adapter.create_spatial_hierarchy(session, site_name="Site", building_name="Building", storey_name="Level 00")
        adapter.add_product(session, ifc_class="IfcWall", name="W-001", tag=feature.source_handle,
                            properties={"SourceLayer": feature.source_layer},
                            wall_geometry={"length_m": 4.0, "height_m": 3.0, "thickness_m": 0.2})
        ifc_result = adapter.write(session, output_dir / "authored_demo.ifc")

    # 3) Linear-elastic solid response and constrained modes on a single Tet4 fixture.
    nodes = [SolidNode("A", 0, 0, 0), SolidNode("B", 1, 0, 0),
             SolidNode("C", 0, 1, 0), SolidNode("D", 0, 0, 1)]
    elements = [Tet4("T-001", ("A", "B", "C", "D"))]
    restraints = {node_id: (True, True, True) for node_id in ("A", "B", "C")}
    static = solve_tet4_static(nodes, elements, youngs_modulus_pa=200e9, poisson_ratio=0.3,
                               density_kg_m3=7850, restraints=restraints,
                               loads_n={"D": (0, 0, -1000)})
    modal = solve_tet4_modal(nodes, elements, youngs_modulus_pa=200e9, poisson_ratio=0.3,
                             density_kg_m3=7850, restraints=restraints, mode_count=3)

    # 4) Hydraulic loop, duct sizing loss and balanced AC feeder are independent MEP services.
    water = solve_hydraulic_loop_network([
        HydraulicBranch("S-A", "S", "A", 1000), HydraulicBranch("A-T", "A", "T", 1000),
        HydraulicBranch("S-B", "S", "B", 1000), HydraulicBranch("B-T", "B", "T", 1000)],
        {"T": 0.01}, source_node="S", source_head_m=10.0)
    duct = calculate_duct_pressure_drop(1.0, 0.5, 0.5, 20.0)
    power = solve_balanced_ac_power_flow(
        [PowerBus("GRID", "slack"), PowerBus("PANEL", "pq", 10.0, 5.0)],
        [PowerBranch("FEEDER", "GRID", "PANEL", 0.01, 0.05)], base_mva=100.0)

    # 5) Cross-discipline change propagation and deterministic rebuild waves.
    graph = UniversalProjectExecution("DEMO-BUILDING")
    graph.add_artifact(ProjectArtifact("architecture", "architecture", "model", "a"*64))
    graph.add_artifact(ProjectArtifact("structure", "structure", "analysis", "b"*64, ("architecture",)))
    graph.add_artifact(ProjectArtifact("mep", "mep", "network", "c"*64, ("architecture",)))
    graph.add_artifact(ProjectArtifact("quantities", "construction", "qto", "d"*64, ("structure", "mep")))
    graph.add_artifact(ProjectArtifact("schedule", "construction", "schedule", "e"*64, ("quantities",)))
    graph.add_artifact(ProjectArtifact("assets", "operations", "asset_register", "f"*64, ("schedule",)))
    impact = graph.apply_change(ChangeEvent("CHG-001", "architecture", "9"*64,
        "wall_geometry_changed", "evidence:dxf-source-plan", "2026-12-22T12:00:00Z"))

    result = {
        "release": "0.8.0",
        "cad": {"source_dxf": str(dxf_path), "feature": asdict(feature),
                "brep": {"valid": wall.report.valid, "solids": wall.report.solids,
                         "volume_mm3": wall.report.volume, "faces": wall.report.faces}},
        "ifc_authoring": {"probe": ifc_probe, "result": ifc_result},
        "structural": {"static": static, "modal_frequencies_hz": [m["frequency_hz"] for m in modal["modes"]]},
        "mep": {"hydraulic": water, "duct": duct, "electrical": power},
        "project_execution": impact,
        "overall": "successful_with_optional_ifc_gate" if ifc_probe["available"] else "successful_ifc_dependency_not_available",
        "engineering_acceptance": "not_certified",
    }
    output_path = output_dir / "v080_integrated_demo.json"
    output_path.write_text(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", default="artifacts/v080")
    args = parser.parse_args()
    output = run(Path(args.output_dir))
    print(json.dumps({"release": output["release"], "overall": output["overall"],
                      "cad_brep_valid": output["cad"]["brep"]["valid"],
                      "structural_equilibrium": output["structural"]["static"]["global_force_balance_passed"],
                      "hydraulic_converged": output["mep"]["hydraulic"]["converged"],
                      "ac_converged": output["mep"]["electrical"]["converged"],
                      "impact_waves": output["project_execution"]["execution_waves"]}, indent=2))
