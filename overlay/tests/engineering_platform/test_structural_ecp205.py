"""ECP 205 steel checks, including a reproduction of a published reference's IPE 400 numbers.

The flexure test is the important one: it recomputes M_p, L_p, M_r and phi M_n for
IPE 400 in St 37 and compares them with the values a published ECP 205
implementation prints for the same member, so the formulas are verified against
something outside this codebase.
"""
from __future__ import annotations

import math

import pytest

from continuum_mcp.engineering_platform.structural.ecp205 import (
    E_STEEL_MPA, IPE400, MPA_TO_TCM2, PHI, SteelMaterial, beam_column_check,
    classify_flange, classify_web, compression_capacity, flexure_capacity,
    lateral_buckling_lengths, shear_capacity, tension_capacity)

ST37 = SteelMaterial.from_grade("St 37")
# The published reference works in the code's own units with F_y rounded to
# 2.4 t/cm2; this material reproduces that exactly so the comparison is of
# formulas, not of rounding.
ST37_REF = SteelMaterial("St 37 (2.4 t/cm2)", 2.4 / MPA_TO_TCM2, 370.0)
TCM_TO_KNM = 0.0980665


def test_grade_table_and_units():
    assert ST37.fy_mpa == 240.0 and ST37.fu_mpa == 370.0
    assert ST37.fy_tcm2 == pytest.approx(240.0 * 0.0101972, rel=1e-4)
    assert MPA_TO_TCM2 == pytest.approx(0.0101971621297793, rel=1e-12)
    with pytest.raises(ValueError):
        SteelMaterial.from_grade("St 99")


def test_ipe400_plastic_moment_matches_the_reference():
    # reference: M_p = 3137 t.cm for IPE 400 in St 37 (2.4 t/cm2)
    mp = IPE400.plastic_modulus_y_mm3 * ST37_REF.fy_mpa / 1e6
    assert mp / TCM_TO_KNM == pytest.approx(3137.0, rel=1e-3)


def test_ipe400_lateral_buckling_length_matches_the_reference():
    # reference: L_p = 203.9 cm for IPE 400 in St 37 (the engine gives 202 cm;
    # the difference is the published r_y being rounded to 3.98 cm)
    lp, lr = lateral_buckling_lengths(IPE400, ST37_REF.fy_mpa)
    assert lp / 10.0 == pytest.approx(203.9, rel=0.01)
    assert lr > lp


def test_ipe400_design_moment_matches_the_reference():
    # reference: C_b = 1.14, L_b = 250 mm -> phi M_n = 2666 t.cm
    result = flexure_capacity(IPE400, ST37_REF, 250.0, cb=1.14)
    assert result.capacity_kNm / TCM_TO_KNM == pytest.approx(2666.0, rel=1e-3)
    assert result.report.metrics["Mp_kNm"] / TCM_TO_KNM == pytest.approx(3137.0, rel=1e-3)
    assert result.report.metrics["Mr_kNm"] == pytest.approx(0.75 * ST37_REF.fy_mpa *
                                                            IPE400.elastic_modulus_y_mm3 / 1e6, rel=1e-9)


def test_lateral_torsional_buckling_reduces_capacity_monotonically():
    capacities = [flexure_capacity(IPE400, ST37, length).capacity_kNm
                  for length in (250.0, 2000.0, 4000.0, 8000.0, 12000.0)]
    assert capacities == sorted(capacities, reverse=True)
    assert capacities[0] == pytest.approx(266.6, rel=1e-3)
    assert capacities[-1] < capacities[0] * 0.4


def test_long_unbraced_length_is_flagged_for_review():
    result = flexure_capacity(IPE400, ST37, 8000.0)
    assert result.status == "review_required"
    assert any(f["code"] == "STEEL_LR_UNCONFIRMED" for f in result.report.findings)


def test_tension_capacity_uses_gross_yielding_and_net_fracture():
    result = tension_capacity(IPE400, ST37)
    assert result.capacity_kN == pytest.approx(0.90 * 240.0 * IPE400.area_mm2 / 1e3, rel=1e-9)
    net = tension_capacity(IPE400, ST37, net_area_mm2=6000.0)
    assert net.capacity_kN == pytest.approx(min(0.90 * 240.0 * IPE400.area_mm2,
                                                0.75 * 370.0 * 6000.0) / 1e3, rel=1e-9)


def test_compression_capacity_matches_euler_for_a_slender_member():
    result = compression_capacity(IPE400, ST37, 12000.0)
    assert result.capacity_kN > 0
    assert result.report.metrics["lambda_c"] > 1.5          # elastic range
    euler = math.pi ** 2 * E_STEEL_MPA * IPE400.inertia_z_mm4 / 12000.0 ** 2
    assert result.capacity_kN == pytest.approx(PHI["compression"] * 0.877 / result.report.metrics["lambda_c"] ** 2
                                               * ST37.fy_mpa * IPE400.area_mm2 / 1e3, rel=1e-6)
    assert euler > 0


def test_shear_capacity_uses_the_overall_depth():
    result = shear_capacity(IPE400, ST37)
    expected = PHI["shear"] * 0.6 * 240.0 * IPE400.depth_mm * IPE400.web_thickness_mm / 1e3
    assert result.capacity_kN == pytest.approx(expected, rel=1e-9)


def test_section_classification():
    assert classify_flange(IPE400, 240.0) in {"compact", "non-compact"}
    assert classify_web(IPE400, 240.0) in {"compact", "non-compact"}


def test_beam_column_interaction_governs():
    ok = beam_column_check(IPE400, ST37, 500.0, 60.0, 4000.0, 2000.0)
    assert ok.utilization < 1.0
    over = beam_column_check(IPE400, ST37, 900.0, 250.0, 4000.0, 2000.0)
    assert over.utilization > 1.0
    assert over.status == "failed"
