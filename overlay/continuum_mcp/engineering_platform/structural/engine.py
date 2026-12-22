"""Engine adapters: the structural modules behind the platform's Engine protocol.

Each engine takes the platform's ``EngineContext.options`` and returns an
``EngineResult``. Acceptance is never auto-approved: analysis and design results
come back as REVIEW_REQUIRED with their calculation reports attached, because a
software check is not a professional review (and Amr's rule is that nothing is
presented as approved before it has been reviewed).

Options contract
----------------
``options['frame']``
    {"type": "2d"|"3d", "model": {...}, "cases": {name: [loads]}, "second_order": bool}
``options['concrete']``
    {"items": [{"kind": "beam"|"shear"|"column", ...}]}
``options['steel']``
    {"items": [{"kind": "tension"|"compression"|"flexure"|"shear"|"beam_column", ...}]}
"""
from __future__ import annotations

from dataclasses import asdict
from typing import Any, Mapping, Sequence

from ..core.contracts import (Acceptance, Discipline, EngineContext, EngineResult,
                              EngineeringElement, Finding)

from . import ecp203, ecp205
from .frame2d import (Frame2DModel, Member2D, NodalLoad2D, Node2D, PointLoad2D,
                      Support2D, UniformLoad2D, analyze as analyze_2d,
                      analyze_cases as analyze_cases_2d)
from .frame3d import (Frame3DModel, Member3D, NodalLoad3D, Node3D, PointLoad3D,
                      Support3D, UniformLoad3D, analyze as analyze_3d)
from .loads import (Combination, LoadCase, combine_results, ecp201_combinations,
                    envelope)


def _build_frame_2d(spec: Mapping[str, Any]) -> Frame2DModel:
    nodes = tuple(Node2D(n["id"], float(n["x"]), float(n["y"])) for n in spec["nodes"])
    members = tuple(Member2D(m["id"], m["start"], m["end"], float(m["E"]), float(m["A"]),
                             float(m["I"]), m.get("label", "")) for m in spec["members"])
    supports = tuple(Support2D(s["node"], s.get("ux", True), s.get("uy", True), s.get("rz", False))
                     for s in spec["supports"])
    return Frame2DModel(nodes, members, supports, ())


def _build_loads_2d(loads: Sequence[Mapping[str, Any]]) -> tuple[object, ...]:
    out: list[object] = []
    for load in loads:
        kind = load["kind"]
        if kind == "nodal":
            out.append(NodalLoad2D(load["node"], load.get("fx", 0.0), load.get("fy", 0.0), load.get("mz", 0.0)))
        elif kind == "uniform":
            out.append(UniformLoad2D(load["member"], load.get("wy_start", 0.0), load.get("wy_end"),
                                     load.get("wx_start", 0.0), load.get("wx_end")))
        elif kind == "point":
            out.append(PointLoad2D(load["member"], float(load["position"]),
                                   load.get("wy", 0.0), load.get("wx", 0.0)))
        else:
            raise ValueError(f"unknown 2D load kind {kind!r}")
    return tuple(out)


def _build_frame_3d(spec: Mapping[str, Any]) -> Frame3DModel:
    nodes = tuple(Node3D(n["id"], float(n["x"]), float(n["y"]), float(n["z"])) for n in spec["nodes"])
    members = tuple(Member3D(m["id"], m["start"], m["end"], float(m["E"]), float(m["G"]),
                             float(m["A"]), float(m["Iy"]), float(m["Iz"]), float(m["J"]),
                             m.get("label", ""), float(m.get("roll_deg", 0.0)))
                    for m in spec["members"])
    supports = tuple(Support3D(s["node"], *[s.get(k, False) for k in ("ux", "uy", "uz", "rx", "ry", "rz")])
                     for s in spec["supports"])
    return Frame3DModel(nodes, members, supports, ())


