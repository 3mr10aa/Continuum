"""Synthetic end-to-end demonstration of Continuum's v0.4 project pipeline.

No IFC/DWG file is fabricated or exported here. All input geometry and data are
explicitly marked demo data; replace the source artifacts with trusted project
adapters before production use.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from datetime import date

from continuum_mcp.engineering_platform.core.pipeline import (
    PipelineArtifact, PipelineNode, run_project_pipeline,
)
from continuum_mcp.engineering_platform.stages import (
    Activity, CompositeWall, CoordinateObservation, DistanceObservation,
    FrameMember, FrameNode, HostedOpening, NodalLoad, QuantityRule, Segment3D,
    WallLayer, WorkCalendar, adjust_distance_network,
    analyze_segment_clearances, calculate_pipe_headloss,
    cpm_on_calendar, extract_bim_quantities,
    solve_linear_frame_2d, validate_wall_openings, verify_frame_result,
)
from continuum_mcp.engineering_platform.terrain import (
    TerrainSurface, SurveyVertex, constrained_delaunay_triangulate,
)
from continuum_mcp.engineering_platform.stages.digital_twin_stream import TelemetryEventStore
from continuum_mcp.engineering_platform.adapters.ifc import probe_ifc_runtime


PROJECT_ID = "CONTINUUM-DEMO-001"


def build_nodes():
    def architecture(ctx):
        cad = ctx.inputs["cad"].payload
        wall_data = cad["walls"][0]
        wall = CompositeWall(
            wall_data["id"], tuple(tuple(p) for p in wall_data["axis"]),
            wall_data["base_z_mm"], wall_data["height_mm"],
            tuple(WallLayer(x["material_id"], x["thickness_mm"], x["function"])
                  for x in wall_data["layers"]), wall_data["level_id"],
        )
        openings = tuple(HostedOpening(**item) for item in cad["openings"])
        report = validate_wall_openings(wall, openings)
        if report.findings or report.net_volume_mm3 is None:
            raise ValueError(f"architectural host/opening validation failed: {report.findings}")
        return {
            "wall_id": wall.id, "level_id": wall.level_id,
            "wall_length_mm": wall.length_mm, "wall_thickness_mm": wall.thickness_mm,
            "gross_volume_mm3": report.gross_volume_mm3,
            "net_volume_mm3": report.net_volume_mm3,
            "opening_ids": report.opening_ids,
            "evidence_ids": tuple(cad["source_evidence_ids"]),
            "confidence": "derived_from_explicit_geometry_and_layer_stack",
        }

    def terrain(ctx):
        data = ctx.inputs["survey"].payload
        vertices = tuple(SurveyVertex(**item) for item in data["vertices"])
        breaklines = tuple(tuple(edge) for edge in data["breaklines"])
        triangles = constrained_delaunay_triangulate(vertices, breaklines)
        surface = TerrainSurface(
            data["surface_id"], vertices, triangles, data["horizontal_crs"],
            data["vertical_datum"], data["linear_unit"], tuple(data["source_refs"]),
            data.get("reference_frame_id"), breaklines,
        )
        return {
            "surface_id": surface.id,
            "triangle_count": len(surface.triangles),
            "topology": surface.topology_report(),
            "earthwork_to_demo_plane": surface.earthwork_to_plane(data["reference_elevation"]),
            "crs": surface.horizontal_crs,
            "vertical_datum": surface.vertical_datum,
            "breaklines": surface.breaklines,
        }

    def survey_adjustment(ctx):
        data = ctx.inputs["survey"].payload["adjustment"]
        distances = tuple(DistanceObservation(**item) for item in data["distance_observations"])
        coordinates = tuple(CoordinateObservation(**item) for item in data["coordinate_observations"])
        result = adjust_distance_network(
            data["initial_coordinates"], data["fixed_coordinates"], distances, coordinates,
        )
        return {
            "adjusted_coordinates": result.coordinates,
            "distance_residuals": result.distance_residuals,
            "coordinate_residuals": result.coordinate_residuals,
            "covariance": result.covariance,
            "variance_factor": result.variance_factor,
            "redundancy": result.redundancy,
            "iterations": result.iterations,
            "max_standardized_residual": result.max_standardized_residual,
        }

    def structure(ctx):
        case = ctx.inputs["case"].payload
        arch = ctx.inputs["architecture"].payload
        if not arch["wall_id"]:
            raise ValueError("structural run requires an identified architectural model")
        nodes = tuple(FrameNode(**item) for item in case["nodes"])
        members = tuple(FrameMember(**item) for item in case["members"])
        loads = tuple(NodalLoad(**item) for item in case["loads"])
        result = solve_linear_frame_2d(nodes, members, case["supports"], loads)
        audit = verify_frame_result(nodes, members, case["supports"], loads, result)
        if not audit["equilibrium_passed"]:
            raise ValueError(f"independent structural equilibrium audit failed: {audit}")
        return {
            "solver": result.solver,
            "displacements": result.displacements,
            "reactions": result.reactions,
            "member_local_end_forces": result.member_local_end_forces,
            "equilibrium_audit": audit,
            "model_scope": "linear_elastic_2d_frame_demo_only",
        }

    def mep(ctx):
        data = ctx.inputs["mep"].payload
        structure_result = ctx.inputs["structure"].payload
        arch = ctx.inputs["architecture"].payload
        # The structural axis is explicitly associated with this demo member.
        beam = Segment3D("BEAM-01", (0.0, 0.0, 0.0), (5.0, 0.0, 0.0),
                         data["beam_envelope_radius_m"], "structure", "FRAME-01")
        duct = Segment3D("DUCT-01", tuple(data["duct_start"]), tuple(data["duct_end"]),
                         data["duct_envelope_radius_m"], "mechanical", "AHU-SUPPLY")
        clearances = analyze_segment_clearances(
            [beam, duct], data["required_clearance_m"]
        )
        pipe_loss = calculate_pipe_headloss(
            data["flow_m3_s"], data["diameter_m"], data["length_m"],
            data["roughness_m"], data.get("density_kg_m3", 998.2),
            data.get("dynamic_viscosity_pa_s", 0.001002),
            data.get("minor_loss_coefficient", 0.0),
        )
        return {
            "related_wall": arch["wall_id"],
            "structural_audit_passed": structure_result["equilibrium_audit"]["equilibrium_passed"],
            "clearance_findings": clearances,
            "pipe_headloss": pipe_loss,
            "clearance_scope": "cylindrical_route_envelopes_only",
        }

    def bim_handoff(ctx):
        arch = ctx.inputs["architecture"].payload
        topo = ctx.inputs["terrain"].payload
        structural = ctx.inputs["structure"].payload
        mep_result = ctx.inputs["mep"].payload
        asset_plan = ctx.inputs["assets"].payload
        adjustment = ctx.inputs["survey_adjustment"].payload
        return {
            "project_id": ctx.project_id,
            "element_registry": [
                {"element_id": arch["wall_id"], "source_evidence_ids": arch["evidence_ids"], "kind": "IfcWall_candidate"},
                {"element_id": "FRAME-01", "kind": "IfcStructuralMember_candidate"},
                {"element_id": topo["surface_id"], "kind": "IfcGeographicElement_candidate"},
                {"element_id": "DUCT-01", "kind": "IfcDuctSegment_candidate"},
            ],
            "registered_assets": list(asset_plan["asset_ids"]),
            "source_evidence_refs": list(arch["evidence_ids"]),
            "adjusted_control_coordinates": adjustment["adjusted_coordinates"],
            "survey_redundancy": adjustment["redundancy"],
            "structural_review": structural["equilibrium_audit"],
            "mep_review_count": len(mep_result["clearance_findings"]),
            "ifc_runtime_probe": probe_ifc_runtime(),
            "actual_ifc_export_performed": False,
            "note": "normalized project inventory only; not an IFC file or IFC conformance claim",
        }

    def construction(ctx):
        arch = ctx.inputs["architecture"].payload
        bim = ctx.inputs["bim"].payload
        schedule = ctx.inputs["schedule"].payload
        if not bim["element_registry"]:
            raise ValueError("BIM handoff inventory is empty")
        records, findings = extract_bim_quantities(
            [{"id": arch["wall_id"], "kind": "wall",
              "properties": {"net_volume_mm3": arch["net_volume_mm3"]},
              "evidence_ids": arch["evidence_ids"]}],
            [QuantityRule("wall-net-volume", "wall", "Net wall volume", "property", "mm3",
                          ("net_volume_mm3",))],
        )
        if findings or not records:
            raise ValueError(f"quantity take-off rejected: {findings}")
        activities = tuple(Activity(**item) for item in schedule["activities"])
        calendar = WorkCalendar(
            tuple(schedule["working_weekdays"]),
            frozenset(), schedule["calendar_id"],
        )
        cpm = cpm_on_calendar(activities, date.fromisoformat(schedule["start_date"]), calendar)
        return {
            "quantity_records": records,
            "quantity_evidence_ids": records[0].source_evidence_ids,
            "critical_path": cpm.critical_path,
            "project_finish": cpm.project_finish.isoformat(),
            "calendar_id": cpm.calendar_id,
            "quantity_scope": "explicit_property_rule_not_solid_takeoff",
        }

    def digital_twin(ctx):
        bim = ctx.inputs["bim"].payload
        construction_result = ctx.inputs["construction"].payload
        data = ctx.inputs["telemetry"].payload
        store = TelemetryEventStore(ctx.metadata["telemetry_db_path"])
        ingest = store.ingest(
            data["events"], known_assets=bim["registered_assets"],
            allowed_metrics=data["allowed_metrics"],
        )
        return {
            "asset_count": len(bim["registered_assets"]),
            "event_ingest": ingest,
            "stored_events": store.count(),
            "latest_temperature": store.latest(data["asset_id"], "temperature"),
            "linked_project_finish": construction_result["project_finish"],
            "connector_live": False,
            "store_type": "sqlite_durable_event_store",
        }

    return [
        PipelineNode("architecture-model", "architectural_model", {"cad": "cad-source"}, architecture,
                     {"cad": "cad_snapshot"}),
        PipelineNode("terrain-model", "terrain_model", {"survey": "survey-source"}, terrain,
                     {"survey": "survey_observations"}),
        PipelineNode("survey-adjustment", "adjusted_control_network", {"survey": "survey-source"}, survey_adjustment,
                     {"survey": "survey_observations"}),
        PipelineNode("structural-analysis", "structural_result",
                     {"case": "structural-case", "architecture": "architecture-model"}, structure,
                     {"case": "frame_case", "architecture": "architectural_model"}),
        PipelineNode("mep-analysis", "mep_result",
                     {"mep": "mep-source", "structure": "structural-analysis", "architecture": "architecture-model"}, mep,
                     {"mep": "mep_case", "structure": "structural_result", "architecture": "architectural_model"}),
        PipelineNode("bim-handoff-inventory", "bim_inventory",
                     {"architecture": "architecture-model", "terrain": "terrain-model",
                      "structure": "structural-analysis", "mep": "mep-analysis",
                      "survey_adjustment": "survey-adjustment", "assets": "asset-plan"},
                     bim_handoff,
                     {"architecture": "architectural_model", "terrain": "terrain_model",
                      "structure": "structural_result", "mep": "mep_result",
                      "survey_adjustment": "adjusted_control_network", "assets": "asset_registry"}),
        PipelineNode("construction-plan", "construction_result",
                     {"architecture": "architecture-model", "bim": "bim-handoff-inventory", "schedule": "schedule-source"},
                     construction,
                     {"architecture": "architectural_model", "bim": "bim_inventory", "schedule": "schedule_case"}),
        PipelineNode("digital-twin-ingest", "operations_state",
                     {"bim": "bim-handoff-inventory", "construction": "construction-plan", "telemetry": "telemetry-source"},
                     digital_twin,
                     {"bim": "bim_inventory", "construction": "construction_result", "telemetry": "telemetry_batch"}),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--telemetry-db", default=str(Path.cwd() / "continuum_demo_telemetry.sqlite"))
    args = parser.parse_args()

    initial = [
        PipelineArtifact("cad-source", PROJECT_ID, "cad_snapshot", {
            "source_evidence_ids": ["DEMO-DWG:HANDLE-A101"],
            "walls": [{"id": "W-01", "axis": [[0, 0, 0], [5000, 0, 0]],
                       "base_z_mm": 0, "height_mm": 3000, "level_id": "L00",
                       "layers": [{"material_id": "BLOCK-200", "thickness_mm": 200, "function": "core"},
                                  {"material_id": "PLASTER-15", "thickness_mm": 15, "function": "finish"},
                                  {"material_id": "PLASTER-15", "thickness_mm": 15, "function": "finish"}]}],
            "openings": [{"id": "D-01", "host_wall_id": "W-01", "centre_station_mm": 1200,
                          "width_mm": 900, "sill_mm": 0, "head_mm": 2100, "kind": "door"}],
        }),
        PipelineArtifact("survey-source", PROJECT_ID, "survey_observations", {
            "surface_id": "SITE-TIN-01", "horizontal_crs": "LOCAL-DEMO-CRS",
            "vertical_datum": "LOCAL-DEMO-VD", "linear_unit": "m",
            "reference_frame_id": "SITE-FRAME-DEMO", "source_refs": ["DEMO-SURVEY:PTS-001"],
            "reference_elevation": 0.5,
            "adjustment": {
                "initial_coordinates": {"B": [3.2, 3.8]},
                "fixed_coordinates": {"A": [0.0, 0.0], "C": [10.0, 0.0], "D": [0.0, 10.0]},
                "distance_observations": [
                    {"id": "DIST-AB", "from_point": "A", "to_point": "B", "distance": 5.0, "sigma": 0.01},
                    {"id": "DIST-CB", "from_point": "C", "to_point": "B", "distance": 8.062257495, "sigma": 0.01},
                    {"id": "DIST-DB", "from_point": "D", "to_point": "B", "distance": 6.708203932, "sigma": 0.01}],
                "coordinate_observations": [
                    {"id": "GNSS-B", "point_id": "B", "x": 3.0, "y": 4.0, "sigma_x": 0.03, "sigma_y": 0.03}],
            },
            "vertices": [{"x": 0, "y": 0, "z": 0.2, "point_id": "P1", "source_ref": "PTS-001"},
                         {"x": 10, "y": 0, "z": 0.4, "point_id": "P2", "source_ref": "PTS-002"},
                         {"x": 10, "y": 10, "z": 0.8, "point_id": "P3", "source_ref": "PTS-003"},
                         {"x": 0, "y": 10, "z": 0.5, "point_id": "P4", "source_ref": "PTS-004"}],
            "breaklines": [[1, 3]],
        }),
        PipelineArtifact("structural-case", PROJECT_ID, "frame_case", {
            "nodes": [{"id": "A", "x": 0, "y": 0}, {"id": "B", "x": 5, "y": 0}],
            "members": [{"id": "BEAM-01", "start": "A", "end": "B", "elastic_modulus": 30e9,
                         "area": 0.02, "second_moment": 1e-4}],
            "supports": ["A"], "loads": [{"node_id": "B", "fy": -1000}],
        }),
        PipelineArtifact("mep-source", PROJECT_ID, "mep_case", {
            "beam_envelope_radius_m": 0.10, "duct_envelope_radius_m": 0.05,
            "duct_start": [0, 0.5, 0], "duct_end": [5, 0.5, 0],
            "required_clearance_m": 0.20, "flow_m3_s": 0.01,
            "diameter_m": 0.10, "length_m": 20, "roughness_m": 0.000045,
            "minor_loss_coefficient": 1.5,
        }),
        PipelineArtifact("schedule-source", PROJECT_ID, "schedule_case", {
            "start_date": "2026-01-05", "calendar_id": "DEMO-5DAY-WEEK",
            "working_weekdays": [0, 1, 2, 3, 4],
            "activities": [{"id": "DESIGN", "duration": 2, "predecessors": []},
                           {"id": "PROCURE", "duration": 3, "predecessors": ["DESIGN"]},
                           {"id": "INSTALL", "duration": 4, "predecessors": ["PROCURE"]}],
        }),
        PipelineArtifact("asset-plan", PROJECT_ID, "asset_registry", {"asset_ids": ["AHU-01"]}),
        PipelineArtifact("telemetry-source", PROJECT_ID, "telemetry_batch", {
            "asset_id": "AHU-01", "allowed_metrics": ["temperature"],
            "events": [{"source_system": "DEMO-BMS", "external_event_id": "AHU-01-EVT-001",
                        "asset_id": "AHU-01", "metric": "temperature", "value": 22.4,
                        "unit": "degC", "timestamp": "2026-12-22T10:00:00+00:00", "quality": "good"}],
        }),
    ]

    result = run_project_pipeline(
        PROJECT_ID, initial, build_nodes(), max_workers=4,
        metadata={"telemetry_db_path": args.telemetry_db},
    )
    summary = {
        "project_id": PROJECT_ID,
        "status": result.status,
        "stage_statuses": result.statuses,
        "manifest_digest": result.manifest_digest,
        "architecture_net_wall_volume_mm3": result.artifacts.get("architecture-model", PipelineArtifact("missing", PROJECT_ID, "missing", {})).payload.get("net_volume_mm3"),
        "terrain_triangle_count": result.artifacts.get("terrain-model").payload.get("triangle_count") if "terrain-model" in result.artifacts else None,
        "survey_adjusted_B": result.artifacts.get("survey-adjustment").payload.get("adjusted_coordinates", {}).get("B") if "survey-adjustment" in result.artifacts else None,
        "structural_equilibrium_passed": result.artifacts.get("structural-analysis").payload.get("equilibrium_audit", {}).get("equilibrium_passed") if "structural-analysis" in result.artifacts else None,
        "mep_clearance_findings": len(result.artifacts["mep-analysis"].payload["clearance_findings"]) if "mep-analysis" in result.artifacts else None,
        "qto_records": len(result.artifacts["construction-plan"].payload["quantity_records"]) if "construction-plan" in result.artifacts else None,
        "project_finish": result.artifacts.get("construction-plan").payload.get("project_finish") if "construction-plan" in result.artifacts else None,
        "digital_twin_events": result.artifacts.get("digital-twin-ingest").payload.get("stored_events") if "digital-twin-ingest" in result.artifacts else None,
        "errors": result.errors,
        "blocked": result.blocked_reasons,
        "telemetry_db": args.telemetry_db,
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False, default=str))
    if result.status != "succeeded":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
