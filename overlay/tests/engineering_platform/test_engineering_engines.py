"""Integration: the new engines behind the platform's Engine protocol and registry."""
from __future__ import annotations

import pytest

from continuum_mcp.engineering_platform.core.contracts import (
    Acceptance, Discipline, EngineContext, UnitContext)
from continuum_mcp.engineering_platform.core.registry import EngineRegistry
from continuum_mcp.engineering_platform.mep.engine import ElectricalEngine, FireEngine, HvacEngine
from continuum_mcp.engineering_platform.structural.engine import (
    ConcreteDesignEngine, FrameAnalysisEngine, SteelDesignEngine)


def context(options, units="mm"):
    return EngineContext(project_id="test-project", units=UnitContext.declared(units), options=options)


def frame_spec():
    return {
        "type": "2d",
        "model": {
            "nodes": [{"id": "1", "x": 0, "y": 0}, {"id": "2", "x": 6000, "y": 0}],
            "members": [{"id": "b", "start": "1", "end": "2", "E": 210000, "A": 5000, "I": 2.0e8}],
            "supports": [{"node": "1", "ux": True, "uy": True}, {"node": "2", "ux": True, "uy": True}],
        },
        "cases": {"D": [{"kind": "uniform", "member": "b", "wy_start": -15.0}],
                  "L": [{"kind": "uniform", "member": "b", "wy_start": -10.0}]},
        "case_kinds": {"D": "dead", "L": "live"},
        "limit_state": "ultimate",
    }


def test_frame_engine_runs_combinations_and_reports_the_envelope():
    engine = FrameAnalysisEngine()
    result = engine.run((), context({"frame": frame_spec()}))
    assert result.metrics["analysis_performed"] is True
    assert "U1" in result.metrics["combinations"]
    assert result.metrics["combinations"]["U1"] == {"D": 1.4, "L": 1.6}
    envelope = result.metrics["envelope"]
    # vertical reaction under 1.4D + 1.6L on a 6 m simply supported span
    total_w = 1.4 * 15.0 + 1.6 * 10.0
    key = "R[1][1]"
    assert key in envelope
    assert envelope[key]["max"] == pytest.approx(total_w * 6000.0 / 2.0, rel=1e-6)
    assert envelope[key]["max_combination"] == "U1"
    assert result.acceptance is Acceptance.REVIEW_REQUIRED
    assert result.findings == []


def test_frame_engine_without_a_model_reports_the_gap():
    result = FrameAnalysisEngine().run((), context({}))
    assert result.acceptance is Acceptance.REVIEW_REQUIRED
    assert any(f.code == "FRAME_SPEC_MISSING" for f in result.findings)


def test_concrete_engine_designs_a_beam_a_shear_check_and_a_column():
    options = {"concrete": {"items": [
        {"id": "B1", "kind": "beam", "b_mm": 250, "h_mm": 600, "cover_mm": 25, "mu_kNm": 150},
        {"id": "B1-shear", "kind": "shear", "b_mm": 250, "d_mm": 559, "vu_kN": 120},
        {"id": "C1", "kind": "column", "b_mm": 400, "h_mm": 400, "cover_mm": 30,
         "bars": [[20.0, 8]], "pu_kN": 900, "mx_kNm": 60},
    ]}}
    result = ConcreteDesignEngine().run((), context(options))
    assert result.metrics["design_performed"] is True
    assert result.metrics["B1"]["As_provided_mm2"] > 0
    assert result.metrics["C1"]["utilization"] < 1.0
    assert result.acceptance is Acceptance.REVIEW_REQUIRED
    assert set(result.metrics["reports"]) == {"B1", "B1-shear", "C1"}


