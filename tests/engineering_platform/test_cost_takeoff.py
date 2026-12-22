"""Quantity take-off: exact numbers, written formulas and honest findings."""
from __future__ import annotations

import math

import pytest

from continuum_mcp.engineering_platform.core.bim_domain import BIMElement, BIMRelationship
from continuum_mcp.engineering_platform.cost import (
    TAKEOFF_RULES, ExcavationZone, GeometryMeasures, RebarScheduleEntry, TakeoffOptions, build_model_view,
    rebar_unit_weight_kg_per_m, run_takeoff)


def _totals(takeoff):
    return {key: bucket["quantity"] for key, bucket in takeoff.item_totals.items()}


def test_concrete_volumes_are_exact(demo_model, demo_takeoff_options, demo_excavation, demo_rebar_schedule):
    takeoff = run_takeoff(build_model_view(demo_model), excavation_zones=demo_excavation,
                          rebar_schedules=demo_rebar_schedule, options=demo_takeoff_options)
    totals = _totals(takeoff)
    assert totals["CONC|slab|C30"] == pytest.approx(4.8)          # 24 m2 x 0.2 m
    assert totals["CONC|beam|C30"] == pytest.approx(1.08)         # 6 x 0.3 x 0.6
    assert totals["CONC|column|C30"] == pytest.approx(0.48)       # 0.4 x 0.4 x 3
    assert totals["CONC|footing|C30"] == pytest.approx(2.0)       # 2 x 2 x 0.5
    assert totals["CONC|wall|C30"] == pytest.approx(2.58)         # (5x3 - 2.1) x 0.2
    assert takeoff.findings == ()


def test_formwork_areas_are_exact(demo_model, demo_takeoff_options, demo_excavation, demo_rebar_schedule):
    takeoff = run_takeoff(build_model_view(demo_model), excavation_zones=demo_excavation,
                          rebar_schedules=demo_rebar_schedule, options=demo_takeoff_options)
    totals = _totals(takeoff)
    assert totals["FORM|slab"] == pytest.approx(24.0)
    assert totals["FORM|beam"] == pytest.approx(6 * 0.3 + 2 * 6 * (0.6 - 0.12))
    assert totals["FORM|column"] == pytest.approx(2 * (0.4 + 0.4) * 3)
    assert totals["FORM|footing"] == pytest.approx(2 * (2 + 2) * 0.5)
    assert totals["FORM|wall"] == pytest.approx(2 * 12.9)


def test_masonry_insulation_and_openings(demo_model, demo_takeoff_options, demo_excavation, demo_rebar_schedule):
    takeoff = run_takeoff(build_model_view(demo_model), excavation_zones=demo_excavation,
                          rebar_schedules=demo_rebar_schedule, options=demo_takeoff_options)
    totals = _totals(takeoff)
    assert totals["MASONRY|200mm blockwork|200"] == pytest.approx(12.0)   # 4 x 3, no openings
    assert totals["INSUL|XPS insulation|50"] == pytest.approx(24.0)        # roof plan area
    assert totals["OPEN|door|Door"] == pytest.approx(1.0)


def test_rebar_weights_follow_the_written_formula(demo_model, demo_takeoff_options, demo_excavation,
                                                  demo_rebar_schedule):
    takeoff = run_takeoff(build_model_view(demo_model), excavation_zones=demo_excavation,
                          rebar_schedules=demo_rebar_schedule, options=demo_takeoff_options)
    totals = _totals(takeoff)
    expected_d16 = 6 * 5.6 * rebar_unit_weight_kg_per_m(16)
    expected_d12 = 20 * 6.0 * rebar_unit_weight_kg_per_m(12)
    assert totals["REBAR|D16|B420D"] == pytest.approx(expected_d16, rel=1e-9)
    assert totals["REBAR|D12|B420D"] == pytest.approx(expected_d12, rel=1e-9)
    # Theoretical unit weights: 1.578 kg/m for 16 mm, 0.888 kg/m for 12 mm.
    assert rebar_unit_weight_kg_per_m(16) == pytest.approx(1.5783, abs=1e-4)
    assert rebar_unit_weight_kg_per_m(12) == pytest.approx(0.8878, abs=1e-4)


def test_excavation_backfill_and_disposal(demo_model, demo_takeoff_options, demo_excavation, demo_rebar_schedule):
    takeoff = run_takeoff(build_model_view(demo_model), excavation_zones=demo_excavation,
                          rebar_schedules=demo_rebar_schedule, options=demo_takeoff_options)
    totals = _totals(takeoff)
    # Ab = 2.6^2 = 6.76, At = 3.8^2 = 14.44, sqrt(Ab*At) = 9.88
    expected_excavation = 1.2 / 3 * (6.76 + 14.44 + 9.88)
    assert totals["EXCAV|sandy"] == pytest.approx(expected_excavation)
    assert totals["BACKFILL|granular"] == pytest.approx(expected_excavation - 2.0 - 0.676)
    assert totals["DISPOSAL|surplus"] == pytest.approx(expected_excavation - totals["BACKFILL|granular"])


