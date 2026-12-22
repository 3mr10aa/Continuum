"""Integrated seven-workstream BIM lifecycle coordinator.

This is an executable integration layer over CONTINUUM's current domain kernels.
It provides durable orchestration, explicit stage dependencies, review gates and
artifact digests. A successful software stage is not professional design approval.
"""
from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from .execution_runtime import SQLiteProjectRuntime, StageSpec

STAGE_IDS = (
    "01_site_survey",
    "02_architecture",
    "03_structural",
    "04_mep",
    "05_bim_exchange",
    "06_construction_delivery",
    "07_digital_twin",
)
STAGE_NAMES = {
    STAGE_IDS[0]: "lifecycle.site_survey",
    STAGE_IDS[1]: "lifecycle.architecture",
    STAGE_IDS[2]: "lifecycle.structural",
    STAGE_IDS[3]: "lifecycle.mep",
    STAGE_IDS[4]: "lifecycle.bim_exchange",
    STAGE_IDS[5]: "lifecycle.construction_delivery",
    STAGE_IDS[6]: "lifecycle.digital_twin",
}
STAGE_DEPENDENCIES = {
    STAGE_IDS[0]: (),
    STAGE_IDS[1]: (STAGE_IDS[0],),
    STAGE_IDS[2]: (STAGE_IDS[0], STAGE_IDS[1]),
    STAGE_IDS[3]: (STAGE_IDS[0], STAGE_IDS[1], STAGE_IDS[2]),
    STAGE_IDS[4]: (STAGE_IDS[1], STAGE_IDS[2], STAGE_IDS[3]),
    STAGE_IDS[5]: (STAGE_IDS[1], STAGE_IDS[2], STAGE_IDS[3], STAGE_IDS[4]),
    STAGE_IDS[6]: (STAGE_IDS[4], STAGE_IDS[5]),
}


