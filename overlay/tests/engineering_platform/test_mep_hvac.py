"""HVAC: psychrometrics against ASHRAE values, cooling load by hand, duct friction by hand."""
from __future__ import annotations

import math

import pytest

from continuum_mcp.engineering_platform.mep.hvac import (
    AirflowGain, ConductionGain, DuctSection, PeopleGain, PowerGain, SolarGain, balance_paths,
    cooling_load, duct_velocity, equivalent_diameter_m, friction_factor, friction_pa_per_m,
    rectangular_from_diameter, size_duct_system, size_round_duct)
from continuum_mcp.engineering_platform.mep.psychrometrics import (
    AirState, airflow_for_sensible_load_lps, coil_load, enthalpy, humidity_ratio,
    latent_heat_w, saturation_pressure_pa, sensible_heat_w, wet_bulb)


def test_saturation_pressure_matches_the_ashrae_table():
    # ASHRAE Fundamentals Table 3 (water): 0 C 0.6112 kPa, 20 C 2.339 kPa, 30 C 4.246 kPa
    assert saturation_pressure_pa(0.0) == pytest.approx(611.2, abs=0.2)
    assert saturation_pressure_pa(20.0) == pytest.approx(2339.0, rel=2e-4)
    assert saturation_pressure_pa(30.0) == pytest.approx(4246.0, rel=2e-4)
    assert saturation_pressure_pa(40.0) == pytest.approx(7381.0, rel=1e-3)


def test_humidity_ratio_and_enthalpy():
    w = humidity_ratio(24.0, 0.5)
    assert w == pytest.approx(0.00930, abs=1e-4)
    assert enthalpy(24.0, w) == pytest.approx(1.006 * 24.0 + w * (2501.0 + 1.86 * 24.0), rel=1e-9)
    assert enthalpy(24.0, w) == pytest.approx(47.8, abs=0.2)


def test_wet_bulb_and_dew_point():
    # standard chart values for 24 C / 50 % RH: wb ~17.0 C, dp ~12.9 C
    w = humidity_ratio(24.0, 0.5)
    assert wet_bulb(24.0, w) == pytest.approx(17.0, abs=0.2)
    state = AirState.from_rh(24.0, 0.5)
    assert state.dew_point_c == pytest.approx(12.9, abs=0.2)
    assert state.relative_humidity == pytest.approx(0.5, rel=1e-6)
    assert state.density == pytest.approx(1.18, abs=0.02)


def test_sensible_and_latent_relations():
    assert sensible_heat_w(500.0, 8.0) == pytest.approx(1.23 * 500.0 * 8.0, rel=1e-12)
    assert latent_heat_w(500.0, 0.004) == pytest.approx(3010.0 * 500.0 * 0.004, rel=1e-12)
    assert airflow_for_sensible_load_lps(4920.0, 8.0) == pytest.approx(500.0, rel=1e-12)


def test_coil_load_and_shr():
    entering = AirState.from_rh(30.0, 0.55)
    leaving = AirState.from_rh(14.0, 0.9)
    result = coil_load(1000.0, entering, leaving)
    assert result["sensible_w"] == pytest.approx(1.23 * 1000.0 * 16.0, rel=1e-9)
    assert result["latent_w"] > 0
    assert result["total_w"] == pytest.approx(result["sensible_w"] + result["latent_w"], rel=1e-12)
    # the enthalpy route must agree with the sensible + latent sum to within 1 %
    assert result["enthalpy_total_w"] == pytest.approx(result["total_w"], rel=0.01)
    assert 0.0 < result["shr"] < 1.0


