"""Reading the unified model into measured facts."""
from __future__ import annotations

import pytest

from continuum_mcp.engineering_platform.core.bim_domain import (
    BIMElement, BIMModel, MaterialAssignment, MaterialDefinition, PropertyDefinition, PropertySetDefinition,
    SpatialContainer, SpatialKind)
from continuum_mcp.engineering_platform.core.foundation import QuantityValue
from continuum_mcp.engineering_platform.cost import (
    GeometryMeasures, ModelSourceError, build_model_view, measures_from_solid_document)


def test_view_reads_elements_types_and_storeys(demo_model):
    view = build_model_view(demo_model)
    assert view.project_id == "PRJ-001"
    assert view.units == "m"
    assert len(view.elements) == 10
    slab = view.elements["SLAB-1"]
    assert slab.ifc_class == "IfcSlab"
    assert slab.discipline == "structural"
    assert slab.storey_name == "Level 1"
    assert slab.dimensions.length_m == pytest.approx(6.0)
    assert slab.dimensions.thickness_m == pytest.approx(0.2)
    assert slab.dimensions.net_area_m2 == pytest.approx(24.0)
    assert slab.concrete_grade == "C30"
    assert slab.materials[0].category == "concrete"


def test_rebar_element_units_and_grades(demo_model):
    view = build_model_view(demo_model)
    bar = view.elements["RB-1"]
    assert bar.number("NominalDiameter") == pytest.approx(0.016)
    assert bar.number("BarCount") == 6
    assert bar.steel_grade == "B420D"
    assert bar.dimensions.provenance["length_m"] == "property BarLength [m]"


def test_hosted_openings_are_resolved_through_relationships(demo_model):
    view = build_model_view(demo_model)
    openings = view.hosted_openings("WALL-1")
    assert [opening.element_id for opening in openings] == ["OPEN-1"]
    assert view.hosted_openings("WALL-2") == ()


def test_view_digest_is_stable_and_hex(demo_model):
    first = build_model_view(demo_model).digest
    second = build_model_view(demo_model).digest
    assert first == second
    assert len(first) == 64 and all(c in "0123456789abcdef" for c in first)


def test_unknown_model_unit_is_rejected(demo_model):
    demo_model.units = "cubits"
    with pytest.raises(ModelSourceError, match="unknown model length unit"):
        build_model_view(demo_model)


def test_mapping_model_is_accepted():
    payload = {
        "project_id": "MAP-1", "units": "m",
        "elements": [
            {"id": "S1", "name": "Slab", "ifc_class": "IfcSlab", "discipline": "structural",
             "storey": "Roof",
             "properties": {"Length": 5.0, "Width": 2.0, "Thickness": 0.25, "NetArea": 10.0},
             "materials": [{"id": "M1", "name": "C25 concrete", "category": "concrete", "role": "primary"}],
             "source_refs": ["dwg-01"]},
        ],
        "relationships": [],
    }
    view = build_model_view(payload)
    slab = view.elements["S1"]
    assert slab.dimensions.length_m == pytest.approx(5.0)
    assert slab.concrete_grade == "C25"
    assert slab.storey_name == "Roof"
    assert slab.source_refs == ("dwg-01",)


def test_mapping_model_in_millimetres_converts_to_metres():
    payload = {
        "project_id": "MAP-2", "units": "mm",
        "elements": [
            {"id": "B1", "name": "Beam", "ifc_class": "IfcBeam", "properties": {"Length": 6000, "Width": 300, "Depth": 600}},
        ],
    }
    view = build_model_view(payload)
    dims = view.elements["B1"].dimensions
    assert dims.length_m == pytest.approx(6.0)
    assert dims.width_m == pytest.approx(0.3)
    assert dims.depth_m == pytest.approx(0.6)


def test_mapping_model_duplicate_ids_rejected():
    payload = {"project_id": "X", "units": "m", "elements": [
        {"id": "E1", "name": "a", "ifc_class": "IfcSlab"}, {"id": "E1", "name": "b", "ifc_class": "IfcSlab"}]}
    with pytest.raises(ModelSourceError, match="duplicate element id"):
        build_model_view(payload)


def test_geometry_measures_are_used_when_supplied(demo_model):
    measures = {"SLAB-1": GeometryMeasures(volume_m3=5.5, total_surface_area_m2=61.0,
                                           computed_by="unit-test BREP")}
    view = build_model_view(demo_model, geometry_measures=measures)
    slab = view.elements["SLAB-1"]
    assert slab.geometry.volume_m3 == pytest.approx(5.5)
    assert slab.geometry.computed_by == "unit-test BREP"


def test_measures_from_solid_document_converts_mm_to_si():
    class Report:
        volume = 2_000_000_000.0  # mm3
        surface_area = 5_000_000.0  # mm2

    class Body:
        id = "body-1"
        bim_element_id = "SLAB-1"
        report = Report()

    class Document:
        bodies = {"body-1": Body()}

    measures = measures_from_solid_document(Document())
    assert measures["SLAB-1"].volume_m3 == pytest.approx(2.0)
    assert measures["SLAB-1"].total_surface_area_m2 == pytest.approx(5.0)
    assert "BREP" in measures["SLAB-1"].computed_by


def test_element_without_grade_reports_none():
    model = BIMModel("P", units="m", horizontal_crs="EPSG:32636", vertical_datum="EGM2008")
    model.register_source("s")
    model.add_property_set_definition(PropertySetDefinition("Qto", "Qto", (
        PropertyDefinition("Length", "quantity", unit="m"),)))
    model.add_type(type("T", (), {"id": "T1", "name": "Beam", "ifc_class": "IfcBeam", "discipline": "structural",
                                  "predefined_type": "NOTDEFINED", "property_set_ids": ("Qto",),
                                  "allowed_material_categories": ()})())
    model.add_element(BIMElement("B1", "T1", "Beam", None, {"Qto": {"Length": QuantityValue(3, "m", model.unit_registry)}},
                                source_refs=("s",)))
    view = build_model_view(model)
    assert view.elements["B1"].concrete_grade is None