def _finite(value: Any, label: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{label} must be finite")
    return result


def _canonical(value: Any) -> Any:
    try:
        return json.loads(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"lifecycle input must be finite JSON-compatible data: {exc}") from exc


def _summary_dependency(dependencies: Mapping[str, Any], required: Sequence[str]) -> None:
    missing = sorted(set(required) - set(dependencies))
    if missing:
        raise ValueError(f"lifecycle stage missing required dependency outputs: {missing}")
    failed = sorted(stage_id for stage_id in required
                    if dependencies[stage_id].get("quality_gate") == "failed")
    if failed:
        raise RuntimeError(f"upstream quality gates failed; refusing dependent execution: {failed}")


def _polygon_area(points) -> float:
    if len(points) < 3:
        raise ValueError("site boundary requires at least three XY points")
    xy = [(float(p[0]), float(p[1])) for p in points]
    if not all(math.isfinite(v) for p in xy for v in p):
        raise ValueError("site boundary contains non-finite coordinates")
    twice = sum(xy[i][0] * xy[(i+1) % len(xy)][1] - xy[(i+1) % len(xy)][0] * xy[i][1]
                for i in range(len(xy)))
    area = abs(twice) / 2.0
    if area <= 1e-12:
        raise ValueError("site boundary has zero area")
    return area


class SevenStageBIMLifecycle:
    """Persistent workflow coordinating site, design, analysis, exchange, delivery and operations.

    Payloads are JSON contracts keyed by stage ID without its numeric prefix, e.g.
    ``site_survey``, ``architecture`` and ``structural``. Each stage stores inputs,
    output digest, attempts, approvals and event history in SQLite.
    """

    schema = "continuum-seven-stage-bim-lifecycle/1"

    def __init__(self, database_path: str | Path, *, project_id: str, telemetry_database_path: str | Path | None = None,
                 ifc_authoring_factory=None):
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValueError("project_id is required")
        self.project_id = project_id.strip()
        self.telemetry_database_path = str(telemetry_database_path) if telemetry_database_path else None
        self.ifc_authoring_factory = ifc_authoring_factory
        self.runtime = SQLiteProjectRuntime(database_path, project_id=self.project_id)
        for name, handler in (
            (STAGE_NAMES[STAGE_IDS[0]], self._site_survey),
            (STAGE_NAMES[STAGE_IDS[1]], self._architecture),
            (STAGE_NAMES[STAGE_IDS[2]], self._structural),
            (STAGE_NAMES[STAGE_IDS[3]], self._mep),
            (STAGE_NAMES[STAGE_IDS[4]], self._bim_exchange),
            (STAGE_NAMES[STAGE_IDS[5]], self._construction_delivery),
            (STAGE_NAMES[STAGE_IDS[6]], self._digital_twin),
        ):
            self.runtime.register_executor(name, handler)

    def create_run(self, run_id: str, payloads: Mapping[str, Mapping[str, Any]], *,
                   approval_required_stages: Sequence[str] = (), retries: int = 1) -> dict:
        if not isinstance(payloads, Mapping):
            raise TypeError("payloads must be a mapping keyed by lifecycle stage")
        aliases = {"site_survey": STAGE_IDS[0], "architecture": STAGE_IDS[1],
                   "structural": STAGE_IDS[2], "mep": STAGE_IDS[3],
                   "bim_exchange": STAGE_IDS[4], "construction_delivery": STAGE_IDS[5],
                   "digital_twin": STAGE_IDS[6]}
        unknown = set(payloads) - set(aliases) - set(STAGE_IDS)
        if unknown:
            raise ValueError(f"unknown lifecycle payload sections: {sorted(unknown)}")
        approved_ids = set(approval_required_stages)
        if not approved_ids.issubset(STAGE_IDS):
            raise ValueError(f"unknown approval stage IDs: {sorted(approved_ids-set(STAGE_IDS))}")
        specs = []
        for stage_id in STAGE_IDS:
            short = next((key for key, value in aliases.items() if value == stage_id), stage_id)
            payload = payloads.get(short, payloads.get(stage_id, {}))
            if not isinstance(payload, Mapping):
                raise TypeError(f"{short} payload must be a mapping")
            payload_copy = dict(payload)
            # Resolve external parametric manifests before constructing the run plan.
            # This makes the actual file content part of the cache key, so editing a
            # manifest at the same path cannot return stale architectural geometry.
            if stage_id == STAGE_IDS[1] and payload_copy.get("parametric_manifest_path"):
                if payload_copy.get("parametric_manifest") is not None:
                    raise ValueError("provide parametric_manifest or parametric_manifest_path, not both")
                manifest_path = Path(str(payload_copy.pop("parametric_manifest_path"))).expanduser()
                if not manifest_path.is_file():
                    raise FileNotFoundError(f"parametric manifest not found: {manifest_path}")
                manifest_bytes = manifest_path.read_bytes()
                try:
                    payload_copy["parametric_manifest"] = json.loads(manifest_bytes.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ValueError(f"parametric manifest is not valid UTF-8 JSON: {manifest_path}") from exc
                payload_copy["parametric_manifest_file_evidence"] = {
                    "path": str(manifest_path.resolve()),
                    "sha256": hashlib.sha256(manifest_bytes).hexdigest(),
                }
            input_doc = {"schema": self.schema, "project_id": self.project_id,
                         "stage_id": stage_id, "payload": _canonical(payload_copy)}
            specs.append(StageSpec(stage_id=stage_id, name=STAGE_NAMES[stage_id], version="1.0.0",
                                   dependencies=STAGE_DEPENDENCIES[stage_id], inputs=input_doc,
                                   approval_required=stage_id in approved_ids, retries=retries))
        return self.runtime.create_run(run_id, specs)

    def approve(self, run_id: str, stage_id: str, *, approver: str, reason: str, evidence_id: str) -> dict:
        return self.runtime.approve_stage(run_id, stage_id, approver=approver, reason=reason, evidence_id=evidence_id)

    def execute(self, run_id: str) -> dict:
        return self.runtime.execute(run_id)

    def retry_failed(self, run_id: str, *, stage_ids: Sequence[str] | None = None) -> dict:
        return self.runtime.retry_failed(run_id, stage_ids=stage_ids)

    def report(self, run_id: str) -> dict:
        run = self.runtime.get_run(run_id)
        stages = []
        review_reasons = []
        blockers = []
        for item in run["stages"]:
            output = item.get("output") or {}
            gate = output.get("quality_gate", "not_executed")
            if gate == "review_required":
                review_reasons.extend(output.get("review_reasons", ()))
            if item["status"] in {"failed", "blocked"}:
                blockers.append({"stage_id": item["stage_id"], "status": item["status"], "error": item.get("error")})
            stages.append({"stage_id": item["stage_id"], "name": item["stage_name"],
                           "status": "quality_gate_failed" if gate == "failed" else item["status"],
                           "runtime_status": item["status"], "attempts": item["attempts"],
                           "output_digest": item.get("output_digest"), "quality_gate": gate,
                           "output": output, "approved": item["approved"],
                           "approver": item.get("approver"), "approval_evidence": item.get("evidence_id")})
        quality_gate_failures = [s["stage_id"] for s in stages if s["quality_gate"] == "failed"]
        if quality_gate_failures:
            acceptance = "quality_gate_failed"
        elif blockers:
            acceptance = "failed_or_blocked"
        elif run["status"] == "awaiting_approval":
            acceptance = "awaiting_human_approval"
        elif run["status"] != "completed":
            acceptance = "incomplete"
        else:
            acceptance = "software_checks_complete_professional_review_required"
        return {"schema": self.schema, "project_id": self.project_id, "run_id": run_id,
                "runtime_status": run["status"], "acceptance": acceptance,
                "professional_engineering_approval": False,
                "production_certification": False,
                "stage_count": len(stages), "stages": stages,
                "quality_gate_failures": quality_gate_failures,
                "review_reasons": sorted(set(review_reasons)), "blockers": blockers,
                "plan_digest": run["plan_digest"],
                "event_history": self.runtime.event_history(run_id)}

    @staticmethod
    def _out(stage_id: str, metrics: Mapping[str, Any], findings: Sequence[str] = (), *,
             review: Sequence[str] = (), dependency_digests: Mapping[str, str] | None = None) -> dict:
        gate = "failed" if findings else "review_required" if review else "passed"
        return {"stage_id": stage_id, "status": "failed_quality_gate" if findings else "executed",
                "quality_gate": gate, "metrics": _canonical(dict(metrics)),
                "findings": list(findings), "review_reasons": list(review),
                "dependency_digests": dict(sorted((dependency_digests or {}).items()))}

    def _site_survey(self, envelope, context):
        from ..stages.survey import ControlPoint, validate_control_network, alignment_chainages
        payload = envelope["inputs"]["payload"]
        crs = payload.get("horizontal_crs")
        findings, review = [], []
        raw_points = list(payload.get("control_points", ()))
        proj_report = None
        transform_spec = payload.get("coordinate_transformation")
        if transform_spec and raw_points:
            from ..adapters.proj_transform import ProjCoordinateTransformer
            source_crs = str(transform_spec["source_crs"])
            target_crs = str(transform_spec["target_crs"])
            if any(str(point["crs"]) != source_crs for point in raw_points):
                raise ValueError("all control points must declare the coordinate_transformation source_crs")
            transformer = ProjCoordinateTransformer(source_crs, target_crs,
                max_accuracy_m=transform_spec.get("max_accuracy_m"),
                require_vertical_transformation=bool(transform_spec.get("require_vertical_transformation", False)))
            transformed = transformer.transform_points(
                [(point["x"], point["y"], point["z"]) for point in raw_points],
                coordinate_epoch=transform_spec.get("coordinate_epoch"))
            raw_points = [dict(point, x=xyz[0], y=xyz[1], z=xyz[2], crs=target_crs)
                          for point, xyz in zip(raw_points, transformed.target_points)]
            crs = target_crs
            proj_report = {**transformer.capability_report(), "point_count": len(raw_points),
                           "coordinate_epoch": transformed.coordinate_epoch,
                           "vertical_coordinate_handling": transformed.vertical_coordinate_handling,
                           "transformation_digest": transformed.digest}
            if transformed.vertical_coordinate_handling == "z_pass_through_unmodified":
                review.append("Only horizontal CRS transformation was applied; Z values were passed through unchanged. A declared vertical CRS/Geoid operation is required to transform elevations.")
        points = [ControlPoint(str(p["id"]), _finite(p["x"], "control x"), _finite(p["y"], "control y"),
                               _finite(p["z"], "control z"), str(p["crs"]),
                               None if p.get("horizontal_accuracy") is None else _finite(p["horizontal_accuracy"], "horizontal accuracy"),
                               None if p.get("vertical_accuracy") is None else _finite(p["vertical_accuracy"], "vertical accuracy"))
                  for p in raw_points]
        if points and not crs:
            findings.append("EXPECTED_HORIZONTAL_CRS_MISSING")
        elif points:
            findings.extend(validate_control_network(points, crs, payload.get("max_horizontal_accuracy")))
        boundary_area = None
        if payload.get("boundary_xy"):
            boundary_area = _polygon_area(payload["boundary_xy"])
        alignment_length = None
        if payload.get("alignment_xy"):
            chainages = alignment_chainages(payload["alignment_xy"])
            alignment_length = chainages[-1]
        if not points:
            review.append("No survey control points were supplied; site datum cannot be independently verified.")
        if not payload.get("vertical_datum"):
            review.append("Vertical datum is not declared.")
        return self._out(STAGE_IDS[0], {"control_points_checked": len(points), "horizontal_crs": crs,
            "vertical_datum": payload.get("vertical_datum"), "boundary_area_in_input_units2": boundary_area,
            "alignment_length_in_input_units": alignment_length, "proj_transformation": proj_report},
            findings, review=review,
            dependency_digests=envelope.get("dependency_digests", {}))

    def _architecture(self, envelope, context):
        from ..stages.architecture_detail import WallLayer, CompositeWall, HostedOpening, validate_wall_openings
        from ..stages.architecture import Space, analyze_spaces
        dependencies = envelope["dependencies"]
        _summary_dependency(dependencies, (STAGE_IDS[0],))
        payload = envelope["inputs"]["payload"]
        walls = []
        for w in payload.get("walls", ()):
            layers = tuple(WallLayer(str(x["material_id"]), _finite(x["thickness_mm"], "wall layer thickness"),
                                     str(x.get("function", "core"))) for x in w["layers"])
            walls.append(CompositeWall(str(w["id"]), tuple(tuple(_finite(v, "wall axis") for v in p) for p in w["axis"]),
                                       _finite(w.get("base_z_mm", 0), "wall base z"), _finite(w["height_mm"], "wall height"),
                                       layers, str(w["level_id"]), bool(w.get("external", False))))
        openings = [HostedOpening(str(o["id"]), str(o["host_wall_id"]), _finite(o["centre_station_mm"], "opening station"),
                                  _finite(o["width_mm"], "opening width"), _finite(o.get("sill_mm", 0), "opening sill"),
                                  _finite(o["head_mm"], "opening head"), str(o.get("kind", "opening")))
                    for o in payload.get("openings", ())]
        wall_reports = [validate_wall_openings(w, openings) for w in walls]
        space_models = [Space(str(s["id"]), tuple(tuple(_finite(v, "space coordinate") for v in p) for p in s["polygon_xy"]),
                              str(s["level_id"]), str(s.get("name", ""))) for s in payload.get("spaces", ())]
        space_report = analyze_spaces(space_models) if space_models else None
        findings = [f"{r.wall_id}: {msg}" for r in wall_reports for msg in r.findings]
        if space_report:
            findings.extend(space_report.warnings)
        review = []
        parametric_metrics = {"performed": False}
        parametric_manifest = payload.get("parametric_manifest")
        manifest_path = payload.get("parametric_manifest_path")
        if parametric_manifest is not None and manifest_path:
            raise ValueError("provide parametric_manifest or parametric_manifest_path, not both")
        if manifest_path:
            path = Path(str(manifest_path)).expanduser()
            if not path.is_file():
                raise FileNotFoundError(f"parametric manifest not found: {path}")
            parametric_manifest = json.loads(path.read_text(encoding="utf-8"))
        if parametric_manifest is not None:
            from .parametric_model import ParametricDocument
            model = ParametricDocument.from_manifest(parametric_manifest)
            solid_document, rebuild = model.recompute()
            solid_validation = solid_document.validate()
            if not solid_validation.get("valid", False):
                findings.append("PARAMETRIC_BREP_INTEGRITY_VALIDATION_FAILED")
            mapping = payload.get("parametric_body_to_element", {})
            if not isinstance(mapping, Mapping):
                raise TypeError("parametric_body_to_element must be an object mapping body IDs to BIM element IDs")
            unknown_bodies = sorted(set(mapping) - set(solid_document.bodies))
            if unknown_bodies:
                findings.append("PARAMETRIC_BIM_MAPPING_REFERENCES_UNKNOWN_BODIES:" + ",".join(unknown_bodies))
            mapped_elements = [str(v).strip() for v in mapping.values()]
            if any(not value for value in mapped_elements) or len(mapped_elements) != len(set(mapped_elements)):
                findings.append("PARAMETRIC_BIM_MAPPING_HAS_EMPTY_OR_DUPLICATE_ELEMENT_IDS")
            parametric_metrics = {"performed": True, "feature_count": len(rebuild.feature_order),
                "feature_order": list(rebuild.feature_order), "body_count": len(rebuild.body_ids),
                "body_ids": list(rebuild.body_ids), "volumes_mm3": dict(rebuild.volumes_mm3),
                "model_digest": rebuild.model_digest, "warnings": list(rebuild.warnings),
                "brep_integrity_valid": bool(solid_validation.get("valid", False)),
                "body_to_element_mapping": dict(mapping), "mapped_body_count": len(mapping)}
            if not mapping:
                review.append("Parametric BREP was regenerated, but no body-to-BIM element mapping was supplied.")
        if not walls and not space_models and not parametric_metrics["performed"]:
            review.append("No walls, spaces or parametric BREP manifest were supplied; architectural quantities/topology were not evaluated.")
        return self._out(STAGE_IDS[1], {"walls_checked": len(walls), "openings_checked": len(openings),
            "wall_gross_volume_mm3": sum(r.gross_volume_mm3 for r in wall_reports),
            "wall_net_volume_mm3": sum((r.net_volume_mm3 or 0.0) for r in wall_reports),
            "space_count_valid": len(space_report.metrics) if space_report else 0,
            "space_adjacency": list(space_report.adjacency) if space_report else [],
            "space_areas_input_units2": {k:v.area for k,v in (space_report.metrics.items() if space_report else ())},
            "native_parametric_brep": parametric_metrics},
            findings, review=review, dependency_digests=envelope.get("dependency_digests", {}))

    def _structural(self, envelope, context):
        from ..stages.fem import FrameNode, FrameMember, NodalLoad, solve_linear_frame_2d, verify_frame_result
        dependencies = envelope["dependencies"]
        _summary_dependency(dependencies, (STAGE_IDS[0], STAGE_IDS[1]))
        payload = envelope["inputs"]["payload"]
        findings, review = [], []
        metrics = {"analysis_performed": False, "frame_analysis": None,
                   "shell_plate_analysis": None, "solid_tet4_analysis": None}
        frame = payload.get("frame")
        if frame:
            nodes = [FrameNode(str(n["id"]), _finite(n["x"], "node x"), _finite(n["y"], "node y")) for n in frame["nodes"]]
            members = [FrameMember(str(m["id"]), str(m["start"]), str(m["end"]),
                                   _finite(m["elastic_modulus"], "E"), _finite(m["area"], "A"),
                                   _finite(m["second_moment"], "I")) for m in frame["members"]]
            loads = [NodalLoad(str(l["node_id"]), _finite(l.get("fx",0), "load fx"),
                               _finite(l.get("fy",0), "load fy"), _finite(l.get("moment",0), "load moment"))
                     for l in frame.get("loads", ())]
            supports = tuple(str(v) for v in frame["supports"])
            result = solve_linear_frame_2d(nodes, members, supports, loads)
            check = verify_frame_result(nodes, members, supports, loads, result,
                                        force_tolerance=float(frame.get("force_tolerance", 1e-5)),
                                        moment_tolerance=float(frame.get("moment_tolerance", 1e-5)))
            if not check["equilibrium_passed"]:
                findings.append("FRAME_GLOBAL_EQUILIBRIUM_CHECK_FAILED")
            metrics["frame_analysis"] = {"solver": result.solver, "node_count": len(nodes),
                "member_count": len(members), "displacements": result.displacements,
                "reactions": result.reactions, "max_free_dof_residual": result.max_free_dof_residual,
                "equilibrium": check, "strain_energy": result.strain_energy}
            # Preserve the original stage result keys for existing dev.4 clients.
            metrics.update(metrics["frame_analysis"])
            review.append("Linear-elastic 2D frame analysis is not a building-code design/check or professional structural approval.")
            metrics["analysis_performed"] = True
        shell = payload.get("shell_plate")
        if shell:
            from ..stages.shell_fem import ShellNode, Q4Plate, solve_mindlin_reissner_q4
            shell_nodes = [ShellNode(str(n["id"]), _finite(n["x_m"], "shell x_m"), _finite(n["y_m"], "shell y_m"))
                           for n in shell["nodes"]]
            shell_elements = [Q4Plate(str(e["id"]), tuple(str(x) for x in e["nodes"]))
                             for e in shell["elements"]]
            shell_restraints = {str(k): tuple(bool(x) for x in v) for k,v in shell["restraints"].items()}
            shell_loads = {str(k): tuple(_finite(x, "shell nodal load") for x in v)
                           for k,v in shell.get("nodal_loads", {}).items()}
            shell_pressures = {str(k): _finite(v, "shell element pressure")
                               for k,v in shell.get("element_pressure_n_m2", {}).items()}
            result = solve_mindlin_reissner_q4(shell_nodes, shell_elements,
                youngs_modulus_pa=_finite(shell["youngs_modulus_pa"], "shell E"),
                poisson_ratio=_finite(shell["poisson_ratio"], "shell poisson ratio"),
                thickness_m=_finite(shell["thickness_m"], "shell thickness"),
                restraints=shell_restraints, nodal_loads=shell_loads,
                element_pressure_n_m2=shell_pressures,
                shear_correction=_finite(shell.get("shear_correction", 5.0/6.0), "shell shear correction"),
                tolerance=_finite(shell.get("tolerance", 1e-8), "shell equilibrium tolerance"))
            if not result["global_equilibrium_passed"]:
                findings.append("SHELL_PLATE_GLOBAL_EQUILIBRIUM_CHECK_FAILED")
            metrics["shell_plate_analysis"] = result
            metrics["analysis_performed"] = True
            review.append("Q4 MITC4 result is a flat isotropic plate-bending analysis, not a general 6-DOF shell or code-compliant slab design.")
        solid = payload.get("solid_tet4")
        if solid:
            from ..stages.solid_fem import SolidNode, Tet4, solve_tet4_static
            solid_nodes = [SolidNode(str(n["id"]), _finite(n["x_m"], "solid x"),
                                     _finite(n["y_m"], "solid y"), _finite(n["z_m"], "solid z"))
                           for n in solid["nodes"]]
            solid_elements = [Tet4(str(e["id"]), tuple(str(x) for x in e["nodes"]))
                              for e in solid["elements"]]
            solid_restraints = {str(k): tuple(v) for k,v in solid["restraints"].items()}
            solid_loads = {str(k): tuple(_finite(x, "solid nodal load N") for x in v)
                           for k,v in solid.get("loads_n", {}).items()}
            result = solve_tet4_static(solid_nodes, solid_elements,
                youngs_modulus_pa=_finite(solid["youngs_modulus_pa"], "solid E"),
                poisson_ratio=_finite(solid["poisson_ratio"], "solid poisson ratio"),
                density_kg_m3=_finite(solid.get("density_kg_m3", 7850.0), "solid density"),
                restraints=solid_restraints, loads_n=solid_loads)
            if not result["global_force_balance_passed"]:
                findings.append("SOLID_TET4_GLOBAL_FORCE_BALANCE_FAILED")
            metrics["solid_tet4_analysis"] = result
            metrics["analysis_performed"] = True
            review.append("Tet4 result is small-strain isotropic linear elasticity; contact, plasticity, nonlinear geometry and code design checks are not included.")
        if not metrics["analysis_performed"]:
            review.append("No structural analytical model was supplied; frame, plate and solid FEM analyses were not evaluated.")
        return self._out(STAGE_IDS[2], metrics, findings, review=review,
                         dependency_digests=envelope.get("dependency_digests", {}))

    def _mep(self, envelope, context):
        from ..stages.mep import NetworkEdge, AABB, Segment3D, analyze_network, analyze_segment_clearances, calculate_pipe_headloss
        dependencies = envelope["dependencies"]
        _summary_dependency(dependencies, (STAGE_IDS[0], STAGE_IDS[1], STAGE_IDS[2]))
        payload = envelope["inputs"]["payload"]
        edges = [NetworkEdge(str(e["id"]), str(e["start"]), str(e["end"]), str(e["system_id"]), str(e["discipline"]))
                 for e in payload.get("edges", ())]
        boxes = [AABB(str(b["id"]), tuple(_finite(v,"AABB minimum") for v in b["minimum"]),
                      tuple(_finite(v,"AABB maximum") for v in b["maximum"]), str(b["discipline"]))
                 for b in payload.get("boxes", ())]
        network = analyze_network(edges, payload.get("declared_nodes", ()), boxes=boxes,
                                  clearance=_finite(payload.get("clearance",0), "MEP clearance"))
        segments = [Segment3D(str(s["id"]), tuple(_finite(v,"segment start") for v in s["start"]),
                              tuple(_finite(v,"segment end") for v in s["end"]), _finite(s["radius"],"segment radius"),
                              str(s["discipline"]), str(s.get("system_id",""))) for s in payload.get("segments", ())]
        clearances = analyze_segment_clearances(segments, _finite(payload.get("required_segment_clearance",0), "required clearance"))
        pipe_results = {}
        for pipe in payload.get("pipes", ()):
            pipe_results[str(pipe["id"])] = calculate_pipe_headloss(
                _finite(pipe["flow_m3_s"],"flow"), _finite(pipe["diameter_m"],"diameter"),
                _finite(pipe["length_m"],"length"), _finite(pipe.get("roughness_m",0),"roughness"),
                _finite(pipe.get("density_kg_m3",998.2),"density"),
                _finite(pipe.get("dynamic_viscosity_pa_s",0.001002),"viscosity"),
                _finite(pipe.get("minor_loss_coefficient",0),"minor loss"))
        findings = []
        if network.dangling_nodes: findings.append("MEP_NETWORK_DANGLING_NODES")
        if network.mixed_system_edges: findings.append("MEP_MIXED_SYSTEM_JUNCTIONS")
        if network.clashes: findings.append("MEP_AABB_CROSS_DISCIPLINE_CLASHES")
        if clearances: findings.append("MEP_SEGMENT_CLEARANCE_DEFICITS")
        review = ["MEP topology and selected hydraulic checks do not constitute full HVAC/electrical/fire-code design approval."]
        if not edges and not boxes and not segments and not payload.get("pipes"):
            review.append("No MEP routes, systems or equipment checks were supplied.")
        metrics = {"edge_count": len(edges), "connected_components": network.components,
                   "dangling_edges": network.dangling_nodes, "mixed_system_edges": network.mixed_system_edges,
                   "AABB_clashes": network.clashes,
                   "segment_clearance_findings": [asdict(x) for x in clearances], "pipe_headloss": pipe_results}
        if payload.get("three_phase"):
            from ..stages.three_phase_power import ThreePhaseBus, ThreePhaseBranch, solve_unbalanced_three_phase_power_flow
            tp = payload["three_phase"]
            def cpx(value): return complex(float(value[0]), float(value[1]))
            buses = [ThreePhaseBus(str(b["id"]), str(b["kind"]),
                    tuple(cpx(v) for v in b.get("load_pu", ([0,0],[0,0],[0,0]))),
                    tuple(cpx(v) for v in b.get("slack_voltage_pu", ([1,0],[-.5,-.8660254037844386],[-.5,.8660254037844386]))))
                     for b in tp["buses"]]
            branches = [ThreePhaseBranch(str(b["id"]), str(b["start"]), str(b["end"]),
                         tuple(tuple(cpx(v) for v in row) for row in b["z_abc_pu"])) for b in tp["branches"]]
            power = solve_unbalanced_three_phase_power_flow(buses, branches, base_mva=_finite(tp["base_mva"],"base MVA"),
                tolerance=_finite(tp.get("tolerance",1e-9),"power-flow tolerance"),
                max_iterations=int(tp.get("max_iterations",40)))
            metrics["three_phase_power_flow"] = power
            if abs(power["real_power_balance_residual_pu"]) > float(tp.get("power_balance_tolerance_pu",1e-6)):
                findings.append("THREE_PHASE_REAL_POWER_BALANCE_FAILED")
        return self._out(STAGE_IDS[3], metrics, findings, review=review,
                         dependency_digests=envelope.get("dependency_digests", {}))

    def _bim_exchange(self, envelope, context):
        from ..stages.bim import Requirement, validate_requirements
        from ..adapters.ifc_interop_lab import IfcInteropLab
        dependencies = envelope["dependencies"]
        _summary_dependency(dependencies, (STAGE_IDS[1], STAGE_IDS[2], STAGE_IDS[3]))
        payload = envelope["inputs"]["payload"]
        elements = _canonical(payload.get("elements", ()))
        requirements = [Requirement(str(r["name"]), str(r["property_name"]), bool(r.get("required",True)),
                                    tuple(str(x) for x in r.get("allowed_values", ())))
                        for r in payload.get("requirements", ())]
        req_findings = validate_requirements(elements, requirements)
        findings = [f"{x.element_id}:{x.requirement}:{x.code}" for x in req_findings]
        architecture_output = dependencies[STAGE_IDS[1]]
        native_brep = architecture_output.get("metrics", {}).get("native_parametric_brep", {})
        body_to_element = native_brep.get("body_to_element_mapping", {})
        semantic_element_ids = {str(item.get("id")) for item in elements}
        mapped_element_ids = {str(value) for value in body_to_element.values()}
        missing_mapped_elements = sorted(mapped_element_ids - semantic_element_ids)
        if missing_mapped_elements:
            findings.append("PARAMETRIC_BREP_WITHOUT_CANONICAL_BIM_ELEMENT:" + ",".join(missing_mapped_elements))
        metrics = {"elements_checked": len(elements), "internal_requirements_checked": len(requirements),
                   "internal_requirement_findings": len(findings),
                   "parametric_bim_links_checked": len(body_to_element),
                   "parametric_bim_link_findings": missing_mapped_elements,
                   "ifc_exchange_performed": False,
                   "ifc_native_authoring_performed": False,
                   "ids_execution_performed": False, "cobie_validation_performed": False,
                   "bcf_issue_package_performed": False,
                   "native_ifc_dependencies": IfcInteropLab().dependency_status(),
                   "certification": "not_claimed"}
        review = []
        if payload.get("ifc_authoring"):
            spec = payload["ifc_authoring"]
            from ..adapters.ifc_authoring import IfcNativeAuthoring
            factory = self.ifc_authoring_factory or IfcNativeAuthoring
            adapter = factory()
            session = adapter.create_project(str(spec["project_name"]), schema=str(spec.get("schema", "IFC4X3")))
            adapter.create_spatial_hierarchy(session, site_name=str(spec["site_name"]),
                building_name=str(spec["building_name"]), storey_name=str(spec["storey_name"]),
                elevation_m=_finite(spec.get("elevation_m", 0.0), "IFC storey elevation"))
            for product in spec.get("products", ()):
                adapter.add_product(session, ifc_class=str(product["ifc_class"]), name=str(product["name"]),
                    properties=dict(product.get("properties", {})), tag=product.get("tag"),
                    placement_m=tuple(_finite(v, "IFC product placement") for v in product.get("placement_m", (0,0,0))),
                    wall_geometry=product.get("wall_geometry"), pset_name=str(product.get("pset_name", "Pset_ContinuumProperties")))
            authored = adapter.write(session, spec["output_path"])
            metrics["ifc_native_authoring"] = authored
            metrics["ifc_native_authoring_performed"] = True
            metrics["ifc_exchange_performed"] = True
            metrics["ifc_schema_target"] = str(spec.get("schema", "IFC4X3"))
            review.append("IFC file was authored through the optional IfcOpenShell adapter; schema/IDS/GlobalId and round-trip acceptance still require independent validation.")
            if spec.get("validate_after_authoring"):
                payload = {**payload, "ifc_path": authored["path"]}
        if payload.get("ifc_path"):
            lab = IfcInteropLab()
            validation = lab.validate_ifc(payload["ifc_path"], ids_path=payload.get("ids_path"))
            metrics["ifc_validation"] = validation
            metrics["ifc_exchange_performed"] = True
            metrics["ids_execution_performed"] = bool(payload.get("ids_path"))
            if not validation.get("passed"):
                findings.append("NATIVE_IFC_SCHEMA_OR_IDS_VALIDATION_FAILED")
        elif not metrics["ifc_native_authoring_performed"]:
            review.append("No real IFC file was supplied; IFC schema/EXPRESS, IDS, GlobalId and native round-trip gates remain untested.")
        if payload.get("bcf_output_path"):
            from ..adapters.bcf import BcfXmlAdapter
            topics = payload.get("bcf_topics", ())
            bcf_result = BcfXmlAdapter().create_issue_package(
                payload["bcf_output_path"], str(payload.get("bcf_project_name", self.project_id)), topics)
            metrics["bcf_issue_package"] = bcf_result
            metrics["bcf_issue_package_performed"] = True
        if payload.get("bcf_input_path"):
            from ..adapters.bcf import BcfXmlAdapter
            metrics["bcf_import"] = BcfXmlAdapter().read_issue_package(payload["bcf_input_path"])
        if payload.get("cobie_workbook_path"):
            result = IfcInteropLab.validate_cobie_workbook(payload["cobie_workbook_path"], payload["cobie_contract"])
            metrics["cobie_validation"] = result
            metrics["cobie_validation_performed"] = True
            if not result.get("passed"):
                findings.append("COBIE_PROJECT_CONTRACT_FAILED")
        if not elements and not requirements and not payload.get("ifc_path"):
            review.append("No canonical BIM elements or exchange requirements were supplied.")
        return self._out(STAGE_IDS[4], metrics, findings, review=review,
                         dependency_digests=envelope.get("dependency_digests", {}))

    def _construction_delivery(self, envelope, context):
        from ..stages.quantity_takeoff import QuantityRule, extract_bim_quantities
        from ..stages.construction import Activity
        from ..stages.calendar_schedule import WorkCalendar, cpm_on_calendar
        dependencies = envelope["dependencies"]
        _summary_dependency(dependencies, (STAGE_IDS[1], STAGE_IDS[2], STAGE_IDS[3], STAGE_IDS[4]))
        payload = envelope["inputs"]["payload"]
        rules = [QuantityRule(str(r["id"]), str(r["element_kind"]), str(r["output_name"]), str(r["method"]),
                              str(r["unit"]), tuple(str(x) for x in r.get("property_names", ())))
                 for r in payload.get("quantity_rules", ())]
        quantities, qto_findings = extract_bim_quantities(payload.get("qto_elements", ()), rules)
        activities = [Activity(str(a["id"]), float(a["duration"]), tuple(str(x) for x in a.get("predecessors", ())))
                      for a in payload.get("activities", ())]
        schedule_payload = None
        if activities:
            cal = payload.get("calendar", {})
            calendar = WorkCalendar(tuple(int(x) for x in cal.get("working_weekdays", (0,1,2,3,4))),
                                    frozenset(date.fromisoformat(x) for x in cal.get("holidays", ())),
                                    str(cal.get("calendar_id", "project-calendar")))
            schedule = cpm_on_calendar(activities, date.fromisoformat(payload["project_start"]), calendar)
            schedule_payload = {"early_start":{k:v.isoformat() for k,v in schedule.early_start.items()},
                "early_finish":{k:v.isoformat() for k,v in schedule.early_finish.items()},
                "total_float_workdays":schedule.total_float_workdays,
                "critical_path":schedule.critical_path,"project_finish":schedule.project_finish.isoformat(),
                "calendar_id":schedule.calendar_id}
        review = []
        findings = [f"{x['element_id']}:{x['rule_id']}:{x['code']}" for x in qto_findings]
        if not activities: review.append("No construction activity network was supplied; 4D schedule was not evaluated.")
        if not rules: review.append("No project-specific quantity rules were supplied; QTO was not evaluated.")
        qto_payload = [{"element_id":q.element_id,"rule_id":q.rule_id,"quantity_name":q.quantity_name,
                        "value":q.value,"unit":q.unit,"method":q.method,
                        "source_evidence_ids":q.source_evidence_ids,"derivation_digest":q.derivation_digest}
                       for q in quantities]
        native_brep_qto = []
        if payload.get("include_parametric_brep_volumes", False):
            from ..core.contracts import canonical_digest
            architecture_output = dependencies[STAGE_IDS[1]]
            native_brep = architecture_output.get("metrics", {}).get("native_parametric_brep", {})
            volumes = native_brep.get("volumes_mm3", {})
            body_to_element = native_brep.get("body_to_element_mapping", {})
            architecture_digest = envelope.get("dependency_digests", {}).get(STAGE_IDS[1])
            if not volumes or not body_to_element:
                findings.append("NATIVE_BREP_QTO_REQUESTED_WITHOUT_REGENERATED_MAPPED_BODIES")
            elif not architecture_digest:
                findings.append("NATIVE_BREP_QTO_MISSING_ARCHITECTURE_EVIDENCE_DIGEST")
            else:
                for body_id, element_id in sorted(body_to_element.items()):
                    if body_id not in volumes:
                        findings.append(f"NATIVE_BREP_QTO_BODY_VOLUME_MISSING:{body_id}")
                        continue
                    value = float(volumes[body_id])
                    evidence = [architecture_digest]
                    derivation = canonical_digest({"body_id":body_id,"element_id":element_id,
                        "volume_mm3":value,"source_stage_digest":architecture_digest,
                        "method":"native_brep_volume"})
                    record = {"element_id":str(element_id),"rule_id":"NATIVE-BREP-VOLUME",
                        "quantity_name":"native_solid_volume","value":value,"unit":"mm3",
                        "method":"native_brep_volume","source_evidence_ids":evidence,
                        "derivation_digest":derivation}
                    native_brep_qto.append(record)
                qto_payload.extend(native_brep_qto)
        return self._out(STAGE_IDS[5], {"quantity_record_count":len(qto_payload), "quantities":qto_payload,
            "native_brep_quantity_count":len(native_brep_qto),
            "quantity_findings":qto_findings, "schedule":schedule_payload,
            "pricing_performed":False,"resource_leveling_performed":False}, findings, review=review,
            dependency_digests=envelope.get("dependency_digests", {}))

    def _digital_twin(self, envelope, context):
        from ..stages.digital_twin import TelemetryPoint, validate_telemetry, summarize_telemetry_window
        from ..stages.digital_twin_stream import TelemetryEventStore
        dependencies = envelope["dependencies"]
        _summary_dependency(dependencies, (STAGE_IDS[4], STAGE_IDS[5]))
        payload = envelope["inputs"]["payload"]
        assets = tuple(str(x) for x in payload.get("asset_ids", ()))
        allowed = tuple(str(x) for x in payload.get("allowed_metrics", ()))
        points = []
        for p in payload.get("telemetry_points", ()):
            timestamp = datetime.fromisoformat(str(p["timestamp"]).replace("Z", "+00:00"))
            points.append(TelemetryPoint(str(p["asset_id"]), str(p["metric"]), _finite(p["value"],"telemetry value"),
                                         str(p["unit"]), timestamp, str(p.get("quality","good"))))
        validation = validate_telemetry(points, assets, allowed)
        metrics = {"known_assets": assets, "telemetry_points_checked":len(points),
                   "telemetry_findings":validation,"live_protocol_connectors_active":False,
                   "cmms_cafm_erp_integrations_active":False}
        if payload.get("telemetry_events"):
            if not self.telemetry_database_path:
                raise ValueError("telemetry_events require telemetry_database_path on workflow construction")
            store = TelemetryEventStore(self.telemetry_database_path)
            ingest = store.ingest(payload["telemetry_events"], known_assets=assets, allowed_metrics=allowed or None)
            metrics["persistent_telemetry_ingest"] = ingest
            metrics["persistent_telemetry_count"] = store.count()
        review = []
        if not points and not payload.get("telemetry_events"):
            review.append("No telemetry was supplied; operational monitoring and commissioning readiness were not evaluated.")
        if validation:
            metrics["telemetry_quality_gate"] = "failed"
        else:
            metrics["telemetry_quality_gate"] = "passed"
        review.append("This workflow does not claim a live MQTT/OPC-UA/BACnet/Modbus connection or asset commissioning approval.")
        return self._out(STAGE_IDS[6], metrics, [f"{a}:{b}" for a,b in validation], review=review,
                         dependency_digests=envelope.get("dependency_digests", {}))
