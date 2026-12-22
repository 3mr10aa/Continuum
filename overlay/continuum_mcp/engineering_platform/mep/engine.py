"""Engine adapters for the MEP modules.

Options contract
----------------
``options['hvac']``
    {"indoor": {"dry_bulb_c": .., "relative_humidity": ..}, "conduction": [...], "solar": [...],
     "people": [...], "lighting": [...], "equipment": [...], "outdoor_air": [...],
     "supply_delta_t_k": 8.0, "ducts": [{"id","flow_lps","length_m","fitting_k"}],
     "balance_paths": {"path": [{...}]}}
``options['fire']``
    {"hazard": "light", "room": {"length_m": .., "width_m": ..}, "k_factor": ..,
     "pump_curve": [[flow, head], ...], "rated_flow_lpm": .., "rated_head_bar": ..}
``options['electrical']``
    {"panel": "main", "circuits": [{"id","description","connected_va","phase","power_factor"}],
     "feed": {"current_a": .., "length_m": .., "three_phase": true}}
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..core.contracts import (Acceptance, Discipline, EngineContext, EngineResult,
                              EngineeringElement, Finding)
from ..structural.report import CalculationReport

from .electrical import Circuit, panel_schedule, select_cable
from .fire import (HAZARDS, Pipe, SprinklerHead, fire_pump_check, solve_sprinkler_tree,
                   sprinkler_layout)
from .hvac import (AirflowGain, ConductionGain, CoolingLoadResult, DuctSection, PeopleGain,
                   PowerGain, SolarGain, balance_paths, cooling_load, size_duct_system)
from .psychrometrics import AirState


def _air_state(spec: Mapping[str, Any]) -> AirState:
    if "humidity_ratio" in spec:
        return AirState(float(spec["dry_bulb_c"]), float(spec["humidity_ratio"]))
    return AirState.from_rh(float(spec["dry_bulb_c"]), float(spec.get("relative_humidity", 0.5)))


def _findings(report: CalculationReport, prefix: str = "") -> list[Finding]:
    return [Finding(f["code"], f["severity"], f"{prefix}{f['message']}", (), {"reference": f["reference"]})
            for f in report.findings]


class HvacEngine:
    name = "mep.hvac"
    version = "1.0.0"
    disciplines = (Discipline.MECHANICAL,)

    def run(self, elements: Sequence[EngineeringElement], context: EngineContext) -> EngineResult:
        spec = context.options.get("hvac")
        if not spec:
            return EngineResult(self.name, self.version, [], [
                Finding("HVAC_SPEC_MISSING", "review", "No HVAC input in options['hvac'].")],
                {"calculated": False}, Acceptance.REVIEW_REQUIRED)
        indoor = _air_state(spec.get("indoor", {"dry_bulb_c": 24.0, "relative_humidity": 0.5}))
        findings: list[Finding] = []
        metrics: dict[str, Any] = {"calculated": True}

        load = cooling_load(
            indoor,
            conduction=[ConductionGain(**item) for item in spec.get("conduction", ())],
            solar=[SolarGain(**item) for item in spec.get("solar", ())],
            people=[PeopleGain(**item) for item in spec.get("people", ())],
            lighting=[PowerGain(**item) for item in spec.get("lighting", ())],
            equipment=[PowerGain(**item) for item in spec.get("equipment", ())],
            outdoor_air=[AirflowGain(item["id"], float(item["airflow_lps"]),
                                     _air_state(item["outdoor"]), _air_state(item["indoor"]))
                         for item in spec.get("outdoor_air", ())],
            supply_delta_t_k=float(spec.get("supply_delta_t_k", 8.0)),
            diversity=float(spec.get("diversity", 1.0)))
        findings.extend(_findings(load.report, "cooling load: "))
        metrics["cooling_load"] = {"sensible_w": load.sensible_w, "latent_w": load.latent_w,
                                   "total_w": load.total_w, "shr": load.shr,
                                   "supply_airflow_lps": load.supply_airflow_lps,
                                   "report": load.report.to_dict()}

        if spec.get("ducts"):
            ducts = size_duct_system([DuctSection(**item) for item in spec["ducts"]],
                                     fan_efficiency=float(spec.get("fan_efficiency", 0.65)))
            findings.extend(_findings(ducts.report, "ducts: "))
            metrics["ducts"] = {"sections": ducts.sections, "total_pressure_pa": ducts.total_pressure_pa,
                                "fan_power_kw": ducts.fan_power_kw, "report": ducts.report.to_dict()}
        if spec.get("balance_paths"):
            paths = {name: [DuctSection(**section) for section in sections]
                     for name, sections in spec["balance_paths"].items()}
            balance = balance_paths(paths)
            findings.extend(_findings(balance.report, "balancing: "))
            metrics["balancing"] = {"path_pressures_pa": balance.path_pressures_pa,
                                    "damper_pa": balance.damper_pa, "report": balance.report.to_dict()}

        acceptance = Acceptance.REJECTED if any(f.severity == "error" for f in findings) else Acceptance.REVIEW_REQUIRED
        return EngineResult(self.name, self.version, [], findings, metrics, acceptance,
                            performed_checks=("cooling load", "psychrometrics", "duct sizing", "balancing"),
                            declared_scope="room cooling load and duct sizing; not an equipment selection")


class FireEngine:
    name = "mep.fire"
    version = "1.0.0"
    disciplines = (Discipline.FIRE,)

    def run(self, elements: Sequence[EngineeringElement], context: EngineContext) -> EngineResult:
        spec = context.options.get("fire")
        if not spec:
            return EngineResult(self.name, self.version, [], [
                Finding("FIRE_SPEC_MISSING", "review", "No fire input in options['fire'].")],
                {"calculated": False}, Acceptance.REVIEW_REQUIRED)
        hazard_key = spec.get("hazard", "light")
        if hazard_key not in HAZARDS:
            raise ValueError(f"unknown hazard class {hazard_key!r}; known: {sorted(HAZARDS)}")
        hazard = HAZARDS[hazard_key]
        findings: list[Finding] = []
        metrics: dict[str, Any] = {"calculated": True, "hazard": hazard_key}

        layout = sprinkler_layout(float(spec["room"]["length_m"]), float(spec["room"]["width_m"]), hazard)
        findings.extend(_findings(layout.report, "layout: "))
        metrics["layout"] = {"count": layout.count, "coverage_m2": layout.coverage_m2,
                             "spacing_m": [layout.spacing_along_m, layout.spacing_between_m],
                             "report": layout.report.to_dict()}

        if spec.get("heads") and spec.get("pipes"):
            heads = [SprinklerHead(item["id"], item["node"], float(item["k_factor_lpm_bar"]),
                                   float(item["coverage_m2"])) for item in spec["heads"]]
            pipes = [Pipe(item["id"], item["upstream"], item["downstream"], float(item["length_m"]),
                          float(item["diameter_mm"]), float(item.get("c_factor", 120.0)),
                          float(item.get("elevation_change_m", 0.0))) for item in spec["pipes"]]
            hydraulic = solve_sprinkler_tree(heads, pipes, spec.get("source_node", "source"), hazard)
            findings.extend(_findings(hydraulic.report, "hydraulics: "))
            metrics["hydraulics"] = {"supply_flow_lpm": hydraulic.supply_flow_lpm,
                                     "supply_pressure_bar": hydraulic.supply_pressure_bar,
                                     "head_flows_lpm": hydraulic.head_flows_lpm,
                                     "iterations": hydraulic.iterations,
                                     "report": hydraulic.report.to_dict()}
            if spec.get("pump_curve"):
                pump = fire_pump_check([tuple(point) for point in spec["pump_curve"]],
                                       rated_flow_lpm=float(spec["rated_flow_lpm"]),
                                       rated_head_bar=float(spec["rated_head_bar"]),
                                       demand_flow_lpm=hydraulic.supply_flow_lpm,
                                       demand_pressure_bar=hydraulic.supply_pressure_bar)
                findings.extend(_findings(pump.report, "pump: "))
                metrics["pump"] = {"report": pump.report.to_dict()}

        acceptance = Acceptance.REJECTED if any(f.severity == "error" for f in findings) else Acceptance.REVIEW_REQUIRED
        return EngineResult(self.name, self.version, [], findings, metrics, acceptance,
                            performed_checks=("density/area", "spacing", "hydraulics", "pump envelope"),
                            declared_scope="NFPA 13 tree hydraulic calculation; not a full system design")


class ElectricalEngine:
    name = "mep.electrical"
    version = "1.0.0"
    disciplines = (Discipline.ELECTRICAL,)

    def run(self, elements: Sequence[EngineeringElement], context: EngineContext) -> EngineResult:
        spec = context.options.get("electrical")
        if not spec:
            return EngineResult(self.name, self.version, [], [
                Finding("ELECTRICAL_SPEC_MISSING", "review", "No electrical input in options['electrical'].")],
                {"calculated": False}, Acceptance.REVIEW_REQUIRED)
        findings: list[Finding] = []
        metrics: dict[str, Any] = {"calculated": True}
        circuits = [Circuit(item["id"], item.get("description", item["id"]),
                            float(item["connected_va"]), item.get("phase", "1"),
                            item.get("demand_factor"), float(item.get("power_factor", 0.9)),
                            item.get("voltage_v")) for item in spec.get("circuits", ())]
        if circuits:
            panel = panel_schedule(circuits, voltage_3ph=float(spec.get("voltage_3ph", 400.0)),
                                   voltage_1ph=float(spec.get("voltage_1ph", 230.0)),
                                   panel_name=spec.get("panel", "main"))
            findings.extend(_findings(panel.report, "panel: "))
            metrics["panel"] = {"total_connected_va": panel.total_connected_va,
                                "total_demand_va": panel.total_demand_va,
                                "total_current_a": panel.total_current_a,
                                "phase_balance_a": panel.phase_balance_a,
                                "report": panel.report.to_dict()}
        feed = spec.get("feed")
        if feed:
            cable = select_cable(float(feed["current_a"]), float(feed["length_m"]),
                                 three_phase=bool(feed.get("three_phase", True)),
                                 voltage_v=float(feed.get("voltage_v", 400.0)),
                                 ambient_c=float(feed.get("ambient_c", 30.0)),
                                 circuits=int(feed.get("circuits", 1)),
                                 max_voltage_drop_percent=float(feed.get("max_voltage_drop_percent", 5.0)))
            findings.extend(_findings(cable.report, "feed cable: "))
            metrics["feed"] = {"size_mm2": cable.selection.size_mm2,
                               "breaker_a": cable.selection.breaker_a,
                               "voltage_drop_percent": cable.selection.voltage_drop_percent,
                               "report": cable.report.to_dict()}
        acceptance = Acceptance.REJECTED if any(f.severity == "error" for f in findings) else Acceptance.REVIEW_REQUIRED
        return EngineResult(self.name, self.version, [], findings, metrics, acceptance,
                            performed_checks=("load schedule", "demand", "cable selection", "voltage drop"),
                            declared_scope="IEC 60364 cable sizing; not a discrimination study")