def _build_loads_3d(loads: Sequence[Mapping[str, Any]]) -> tuple[object, ...]:
    out: list[object] = []
    for load in loads:
        kind = load["kind"]
        if kind == "nodal":
            out.append(NodalLoad3D(load["node"], *[float(load.get(k, 0.0))
                                                   for k in ("fx", "fy", "fz", "mx", "my", "mz")]))
        elif kind == "uniform":
            out.append(UniformLoad3D(load["member"], load.get("wy_start", 0.0), load.get("wy_end"),
                                     load.get("wz_start", 0.0), load.get("wz_end"),
                                     load.get("wx_start", 0.0), load.get("wx_end")))
        elif kind == "point":
            out.append(PointLoad3D(load["member"], float(load["position"]),
                                   load.get("wy", 0.0), load.get("wz", 0.0), load.get("wx", 0.0)))
        else:
            raise ValueError(f"unknown 3D load kind {kind!r}")
    return tuple(out)


class FrameAnalysisEngine:
    """Linear / second-order space or plane frame analysis with ECP 201 combinations."""

    name = "structural.frame_analysis"
    version = "1.0.0"
    disciplines = (Discipline.STRUCTURE,)

    def run(self, elements: Sequence[EngineeringElement], context: EngineContext) -> EngineResult:
        spec = context.options.get("frame")
        if not spec:
            return EngineResult(self.name, self.version, [], [
                Finding("FRAME_SPEC_MISSING", "review", "No frame model supplied in options['frame'].")],
                {"analysis_performed": False}, Acceptance.REVIEW_REQUIRED)
        dim = spec.get("type", "2d")
        cases_spec: Mapping[str, Sequence[Mapping[str, Any]]] = spec.get("cases", {})
        findings: list[Finding] = []
        metrics: dict[str, Any] = {"analysis_performed": True, "dimension": dim}

        if dim == "2d":
            model = _build_frame_2d(spec["model"])
            if not cases_spec:
                result = analyze_2d(model.with_loads(_build_loads_2d(spec.get("loads", ()))))
                metrics.update(_summarise_2d(result))
            else:
                case_results = {}
                responses = {}
                for name, loads in cases_spec.items():
                    result = analyze_2d(model.with_loads(_build_loads_2d(loads)))
                    case_results[name] = result
                    responses[name] = _responses_2d(result)
                cases = [LoadCase(name, spec["case_kinds"][name]) for name in cases_spec]
                combos = ecp201_combinations(cases, limit_state=spec.get("limit_state", "ultimate"))
                combined = combine_results(combos, responses)
                env = envelope(combined)
                metrics["combinations"] = {c.id: dict(c.factors) for c in combos}
                metrics["envelope"] = {k: {"max": v.maximum, "max_combination": v.maximum_combination,
                                           "min": v.minimum, "min_combination": v.minimum_combination}
                                       for k, v in env.items()}
                for name, result in case_results.items():
                    metrics.setdefault("cases", {})[name] = _summarise_2d(result)
                    if max(abs(v) for v in result.equilibrium) > 1e-3:
                        findings.append(Finding("FRAME_EQUILIBRIUM", "error",
                                                f"load case {name} does not balance globally", details={"residual": result.equilibrium}))
        elif dim == "3d":
            model = _build_frame_3d(spec["model"])
            loads = _build_loads_3d(spec.get("loads", ()))
            result = analyze_3d(model.with_loads(loads), second_order=bool(spec.get("second_order", False)))
            metrics.update(_summarise_3d(result))
            if max(abs(v) for v in result.equilibrium) > 1e-3:
                findings.append(Finding("FRAME_EQUILIBRIUM", "error", "the space frame does not balance globally",
                                        details={"residual": result.equilibrium}))
        else:
            raise ValueError(f"unknown frame type {dim!r}")

        return EngineResult(self.name, self.version, [], findings, metrics, Acceptance.REVIEW_REQUIRED,
                            performed_checks=("stiffness assembly", "linear solve", "global equilibrium",
                                              "member force recovery"),
                            declared_scope="linear-elastic frame analysis; not a code design")