def test_steel_engine_checks_a_beam():
    options = {"steel": {"items": [{
        "id": "B1", "kind": "flexure", "grade": "St 37", "name": "IPE 400",
        "depth_mm": 400, "flange_width_mm": 180, "flange_thickness_mm": 13.5, "web_thickness_mm": 8.6,
        "area_mm2": 8450, "inertia_y_mm4": 23130e4, "inertia_z_mm4": 1318e4,
        "torsion_constant_mm4": 51.1e4, "elastic_modulus_y_mm3": 1156e3,
        "plastic_modulus_y_mm3": 1307e3, "unbraced_length_mm": 2000, "cb": 1.0}]}}
    result = SteelDesignEngine().run((), context(options))
    assert result.metrics["B1"]["capacity_kNm"] == pytest.approx(266.6, rel=1e-2)
    assert result.acceptance is Acceptance.REVIEW_REQUIRED


def test_hvac_engine_runs_the_load_and_the_ducts():
    options = {"hvac": {
        "indoor": {"dry_bulb_c": 24, "relative_humidity": 0.5},
        "conduction": [{"id": "wall", "area_m2": 40, "u_value_w_m2k": 0.5, "delta_t_k": 14}],
        "people": [{"count": 10, "sensible_w_each": 75, "latent_w_each": 55}],
        "lighting": [{"id": "lights", "power_w": 1200}],
        "supply_delta_t_k": 9.0,
        "ducts": [{"id": "main", "flow_lps": 800, "length_m": 12, "fitting_k": 1.5}],
    }}
    result = HvacEngine().run((), context(options))
    assert result.metrics["cooling_load"]["total_w"] > 0
    assert result.metrics["ducts"]["total_pressure_pa"] > 0
    assert result.acceptance is Acceptance.REVIEW_REQUIRED


def test_fire_engine_runs_layout_and_hydraulics():
    heads = [{"id": f"h{i}", "node": f"n{i}", "k_factor_lpm_bar": 80, "coverage_m2": 12.1} for i in range(12)]
    pipes = [{"id": "main", "upstream": "source", "downstream": "j0", "length_m": 20, "diameter_mm": 100}]
    previous = "j0"
    for index in range(12):
        pipes.append({"id": f"p{index}", "upstream": previous, "downstream": f"n{index}",
                      "length_m": 3.0, "diameter_mm": 50})
        previous = f"n{index}"
    options = {"fire": {"hazard": "ordinary_1", "room": {"length_m": 30, "width_m": 12},
                        "heads": heads, "pipes": pipes, "source_node": "source"}}
    result = FireEngine().run((), context(options))
    assert result.metrics["layout"]["count"] > 0
    assert result.metrics["hydraulics"]["supply_flow_lpm"] > 0
    assert result.acceptance in {Acceptance.REVIEW_REQUIRED, Acceptance.REJECTED}


def test_electrical_engine_runs_the_panel_and_the_feed():
    options = {"electrical": {
        "panel": "main",
        "circuits": [{"id": "L1", "description": "lighting", "connected_va": 4000},
                     {"id": "M1", "description": "pump", "connected_va": 7500, "phase": "3", "power_factor": 0.85}],
        "feed": {"current_a": 80, "length_m": 45, "three_phase": True, "voltage_v": 400},
    }}
    result = ElectricalEngine().run((), context(options))
    assert result.metrics["panel"]["total_connected_va"] == pytest.approx(11500.0)
    assert result.metrics["feed"]["size_mm2"] == 25.0
    assert result.acceptance is Acceptance.REVIEW_REQUIRED


def test_all_six_engines_register_without_a_name_clash():
    registry = EngineRegistry()
    for engine in (FrameAnalysisEngine(), ConcreteDesignEngine(), SteelDesignEngine(),
                   HvacEngine(), FireEngine(), ElectricalEngine()):
        registry.register(engine)
    assert registry.names() == ("mep.electrical", "mep.fire", "mep.hvac",
                                "structural.concrete_ecp203", "structural.frame_analysis",
                                "structural.steel_ecp205")
    assert Discipline.STRUCTURE in FrameAnalysisEngine.disciplines
    assert Discipline.FIRE in FireEngine.disciplines
