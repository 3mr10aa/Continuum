"""ECP 203 concrete design: hand-checked values, code limits, and report integrity."""
from __future__ import annotations

import math

import pytest

from continuum_mcp.engineering_platform.structural.ecp203 import (
    ColumnSection, Concrete, Reinforcement, bar_area, design_column,
    design_rectangular_beam, design_shear, development_length, interaction_diagram,
    q_umax, select_bars, support_bearing_check, xi_max)
from continuum_mcp.engineering_platform.structural.references import reference

C30 = Concrete(30.0)
S400 = Reinforcement(400.0)


def test_material_design_strengths():
    assert C30.fcd == pytest.approx(0.67 * 30.0 / 1.5, rel=1e-12)
    assert S400.fyd == pytest.approx(400.0 / 1.15, rel=1e-12)
    assert C30.e_modulus == pytest.approx(4400.0 * math.sqrt(30.0), rel=1e-12)


def test_flexure_matches_the_hand_calculation():
    b, mu = 250.0, 150.0
    result = design_rectangular_beam(b, 600.0, 25.0, mu, C30, S400, bar_dia_mm=16.0)
    d_eff = result.d_mm
    assert d_eff == pytest.approx(600 - 25 - 8 - 8)
    k = 0.67 * 30.0 / 1.5
    a = d_eff - math.sqrt(d_eff ** 2 - 2 * mu * 1e6 / (k * b))
    assert result.as_required_mm2 == pytest.approx(k * b * a / (400.0 / 1.15), rel=1e-9)
    assert result.as_design_mm2 == pytest.approx(result.as_required_mm2, rel=1e-9)
    assert result.mu_capacity_kNm >= mu
    assert result.status == "checks_passed"


def test_flexure_minimum_steel_governs_for_a_small_moment():
    result = design_rectangular_beam(250.0, 600.0, 25.0, 10.0, C30, S400)
    rho_min = max(0.225 * math.sqrt(30.0) / 400.0, 1.1 / 400.0)
    assert result.as_design_mm2 == pytest.approx(rho_min * 250.0 * result.d_mm, rel=1e-6)
    assert result.as_required_mm2 < result.as_design_mm2


def test_flexure_doubly_reinforced_when_the_moment_exceeds_the_singly_limit():
    result = design_rectangular_beam(250.0, 600.0, 25.0, 300.0, C30, S400)
    assert result.doubly_reinforced is True
    assert result.as_compression_mm2 > 0
    assert result.mu_capacity_kNm >= 300.0
    assert any(f["code"] == "FLEXURE_DOUBLY_REINFORCED" for f in result.report.findings)


def test_flexure_reports_an_impossible_section_instead_of_a_number():
    # a very shallow section under a large moment must fail the As,max check
    result = design_rectangular_beam(200.0, 300.0, 25.0, 300.0, C30, S400)
    codes = {f["code"] for f in result.report.findings}
    assert result.status in {"failed", "review_required"}
    assert codes & {"FLEXURE_AS_MAX_EXCEEDED", "FLEXURE_BAR_SPACING", "FLEXURE_CAPACITY_SHORT"}


def test_xi_max_and_bar_selection():
    xi = xi_max(S400)
    assert 0.0 < xi < 1.0
    assert xi == pytest.approx((2 / 3) / (1 + 400.0 / (1.15 * 200000.0 * 0.003)), rel=1e-12)
    arrangement = select_bars(1000.0)
    assert arrangement.area_mm2 >= 1000.0
    assert arrangement.count >= 2


def test_shear_stress_and_stirrup_design():
    result = design_shear(250.0, 500.0, 120.0, C30, S400)
    assert result.q_u_mpa == pytest.approx(120e3 / (250.0 * 500.0), rel=1e-12)
    assert result.q_umax_mpa == pytest.approx(q_umax(30.0))
    assert result.q_cu_cracked_mpa == pytest.approx(0.12 * math.sqrt(30.0 / 1.5), rel=1e-12)
    assert result.q_su_mpa == pytest.approx(result.q_u_mpa - result.q_cu_cracked_mpa, rel=1e-12)
    assert result.spacing_mm <= min(200.0, 500.0)
    assert result.vu_capacity_kN >= 120.0
    assert result.status == "checks_passed"


def test_shear_section_limit_is_enforced():
    result = design_shear(250.0, 500.0, 500.0, C30, S400)
    assert result.status == "failed"
    assert any(f["code"] == "SHEAR_SECTION_TOO_SMALL" for f in result.report.findings)