def test_cooling_load_assembles_every_component_by_hand():
    indoor = AirState.from_rh(24.0, 0.5)
    outdoor = AirState.from_rh(38.0, 0.35)
    load = cooling_load(
        indoor,
        conduction=[ConductionGain("wall", 40.0, 0.5, 14.0)],
        solar=[SolarGain("glass", 6.0, 0.35, 500.0, 0.8)],
        people=[PeopleGain(10, 75.0, 55.0)],
        lighting=[PowerGain("lights", 1200.0, 1.0)],
        equipment=[PowerGain("it", 800.0, 1.0)],
        outdoor_air=[AirflowGain("infiltration", 120.0, outdoor, indoor)],
        supply_delta_t_k=9.0)
    expected_sensible = (40.0 * 0.5 * 14.0 + 6.0 * 0.35 * 500.0 * 0.8 + 10 * 75.0 + 1200.0 + 800.0 +
                         1.23 * 120.0 * 14.0)
    expected_latent = 10 * 55.0 + 3010.0 * 120.0 * (outdoor.humidity_ratio - indoor.humidity_ratio)
    assert load.sensible_w == pytest.approx(expected_sensible, rel=1e-9)
    assert load.latent_w == pytest.approx(expected_latent, rel=1e-9)
    assert load.total_w == pytest.approx(expected_sensible + expected_latent, rel=1e-9)
    assert load.shr == pytest.approx(expected_sensible / (expected_sensible + expected_latent), rel=1e-12)
    assert load.supply_airflow_lps == pytest.approx(expected_sensible / (1.23 * 9.0), rel=1e-9)
    assert "conduction_wall" in {s.id for s in load.report.steps}


def test_cooling_load_rejects_an_empty_space():
    with pytest.raises(ValueError):
        cooling_load(AirState.from_rh(24.0, 0.5))


def test_colebrook_friction_factor_is_consistent():
    f = friction_factor(168700.0, 1.8e-4)
    lhs = 1.0 / math.sqrt(f)
    rhs = -2.0 * math.log10(1.8e-4 / 3.7 + 2.51 / (168700.0 * math.sqrt(f)))
    assert lhs == pytest.approx(rhs, rel=1e-6)
    assert friction_factor(1000.0, 0.0) == pytest.approx(0.064, rel=1e-6)   # laminar 64/Re


def test_duct_friction_matches_the_hand_calculation():
    # 1 m3/s in a 500 mm duct: V = 5.093 m/s, Re = 1.687e5, f = 0.01738 -> 0.540 Pa/m
    assert duct_velocity(1.0, 0.5) == pytest.approx(5.0930, rel=1e-4)
    assert friction_pa_per_m(1.0, 0.5) == pytest.approx(0.540, rel=2e-2)


def test_equivalent_diameter_of_a_rectangular_duct():
    d = equivalent_diameter_m(0.6, 0.4)
    assert d == pytest.approx(1.30 * (0.24) ** 0.625 / (1.0) ** 0.25, rel=1e-9)
    assert d == pytest.approx(0.533, abs=1e-3)
    a, b = rectangular_from_diameter(0.5, aspect_ratio=2.0)
    assert a / b == pytest.approx(2.0, rel=1e-6)
    assert equivalent_diameter_m(a, b) == pytest.approx(0.5, rel=1e-4)


def test_round_sizing_respects_velocity_and_friction_limits():
    selection = size_round_duct(1.0, max_velocity_ms=6.0, max_pa_per_m=1.0)
    assert selection.velocity_ms <= 6.0
    assert selection.friction_pa_per_m <= 1.0
    assert selection.diameter_mm in (400.0, 450.0, 500.0, 560.0)
    with pytest.raises(ValueError):
        size_round_duct(50.0, max_velocity_ms=1.0, max_pa_per_m=0.01)


def test_duct_system_total_pressure_and_fan_power():
    sections = [DuctSection("main", 1000.0, 12.0, 1.5), DuctSection("branch", 400.0, 8.0, 2.0)]
    result = size_duct_system(sections, fan_efficiency=0.65)
    assert result.total_pressure_pa == pytest.approx(sum(row["subtotal_pa"] for row in result.sections), rel=1e-12)
    assert result.total_pressure_pa > 0
    expected_power = result.total_pressure_pa * 1.4 / 0.65 / 1000.0
    assert result.fan_power_kw == pytest.approx(expected_power, rel=1e-9)


def test_balancing_reports_the_damper_pressure_each_path_needs():
    paths = {
        "short": [DuctSection("s1", 300.0, 5.0, 1.0)],
        "long": [DuctSection("l1", 300.0, 25.0, 1.0)],
    }
    result = balance_paths(paths)
    assert result.path_pressures_pa["long"] > result.path_pressures_pa["short"]
    assert result.damper_pa["long"] == pytest.approx(0.0, abs=1e-9)
    assert result.damper_pa["short"] == pytest.approx(
        result.path_pressures_pa["long"] - result.path_pressures_pa["short"], rel=1e-9)