def test_every_quantity_carries_a_formula_and_evidence(demo_model, demo_takeoff_options, demo_excavation,
                                                       demo_rebar_schedule):
    takeoff = run_takeoff(build_model_view(demo_model), excavation_zones=demo_excavation,
                          rebar_schedules=demo_rebar_schedule, options=demo_takeoff_options)
    for quantity in takeoff.quantities:
        assert "=" in quantity.formula, quantity
        assert quantity.rule_id in {rule.id for rule in TAKEOFF_RULES}
        assert quantity.unit in {"m3", "m2", "m", "kg", "nr"}
        assert quantity.value > 0
        assert len(quantity.derivation_digest) == 64
        if quantity.category != "earthworks":
            assert quantity.evidence, quantity


def test_rule_book_documents_unit_and_method_for_every_category():
    categories = {rule.category for rule in TAKEOFF_RULES}
    assert {"concrete", "formwork", "reinforcement", "masonry", "insulation", "earthworks", "openings"} <= categories
    for rule in TAKEOFF_RULES:
        assert rule.unit in {"m3", "m2", "m", "kg", "nr"}
        assert len(rule.method_en) > 20 and len(rule.method_ar) > 10


def test_unknown_opening_area_blocks_the_wall_instead_of_overstating_it(demo_model):
    model = demo_model
    model.add_element(BIMElement("OPEN-2", "T-OPEN", "Window without dimensions", "L1", {}, source_refs=("model-export-001",)))
    model.add_relationship(BIMRelationship("WALL-2", "hosts", "OPEN-2"))
    takeoff = run_takeoff(build_model_view(model))
    codes = {finding.code for finding in takeoff.findings}
    assert "OPENING_AREA_UNKNOWN" in codes
    assert "MASONRY|200mm blockwork|200" not in takeoff.item_totals


def test_concrete_without_grade_is_reported_not_guessed(demo_model):
    model = demo_model
    model.material_assignments = [a for a in model.material_assignments if a.element_id != "COL-1"]
    takeoff = run_takeoff(build_model_view(model))
    assert any(f.code == "CONCRETE_GRADE_MISSING" and f.element_id == "COL-1" for f in takeoff.findings)
    assert "CONC|column|C30" not in takeoff.item_totals


def test_rebar_out_of_range_diameter_is_rejected(demo_model):
    model = demo_model
    from continuum_mcp.engineering_platform.core.foundation import QuantityValue
    element = model.elements["RB-1"]
    props = {k: dict(v) for k, v in element.property_sets.items()}
    props["Pset_ReinforcingBar"]["NominalDiameter"] = QuantityValue(200, "mm", model.unit_registry)
    from dataclasses import replace
    model.elements["RB-1"] = replace(element, property_sets=props)
    takeoff = run_takeoff(build_model_view(model))
    assert any(f.code == "REBAR_DIAMETER_OUT_OF_RANGE" for f in takeoff.findings)


def test_geometry_volume_overrides_property_dimensions(demo_model):
    measures = {"SLAB-1": GeometryMeasures(volume_m3=5.5, computed_by="unit-test BREP")}
    takeoff = run_takeoff(build_model_view(demo_model, geometry_measures=measures))
    slab = [q for q in takeoff.quantities if q.element_id == "SLAB-1" and q.category == "concrete"]
    assert len(slab) == 1
    assert slab[0].value == pytest.approx(5.5)
    assert "BREP" in slab[0].formula


def test_unclassified_element_is_reported(demo_model):
    from continuum_mcp.engineering_platform.core.bim_domain import ElementTypeDefinition
    model = demo_model
    model.add_type(ElementTypeDefinition("T-DIST", "Cable tray", "IfcCableTray", "electrical"))
    model.add_element(BIMElement("X-1", "T-DIST", "Cable tray", "L1", {}, source_refs=("model-export-001",)))
    takeoff = run_takeoff(build_model_view(model))
    assert any(f.code == "ELEMENT_UNCLASSIFIED" and f.element_id == "X-1" for f in takeoff.findings)
    assert takeoff.coverage["elements_unclassified"] == ["X-1"]


def test_backfill_is_not_stated_when_concrete_volume_is_unknown(demo_model):
    zones = (ExcavationZone("PIT-9", 2, 2, 1.0, concrete_element_ids=("MISSING-ELEMENT",), source_ref="s"),)
    takeoff = run_takeoff(build_model_view(demo_model), excavation_zones=zones)
    assert any(f.code == "BACKFILL_CONCRETE_UNKNOWN" for f in takeoff.findings)
    assert "BACKFILL|granular" not in takeoff.item_totals


def test_excavation_zone_rejects_non_positive_dimensions():
    with pytest.raises(ValueError):
        ExcavationZone("P", 0, 2, 1)
    with pytest.raises(ValueError):
        ExcavationZone("P", 2, 2, 1, side_slope_hv=-0.5)


def test_include_roles_limits_the_scope(demo_model):
    takeoff = run_takeoff(build_model_view(demo_model), options=TakeoffOptions(include_roles=("slab",)))
    assert {q.category for q in takeoff.quantities} == {"concrete", "formwork"}
    assert takeoff.coverage["elements_measured"] == 1