def _summarise_2d(result) -> dict[str, Any]:
    return {"displacements": {k: list(v) for k, v in result.displacements.items()},
            "reactions": {k: list(v) for k, v in result.reactions.items()},
            "member_end_forces": {k: list(v) for k, v in result.member_end_forces.items()},
            "equilibrium_residual": list(result.equilibrium),
            "max_free_residual": result.max_free_residual}


def _summarise_3d(result) -> dict[str, Any]:
    return {"displacements": {k: list(v) for k, v in result.displacements.items()},
            "reactions": {k: list(v) for k, v in result.reactions.items()},
            "member_end_forces": {k: list(v) for k, v in result.member_end_forces.items()},
            "axial_forces": dict(result.axial_forces),
            "second_order": result.second_order,
            "iterations": result.iterations,
            "equilibrium_residual": list(result.equilibrium),
            "max_free_residual": result.max_free_residual}


def _responses_2d(result) -> dict[str, float]:
    out: dict[str, float] = {}
    for node, values in result.displacements.items():
        for i, value in enumerate(values):
            out[f"u[{node}][{i}]"] = value
    for member, values in result.member_end_forces.items():
        for i, value in enumerate(values):
            out[f"q[{member}][{i}]"] = value
    for node, values in result.reactions.items():
        for i, value in enumerate(values):
            out[f"R[{node}][{i}]"] = value
    return out


class ConcreteDesignEngine:
    name = "structural.concrete_ecp203"
    version = "1.0.0"
    disciplines = (Discipline.STRUCTURE,)

    def run(self, elements: Sequence[EngineeringElement], context: EngineContext) -> EngineResult:
        spec = context.options.get("concrete", {})
        items = spec.get("items", ())
        if not items:
            return EngineResult(self.name, self.version, [], [
                Finding("CONCRETE_ITEMS_MISSING", "review", "No concrete design items in options['concrete'].")],
                {"design_performed": False}, Acceptance.REVIEW_REQUIRED)
        findings: list[Finding] = []
        reports: dict[str, Any] = {}
        metrics: dict[str, Any] = {"design_performed": True, "items": len(items)}
        for index, item in enumerate(items):
            kind = item["kind"]
            concrete = ecp203.Concrete(float(item.get("fcu_mpa", 30.0)), float(item.get("gamma_c", 1.5)))
            steel = ecp203.Reinforcement(float(item.get("fy_mpa", 400.0)), float(item.get("gamma_s", 1.15)))
            label = item.get("id", f"{kind}-{index}")
            if kind == "beam":
                result = ecp203.design_rectangular_beam(
                    float(item["b_mm"]), float(item["h_mm"]), float(item.get("cover_mm", 25.0)),
                    float(item["mu_kNm"]), concrete, steel,
                    bar_dia_mm=float(item.get("bar_dia_mm", 16.0)),
                    stirrup_dia_mm=float(item.get("stirrup_dia_mm", 8.0)))
                reports[label] = result.report.to_dict()
                metrics[label] = {"As_required_mm2": result.as_required_mm2,
                                  "As_provided_mm2": result.as_provided_mm2,
                                  "Mu_capacity_kNm": result.mu_capacity_kNm,
                                  "utilization": result.utilization}
            elif kind == "shear":
                result = ecp203.design_shear(
                    float(item["b_mm"]), float(item["d_mm"]), float(item["vu_kN"]), concrete, steel,
                    stirrup_dia_mm=float(item.get("stirrup_dia_mm", 8.0)),
                    legs=int(item.get("legs", 2)), axial_load_kN=float(item.get("axial_load_kN", 0.0)),
                    edition=str(item.get("edition", "2020")))
                reports[label] = result.report.to_dict()
                metrics[label] = {"spacing_mm": result.spacing_mm, "Vu_capacity_kN": result.vu_capacity_kN}
            elif kind == "column":
                section = ecp203.ColumnSection(
                    float(item["b_mm"]), float(item["h_mm"]), float(item.get("cover_mm", 25.0)),
                    tuple((float(d), int(c)) for d, c in item["bars"]),
                    float(item.get("stirrup_dia_mm", 8.0)))
                result = ecp203.design_column(section, concrete, steel, float(item["pu_kN"]),
                                              float(item.get("mx_kNm", 0.0)), float(item.get("my_kNm", 0.0)))
                reports[label] = result.report.to_dict()
                metrics[label] = {"capacity_kN": result.biaxial_capacity_kN, "utilization": result.utilization}
            else:
                raise ValueError(f"unknown concrete item kind {kind!r}")
            for finding in reports[label]["findings"]:
                findings.append(Finding(finding["code"], finding["severity"],
                                        f"{label}: {finding['message']}", (label,)))
        acceptance = Acceptance.REJECTED if any(f.severity == "error" for f in findings) else Acceptance.REVIEW_REQUIRED
        metrics["reports"] = reports
        return EngineResult(self.name, self.version, [], findings, metrics, acceptance,
                            performed_checks=("flexure", "shear", "column", "detailing limits"),
                            declared_scope="ECP 203 ultimate limit state design, no serviceability checks")