def test_shear_minimum_stirrups_below_the_uncracked_strength():
    result = design_shear(250.0, 500.0, 40.0, C30, S400)
    assert result.ast_s_required == pytest.approx(max(0.4 / 400.0, 0.0010) * 250.0, rel=1e-9)
    assert any(f["code"] == "SHEAR_MIN_STIRRUPS" for f in result.report.findings)


def test_shear_2007_edition_uses_its_own_concrete_strength():
    result = design_shear(250.0, 500.0, 120.0, C30, S400, edition="2007")
    assert result.q_cu_uncracked_mpa == pytest.approx(0.24 * math.sqrt(30.0 / 1.5), rel=1e-12)
    assert result.q_su_mpa == pytest.approx(result.q_u_mpa - 0.5 * result.q_cu_uncracked_mpa, rel=1e-12)


def test_column_axial_capacity_matches_the_code_equation():
    section = ColumnSection(300.0, 300.0, 25.0, ((16.0, 8),), 8.0)
    result = design_column(section, C30, S400, pu_kN=600.0)
    ac, asc = 300.0 * 300.0, 8 * bar_area(16.0)
    expected = (0.35 * 30.0 * (ac - asc) + 0.67 * 400.0 * asc) / 1e3
    assert result.axial_capacity_kN == pytest.approx(expected, rel=1e-9)
    assert result.status == "checks_passed"


def test_interaction_diagram_starts_at_the_axial_capacity_and_falls_with_moment():
    section = ColumnSection(300.0, 300.0, 25.0, ((16.0, 8),), 8.0)
    diagram = interaction_diagram(section, C30, S400, points=40)
    assert diagram[0][0] == pytest.approx(design_column(section, C30, S400, 100.0).axial_capacity_kN * 1e3, rel=1e-9)
    # the moment capacity peaks at a moderate axial load and vanishes at pure compression
    moments = [m for _, m in diagram]
    assert max(moments) > 0
    assert moments[-1] == pytest.approx(0.0, abs=1e-6)


def test_column_capacity_decreases_as_the_moment_grows():
    section = ColumnSection(400.0, 400.0, 30.0, ((20.0, 8),), 8.0)
    low = design_column(section, C30, S400, 800.0, 40.0, 0.0)
    high = design_column(section, C30, S400, 800.0, 140.0, 0.0)
    assert high.biaxial_capacity_kN < low.biaxial_capacity_kN
    assert high.utilization > low.utilization


def test_column_reinforcement_limits_are_checked():
    light = ColumnSection(400.0, 400.0, 30.0, ((12.0, 4),), 8.0)
    result = design_column(light, C30, S400, 200.0)
    assert any(f["code"] == "COLUMN_RHO_MIN" for f in result.report.findings)


def test_column_rejects_a_section_below_the_minimum_dimension():
    with pytest.raises(ValueError):
        design_column(ColumnSection(150.0, 300.0, 25.0, ((16.0, 4),), 8.0), C30, S400, 100.0)


def test_biaxial_check_uses_both_axes():
    section = ColumnSection(400.0, 600.0, 30.0, ((20.0, 10),), 8.0)
    uniaxial = design_column(section, C30, S400, 900.0, 80.0, 0.0)
    biaxial = design_column(section, C30, S400, 900.0, 80.0, 60.0)
    assert biaxial.biaxial_capacity_kN < uniaxial.biaxial_capacity_kN


def test_anchorage_length_follows_bond_equilibrium():
    result = development_length(16.0, C30, S400)
    f_b = 0.6 * math.sqrt(30.0 / 1.5)
    assert result.bond_stress_mpa == pytest.approx(f_b, rel=1e-12)
    assert result.development_length_mm == pytest.approx((400.0 / 1.15) * 16.0 / (4 * f_b), rel=1e-9)


def test_anchorage_flags_a_short_available_length():
    result = development_length(20.0, C30, S400, available_length_mm=200.0)
    assert result.status == "failed"
    assert any(f["code"] == "ANCHORAGE_SHORT" for f in result.report.findings)


def test_bearing_check():
    result = support_bearing_check(200.0, 250.0, 150.0, C30)
    assert result.bearing_stress_mpa == pytest.approx(200e3 / (250.0 * 150.0), rel=1e-12)
    assert result.status == "checks_passed"


def test_every_report_step_carries_a_resolvable_reference():
    result = design_rectangular_beam(250.0, 600.0, 25.0, 150.0, C30, S400)
    for step in result.report.steps:
        if step.reference:
            reference(step.reference)          # raises if the clause id is unknown
    text = result.report.to_text()
    assert "ECP 203-2020" in text
    assert "status:" in text
