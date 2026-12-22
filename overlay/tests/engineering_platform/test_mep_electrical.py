"""Electrical: ampacity table, corrections, IEC voltage drop, cable and breaker selection."""
from __future__ import annotations

import math

import pytest

from continuum_mcp.engineering_platform.mep.electrical import (
    AMPACITY_TABLE, Circuit, ambient_factor, cable_ampacity, grouping_factor,
    lighting_demand_factor, panel_schedule, select_cable, short_circuit_current_a,
    thermal_withstand, voltage_drop_volts)


def test_ampacity_table_is_the_iec_method_c_column():
    assert AMPACITY_TABLE[1.5] == 17.5
    assert AMPACITY_TABLE[25.0] == 96.0
    assert AMPACITY_TABLE[240.0] == 403.0
    assert cable_ampacity(25.0) == pytest.approx(96.0, rel=1e-12)


def test_correction_factors_reduce_the_capacity():
    assert ambient_factor(30.0) == pytest.approx(1.00)
    assert ambient_factor(40.0) == pytest.approx(0.87)
    assert ambient_factor(45.0) == pytest.approx(0.79)
    assert grouping_factor(1) == pytest.approx(1.00)
    assert grouping_factor(3) == pytest.approx(0.70)
    assert grouping_factor(6) == pytest.approx(0.57)
    corrected = cable_ampacity(25.0, ambient_c=40.0, circuits=3)
    assert corrected == pytest.approx(96.0 * 0.87 * 0.70, rel=1e-12)


def test_voltage_drop_matches_the_annex_g_hand_calculation():
    # 80 A, 45 m, 25 mm2 copper, three-phase, cos(phi) = 0.8
    u = voltage_drop_volts(80.0, 45.0, 25.0, three_phase=True, cos_phi=0.8)
    expected = 1.0 * (0.0225 * 45.0 / 25.0 * 0.8 + 0.00008 * 45.0 * 0.6) * 80.0
    assert u == pytest.approx(expected, rel=1e-12)
    assert u / 400.0 * 100.0 == pytest.approx(0.69, abs=0.01)
    # a single-phase circuit uses b = 2
    single = voltage_drop_volts(80.0, 45.0, 25.0, three_phase=False, cos_phi=0.8)
    assert single == pytest.approx(2.0 * (0.0225 * 45.0 / 25.0 * 0.8 + 0.00008 * 45.0 * 0.6) * 80.0, rel=1e-12)


def test_cable_selection_picks_the_smallest_size_that_passes_every_check():
    result = select_cable(80.0, 45.0, three_phase=True, voltage_v=400.0, max_voltage_drop_percent=5.0)
    assert result.selection.size_mm2 == 25.0
    assert result.selection.ampacity_a >= 80.0
    assert result.selection.voltage_drop_percent <= 5.0
    assert result.selection.breaker_a == 80.0
    assert result.status == "checks_passed"
    # the next smaller size must fail on ampacity
    assert cable_ampacity(16.0) < 80.0


def test_voltage_drop_can_govern_the_size():
    short = select_cable(60.0, 10.0, three_phase=True, voltage_v=400.0, max_voltage_drop_percent=1.0)
    long = select_cable(60.0, 150.0, three_phase=True, voltage_v=400.0, max_voltage_drop_percent=1.0)
    assert long.selection.size_mm2 > short.selection.size_mm2


def test_cable_selection_reports_failure_when_nothing_fits():
    result = select_cable(600.0, 400.0, three_phase=True, voltage_v=400.0, max_voltage_drop_percent=1.0)
    assert result.status == "failed"
    assert any(f["code"] == "NO_CABLE_SIZE" for f in result.report.findings)


def test_breaker_coordination_rule_is_checked():
    result = select_cable(55.0, 20.0, three_phase=True, voltage_v=400.0)
    assert result.selection.breaker_a >= 55.0
    assert result.selection.breaker_a <= result.selection.ampacity_a


def test_panel_schedule_totals_and_phase_balance():
    circuits = [
        Circuit("L1", "lighting ground", 3000.0),
        Circuit("L2", "lighting first", 2000.0),
        Circuit("P1", "sockets", 5000.0, power_factor=0.9),
        Circuit("M1", "pump", 7500.0, phase="3", power_factor=0.85),
    ]
    panel = panel_schedule(circuits)
    assert panel.total_connected_va == pytest.approx(17500.0)
    assert panel.total_demand_va <= panel.total_connected_va
    expected_motor = 7500.0 / (math.sqrt(3.0) * 400.0 * 0.85)
    assert panel.current_a["M1"] == pytest.approx(expected_motor, rel=1e-12)
    assert panel.current_a["P1"] == pytest.approx(5000.0 / (230.0 * 0.9), rel=1e-12)
    assert sum(panel.phase_balance_a.values()) > 0
    assert panel.status in {"checks_passed", "review_required"}


def test_lighting_demand_factor_follows_the_nec_table():
    assert lighting_demand_factor(2000.0) == pytest.approx(1.0)
    assert lighting_demand_factor(3000.0) == pytest.approx(1.0)
    # 3 kVA at 100 % plus 35 % of the rest
    assert lighting_demand_factor(13000.0) * 13000.0 == pytest.approx(3000.0 + 0.35 * 10000.0, rel=1e-12)
    assert lighting_demand_factor(200000.0) * 200000.0 == pytest.approx(
        3000.0 + 0.35 * 117000.0 + 0.25 * 80000.0, rel=1e-12)


def test_short_circuit_current_from_the_transformer_impedance():
    # 1000 kVA, uk 6 %, 400 V -> 24.06 kA
    assert short_circuit_current_a(1000.0, 6.0, 400.0) == pytest.approx(24056.0, rel=1e-3)


def test_thermal_withstand_check():
    ok = thermal_withstand(95.0, 20000.0, 0.1)
    assert ok.status == "checks_passed"
    fail = thermal_withstand(16.0, 20000.0, 0.1)
    assert fail.status == "failed"
    assert any(f["code"] == "THERMAL_WITHSTAND" for f in fail.report.findings)