class SteelDesignEngine:
    name = "structural.steel_ecp205"
    version = "1.0.0"
    disciplines = (Discipline.STRUCTURE,)

    def run(self, elements: Sequence[EngineeringElement], context: EngineContext) -> EngineResult:
        spec = context.options.get("steel", {})
        items = spec.get("items", ())
        if not items:
            return EngineResult(self.name, self.version, [], [
                Finding("STEEL_ITEMS_MISSING", "review", "No steel design items in options['steel'].")],
                {"design_performed": False}, Acceptance.REVIEW_REQUIRED)
        findings: list[Finding] = []
        reports: dict[str, Any] = {}
        metrics: dict[str, Any] = {"design_performed": True, "items": len(items)}
        for index, item in enumerate(items):
            label = item.get("id", f"steel-{index}")
            material = ecp205.SteelMaterial.from_grade(item.get("grade", "St 37"))
            section = ecp205.ISection(
                item.get("name", label), float(item["depth_mm"]), float(item["flange_width_mm"]),
                float(item["flange_thickness_mm"]), float(item["web_thickness_mm"]),
                float(item["area_mm2"]), float(item["inertia_y_mm4"]), float(item["inertia_z_mm4"]),
                float(item["torsion_constant_mm4"]), float(item["elastic_modulus_y_mm3"]),
                float(item["plastic_modulus_y_mm3"]))
            kind = item["kind"]
            if kind == "tension":
                result = ecp205.tension_capacity(section, material, net_area_mm2=item.get("net_area_mm2"))
            elif kind == "compression":
                result = ecp205.compression_capacity(section, material, float(item["effective_length_mm"]))
            elif kind == "flexure":
                result = ecp205.flexure_capacity(section, material, float(item["unbraced_length_mm"]),
                                                 cb=float(item.get("cb", 1.0)))
            elif kind == "shear":
                result = ecp205.shear_capacity(section, material)
            elif kind == "beam_column":
                result = ecp205.beam_column_check(section, material, float(item["pu_kN"]),
                                                  float(item["mu_kNm"]), float(item["effective_length_mm"]),
                                                  float(item["unbraced_length_mm"]),
                                                  cb=float(item.get("cb", 1.0)))
            else:
                raise ValueError(f"unknown steel item kind {kind!r}")
            reports[label] = result.report.to_dict()
            metrics[label] = {"capacity_kN": result.capacity_kN, "capacity_kNm": result.capacity_kNm,
                              "utilization": result.utilization}
            for finding in reports[label]["findings"]:
                findings.append(Finding(finding["code"], finding["severity"],
                                        f"{label}: {finding['message']}", (label,)))
        acceptance = Acceptance.REJECTED if any(f.severity == "error" for f in findings) else Acceptance.REVIEW_REQUIRED
        metrics["reports"] = reports
        return EngineResult(self.name, self.version, [], findings, metrics, acceptance,
                            performed_checks=("tension", "compression", "flexure", "shear", "interaction"),
                            declared_scope="ECP 205-LRFD member checks, no connections")
