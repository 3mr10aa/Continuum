"""ECP 201 load combinations, wind pressure and seismic base shear."""
from __future__ import annotations

import math

import pytest

from continuum_mcp.engineering_platform.structural.loads import (
    LoadCase, SeismicParameters, WindParameters, base_shear, check_period_limit,
    combine_results, design_spectral_acceleration, ecp201_combinations, envelope,
    fundamental_period, spectral_acceleration, terrain_factor, wind_pressure)


def cases():
    return [LoadCase("D", "dead"), LoadCase("L", "live"), LoadCase("W", "wind"),
            LoadCase("S", "seismic"), LoadCase("T", "temperature"), LoadCase("E", "soil")]


def test_ultimate_combination_set_matches_the_code_templates():
    combos = ecp201_combinations(cases(), limit_state="ultimate")
    ids = {c.id for c in combos}
    # U1..U9 with the sign-variable ones producing two directions
    assert {"U1", "U4", "U7"} <= ids
    assert {"U2+", "U2-", "U3+", "U3-", "U5+", "U5-", "U6+", "U6-", "U8+", "U8-", "U9+", "U9-"} <= ids
    u1 = next(c for c in combos if c.id == "U1")
    assert u1.factors == {"D": 1.4, "L": 1.6}
    u6 = next(c for c in combos if c.id == "U6+")
    assert u6.factors["D"] == pytest.approx(1.12)
    assert u6.factors["L"] == pytest.approx(0.5)     # alpha for the seismic combination
    assert u6.factors["S"] == pytest.approx(1.0)
    u8 = next(c for c in combos if c.id == "U8-")
    assert u8.factors["D"] == pytest.approx(0.9)
    assert u8.factors["W"] == pytest.approx(-1.3)


def test_service_combination_set():
    combos = ecp201_combinations(cases(), limit_state="service")
    s1 = next(c for c in combos if c.id == "S1")
    assert s1.factors == {"D": 1.0, "L": 1.0}
    s3 = next(c for c in combos if c.id == "S3+")
    assert s3.factors["L"] == pytest.approx(0.833 * 0.5, rel=1e-6)
    assert s3.factors["S"] == pytest.approx(0.714)


def test_combinations_only_use_the_load_kinds_present():
    combos = ecp201_combinations([LoadCase("D", "dead"), LoadCase("L", "live")])
    assert {c.id for c in combos} == {"U1", "S1"}
    with pytest.raises(ValueError):
        ecp201_combinations([LoadCase("L", "live")])       # no dead load


def test_combine_and_envelope_identify_the_governing_combination():
    combos = ecp201_combinations([LoadCase("D", "dead"), LoadCase("L", "live")])
    results = {"D": {"M": 100.0, "V": 10.0}, "L": {"M": 60.0, "V": 5.0}}
    combined = combine_results(combos, results)
    assert combined["U1"]["M"] == pytest.approx(1.4 * 100 + 1.6 * 60)
    env = envelope(combined)
    assert env["M"].maximum == pytest.approx(236.0)
    assert env["M"].maximum_combination == "U1"
    assert env["M"].minimum == pytest.approx(160.0)          # service combination D + L
    assert env["M"].minimum_combination == "S1"


def test_combine_rejects_a_missing_case():
    combos = ecp201_combinations([LoadCase("D", "dead"), LoadCase("L", "live")])
    with pytest.raises(KeyError):
        combine_results(combos, {"D": {"M": 1.0}})


def test_wind_pressure_formula():
    params = WindParameters(basic_wind_speed_ms=30.0, terrain_factor=1.2,
                            external_pressure_coefficient=0.8, internal_pressure_coefficient=-0.2)
    pressure = wind_pressure(params)
    assert pressure.basic_pressure_pa == pytest.approx(0.5 * 1.25 * 900.0)
    assert pressure.design_pressure_pa == pytest.approx(pressure.basic_pressure_pa * 1.2)
    assert pressure.external_pressure_pa == pytest.approx(pressure.design_pressure_pa * 0.8)
    assert pressure.net_pressure_pa == pytest.approx(pressure.design_pressure_pa * 1.0)


def test_terrain_factor_table():
    assert terrain_factor(0.0) == 1.0
    assert terrain_factor(7.0) == 1.2
    assert terrain_factor(12.0) == 1.4
    assert terrain_factor(18.0) == 1.6
    assert terrain_factor(30.0) == 1.8
    assert terrain_factor(hill=True) == 1.0
    assert terrain_factor(cliff_mid_height=True) == 1.8


def test_spectrum_shape_and_behaviour_factor():
    params = SeismicParameters(design_ground_acceleration_g=0.15, soil_factor=1.15,
                               behaviour_factor=5.0, tb=0.2, tc=0.6)
    plateau = spectral_acceleration(0.3, params)
    assert plateau == pytest.approx(2.5 * 1.15 * 0.15, rel=1e-9)
    assert spectral_acceleration(0.0, params) == pytest.approx(0.15 * 1.15, rel=1e-9)
    assert design_spectral_acceleration(0.3, params) == pytest.approx(plateau / 5.0, rel=1e-9)
    # beyond Tc the spectrum falls as 1/T
    assert spectral_acceleration(1.2, params) == pytest.approx(plateau * 0.5, rel=1e-9)


def test_fundamental_period_uses_the_code_expression():
    assert fundamental_period(30.0) == pytest.approx(0.075 * 30.0 ** 0.75, rel=1e-12)


def test_base_shear_and_its_distribution():
    params = SeismicParameters(design_ground_acceleration_g=0.15, soil_factor=1.15, behaviour_factor=5.0)
    weights = [1000.0, 900.0, 800.0]
    heights = [4.0, 8.0, 12.0]
    result = base_shear(sum(weights), 12.0, params, storey_weights_kN=weights, storey_heights_m=heights)
    assert result.base_shear_kN == pytest.approx(result.design_acceleration_g * sum(weights), rel=1e-9)
    assert sum(result.storey_forces_kN) == pytest.approx(result.base_shear_kN, rel=1e-9)
    assert result.storey_forces_kN[2] > result.storey_forces_kN[1] > result.storey_forces_kN[0]


def test_period_limit_caps_the_base_shear_period():
    params = SeismicParameters(design_ground_acceleration_g=0.15)
    checked = check_period_limit(3.0, 20.0, params)
    assert checked["capped"] is True
    assert checked["period_used_s"] == pytest.approx(1.2 * fundamental_period(20.0))


def test_seismic_parameters_reject_inconsistent_corner_periods():
    with pytest.raises(ValueError):
        SeismicParameters(design_ground_acceleration_g=0.15, tb=0.8, tc=0.5)
