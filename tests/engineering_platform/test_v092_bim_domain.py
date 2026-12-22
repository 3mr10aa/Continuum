import pytest

from continuum_mcp.engineering_platform.core.bim_domain import (
    BIMModel, BIMElement, ElementTypeDefinition, PropertyDefinition, PropertySetDefinition,
    SpatialContainer, SpatialKind, MaterialDefinition, MaterialAssignment,
    Port, PortDomain, PortDirection, PortConnection, SystemDefinition, BIMRelationship, BIMProjectRepository,
)
from continuum_mcp.engineering_platform.core.foundation import Dimension, QuantityValue, UnitDefinition, UnitRegistry, SpatialPoint


def make_model():
    model = BIMModel("P-001", units="m", horizontal_crs="EPSG:32636", vertical_datum="EGM2008")
    model.register_source("survey-001")
    model.register_geometry("geom-wall-001")
    model.register_reference_frame("site-local")
    pset = PropertySetDefinition("Pset_WallCommon", "Wall Common", (
        PropertyDefinition("FireRating", "text", required=True),
        PropertyDefinition("LoadBearing", "boolean", required=True),
        PropertyDefinition("Thickness", "quantity", required=True, unit="mm", minimum=0.001),
        PropertyDefinition("Status", "enum", allowed_values=("NEW", "EXISTING", "DEMOLISH")),
        PropertyDefinition("ReferenceElement", "reference", reference_kind="element"),
    ))
    model.add_property_set_definition(pset)
    model.add_type(ElementTypeDefinition("TYPE-WALL-01", "Concrete external wall", "IfcWall", "architecture",
                                         property_set_ids=("Pset_WallCommon",),
                                         allowed_material_categories=("concrete", "masonry", "insulation")))
    model.add_spatial_container(SpatialContainer("SITE-01", "Project Site", SpatialKind.SITE))
    model.add_spatial_container(SpatialContainer("BLDG-01", "Building A", SpatialKind.BUILDING, "SITE-01"))
    model.add_spatial_container(SpatialContainer("LVL-00", "Ground Floor", SpatialKind.STOREY, "BLDG-01",
                                                 elevation=QuantityValue(0, "m", model.unit_registry)))
    model.add_spatial_container(SpatialContainer("SPACE-01", "Lobby", SpatialKind.SPACE, "LVL-00"))
    model.add_material(MaterialDefinition("MAT-CONC", "C30 Concrete", "concrete",
                                         {"compressive_strength": QuantityValue(30, "MPa", model.unit_registry)},
                                         source_refs=("survey-001",)))
    model.add_element(BIMElement("WALL-01", "TYPE-WALL-01", "External Wall A",
        "SPACE-01", {"Pset_WallCommon": {"FireRating": "120 min", "LoadBearing": True,
        "Thickness": QuantityValue(200, "mm", model.unit_registry), "Status": "NEW"}},
        source_refs=("survey-001",), geometry_ref="geom-wall-001", external_ids={"ifc": "2x$global-id"}))
    model.assign_material(MaterialAssignment("WALL-01", "MAT-CONC", "primary"))
    return model


def test_valid_bim_model_passes():
    model = make_model()
    report = model.validate()
    assert report["valid"], report["errors"]
    assert report["counts"]["elements"] == 1


def test_revision_increments_only_through_supported_mutations():
    model = make_model()
    assert model.revision == 12
    model.register_source("source-002")
    assert model.revision == 13


def test_duplicate_source_is_rejected():
    model = make_model()
    with pytest.raises(ValueError, match="duplicate source"):
        model.register_source("survey-001")


def test_element_cannot_reference_unknown_type():
    model = BIMModel("P", units="m", horizontal_crs="CRS", vertical_datum="VD")
    with pytest.raises(KeyError, match="unknown element type"):
        model.add_element(BIMElement("E", "MISSING", "Element"))


def test_element_cannot_reference_unknown_source():
    model = make_model()
    with pytest.raises(ValueError, match="unknown element source"):
        model.add_element(BIMElement("WALL-02", "TYPE-WALL-01", "Wall", source_refs=("not-registered",)))


def test_element_cannot_reference_unregistered_geometry():
    model = make_model()
    with pytest.raises(ValueError, match="unknown geometry"):
        model.add_element(BIMElement("WALL-02", "TYPE-WALL-01", "Wall", geometry_ref="missing"))


def test_required_property_is_enforced():
    model = make_model()
    model.elements["WALL-01"].property_sets["Pset_WallCommon"].pop("FireRating")
    report = model.validate()
    assert "PROPERTY_REQUIRED_MISSING" in {e["code"] for e in report["errors"]}


def test_undefined_property_is_rejected():
    model = make_model()
    model.elements["WALL-01"].property_sets["Pset_WallCommon"]["invented"] = 12
    report = model.validate()
    assert "PROPERTY_UNDEFINED" in {e["code"] for e in report["errors"]}


def test_unapproved_property_set_is_rejected():
    model = make_model()
    model.elements["WALL-01"].property_sets["Pset_Unknown"] = {"Foo": "bar"}
    report = model.validate()
    assert "PROPERTY_SET_NOT_ALLOWED" in {e["code"] for e in report["errors"]}


def test_wrong_property_type_is_rejected():
    model = make_model()
    model.elements["WALL-01"].property_sets["Pset_WallCommon"]["LoadBearing"] = "yes"
    report = model.validate()
    assert "PROPERTY_VALUE_INVALID" in {e["code"] for e in report["errors"]}


def test_wrong_quantity_dimension_is_rejected():
    model = make_model()
    model.elements["WALL-01"].property_sets["Pset_WallCommon"]["Thickness"] = QuantityValue(12, "kW", model.unit_registry)
    report = model.validate()
    assert "PROPERTY_VALUE_INVALID" in {e["code"] for e in report["errors"]}


def test_enum_contract_is_enforced():
    model = make_model()
    model.elements["WALL-01"].property_sets["Pset_WallCommon"]["Status"] = "MAYBE"
    report = model.validate()
    assert "PROPERTY_VALUE_INVALID" in {e["code"] for e in report["errors"]}


def test_quantity_minimum_is_applied_in_si_units():
    model = make_model()
    model.elements["WALL-01"].property_sets["Pset_WallCommon"]["Thickness"] = QuantityValue(0.5, "mm", model.unit_registry)
    report = model.validate()
    assert "PROPERTY_VALUE_INVALID" in {e["code"] for e in report["errors"]}


def test_spatial_parent_kind_is_enforced():
    model = make_model()
    model.spatial["LVL-00"] = SpatialContainer("LVL-00", "Ground Floor", SpatialKind.STOREY, "SITE-01")
    report = model.validate()
    assert "SPATIAL_PARENT_KIND_INVALID" in {e["code"] for e in report["errors"]}


def test_spatial_cycle_is_detected():
    model = make_model()
    model.add_spatial_container(SpatialContainer("ZONE-A", "Zone A", SpatialKind.ZONE, "ZONE-B"))
    model.add_spatial_container(SpatialContainer("ZONE-B", "Zone B", SpatialKind.ZONE, "ZONE-A"))
    report = model.validate()
    assert "SPATIAL_CONTAINMENT_CYCLE" in {e["code"] for e in report["errors"]}


def test_material_assignment_requires_existing_material_and_element():
    model = make_model()
    with pytest.raises(KeyError):
        model.assign_material(MaterialAssignment("WALL-01", "MAT-MISSING"))


def test_layer_material_requires_positive_thickness():
    registry = UnitRegistry()
    with pytest.raises(ValueError, match="positive length"):
        MaterialAssignment("E", "M", "layer", QuantityValue(0, "mm", registry), layer_index=0)


def test_fraction_sum_over_one_is_rejected():
    model = make_model()
    model.add_material(MaterialDefinition("MAT-MASONRY", "Masonry", "masonry"))
    model.assign_material(MaterialAssignment("WALL-01", "MAT-CONC", volume_fraction=0.7))
    model.assign_material(MaterialAssignment("WALL-01", "MAT-MASONRY", volume_fraction=0.5))
    report = model.validate()
    assert "MATERIAL_FRACTIONS_EXCEED_ONE" in {e["code"] for e in report["errors"]}


def test_material_category_contract_is_enforced():
    model = make_model()
    model.add_material(MaterialDefinition("MAT-GLASS", "Glass", "glazing"))
    model.assign_material(MaterialAssignment("WALL-01", "MAT-GLASS"))
    report = model.validate()
    assert "MATERIAL_CATEGORY_NOT_ALLOWED" in {e["code"] for e in report["errors"]}


def test_port_connection_with_matching_domain_and_opposite_directions_passes():
    model = make_model()
    model.add_type(ElementTypeDefinition("TYPE-PUMP", "Pump", "IfcPump", "mechanical"))
    model.add_type(ElementTypeDefinition("TYPE-PIPE", "Pipe", "IfcPipeSegment", "mechanical"))
    model.add_element(BIMElement("PUMP-01", "TYPE-PUMP", "Pump"))
    model.add_element(BIMElement("PIPE-01", "TYPE-PIPE", "Pipe"))
    model.add_port(Port("P-OUT", "PUMP-01", PortDomain.HYDRONIC, PortDirection.OUT, "DN50"))
    model.add_port(Port("P-IN", "PIPE-01", PortDomain.HYDRONIC, PortDirection.IN, "DN50"))
    model.connect_ports(PortConnection("C-01", "P-OUT", "P-IN"))
    assert model.validate()["valid"]


def test_port_domain_mismatch_is_detected():
    model = make_model()
    model.add_type(ElementTypeDefinition("TYPE-A", "A", "IfcPump", "mechanical"))
    model.add_type(ElementTypeDefinition("TYPE-B", "B", "IfcDuctSegment", "mechanical"))
    model.add_element(BIMElement("A", "TYPE-A", "A"))
    model.add_element(BIMElement("B", "TYPE-B", "B"))
    model.add_port(Port("PA", "A", PortDomain.HYDRONIC, PortDirection.OUT, "DN50"))
    model.add_port(Port("PB", "B", PortDomain.VENTILATION, PortDirection.IN, "DN50"))
    model.connect_ports(PortConnection("C", "PA", "PB"))
    assert "PORT_DOMAIN_MISMATCH" in {e["code"] for e in model.validate()["errors"]}


def test_port_direction_mismatch_is_detected():
    model = make_model()
    model.add_type(ElementTypeDefinition("TYPE-A", "A", "IfcPump", "mechanical"))
    model.add_type(ElementTypeDefinition("TYPE-B", "B", "IfcPipeSegment", "mechanical"))
    model.add_element(BIMElement("A", "TYPE-A", "A"))
    model.add_element(BIMElement("B", "TYPE-B", "B"))
    model.add_port(Port("PA", "A", PortDomain.HYDRONIC, PortDirection.OUT, "DN50"))
    model.add_port(Port("PB", "B", PortDomain.HYDRONIC, PortDirection.OUT, "DN50"))
    model.connect_ports(PortConnection("C", "PA", "PB"))
    assert "PORT_DIRECTION_MISMATCH" in {e["code"] for e in model.validate()["errors"]}


def test_port_connection_limit_is_enforced():
    model = make_model()
    model.add_type(ElementTypeDefinition("TYPE", "Pipe", "IfcPipeSegment", "mechanical"))
    for element_id in ("A", "B", "C"):
        model.add_element(BIMElement(element_id, "TYPE", element_id))
    model.add_port(Port("P0", "A", PortDomain.HYDRONIC, PortDirection.BIDIRECTIONAL, "DN50", max_connections=1))
    model.add_port(Port("P1", "B", PortDomain.HYDRONIC, PortDirection.BIDIRECTIONAL, "DN50"))
    model.add_port(Port("P2", "C", PortDomain.HYDRONIC, PortDirection.BIDIRECTIONAL, "DN50"))
    model.connect_ports(PortConnection("C1", "P0", "P1"))
    model.connect_ports(PortConnection("C2", "P0", "P2"))
    assert "PORT_CONNECTION_LIMIT_EXCEEDED" in {e["code"] for e in model.validate()["errors"]}


def test_port_position_must_use_registered_frame():
    model = make_model()
    model.add_type(ElementTypeDefinition("TYPE", "Pipe", "IfcPipeSegment", "mechanical"))
    model.add_element(BIMElement("PIPE", "TYPE", "Pipe"))
    with pytest.raises(ValueError, match="unknown frame"):
        model.add_port(Port("P", "PIPE", PortDomain.HYDRONIC, PortDirection.BIDIRECTIONAL,
                            "DN50", position=SpatialPoint(0, 0, 0, "unregistered")))


def test_system_membership_and_domain_are_validated():
    model = make_model()
    model.add_type(ElementTypeDefinition("TYPE-PUMP", "Pump", "IfcPump", "mechanical"))
    model.add_element(BIMElement("PUMP", "TYPE-PUMP", "Pump"))
    model.add_port(Port("P", "PUMP", PortDomain.HYDRONIC, PortDirection.OUT, "DN50"))
    model.add_system(SystemDefinition("SYS", "Heating Water", PortDomain.HYDRONIC, ("PUMP",), ("P",)))
    assert model.validate()["valid"]


def test_system_port_domain_mismatch_is_detected():
    model = make_model()
    model.add_type(ElementTypeDefinition("TYPE", "Pump", "IfcPump", "mechanical"))
    model.add_element(BIMElement("PUMP", "TYPE", "Pump"))
    model.add_port(Port("P", "PUMP", PortDomain.HYDRONIC, PortDirection.OUT, "DN50"))
    model.add_system(SystemDefinition("SYS", "Power", PortDomain.ELECTRICAL, ("PUMP",), ("P",)))
    assert "SYSTEM_PORT_DOMAIN_MISMATCH" in {e["code"] for e in model.validate()["errors"]}


def test_aggregation_cycle_is_detected():
    model = make_model()
    model.add_type(ElementTypeDefinition("TYPE", "Generic", "IfcBuildingElementProxy", "architecture"))
    model.add_element(BIMElement("E2", "TYPE", "Element 2"))
    model.add_relationship(BIMRelationship("WALL-01", "aggregates", "E2"))
    model.add_relationship(BIMRelationship("E2", "aggregates", "WALL-01"))
    assert "AGGREGATION_CYCLE" in {e["code"] for e in model.validate()["errors"]}


def test_duplicate_relationship_is_rejected_on_insertion():
    model = make_model()
    model.add_type(ElementTypeDefinition("TYPE", "Generic", "IfcBuildingElementProxy", "architecture"))
    model.add_element(BIMElement("E2", "TYPE", "Element 2"))
    rel = BIMRelationship("WALL-01", "supports", "E2")
    model.add_relationship(rel)
    with pytest.raises(ValueError, match="duplicate"):
        model.add_relationship(rel)


def test_canonical_snapshot_roundtrip_preserves_digest_and_global_ids():
    model = make_model()
    model.add_type(ElementTypeDefinition("TYPE-PUMP", "Pump", "IfcPump", "mechanical"))
    model.add_element(BIMElement("PUMP-01", "TYPE-PUMP", "Pump", external_ids={"ifc": "0123456789ABCDEFGHIJKLMN"}))
    restored = BIMModel.from_canonical_dict(model.canonical_dict())
    assert restored.digest() == model.digest()
    assert restored.elements["WALL-01"].external_ids["ifc"] == "2x$global-id"
    assert restored.elements["PUMP-01"].external_ids["ifc"] == "0123456789ABCDEFGHIJKLMN"


def test_custom_unit_registry_survives_snapshot_roundtrip():
    custom = UnitRegistry([UnitDefinition("widget", Dimension(length=1), 2.5)])
    model = BIMModel("P", units="widget", horizontal_crs="CRS", vertical_datum="VD", unit_registry=custom)
    model.register_source("S")
    model.add_property_set_definition(PropertySetDefinition("P", "Properties", (
        PropertyDefinition("Length", "quantity", required=True, unit="widget"),)))
    model.add_type(ElementTypeDefinition("T", "Type", "IfcBuildingElementProxy", "architecture", property_set_ids=("P",)))
    model.add_element(BIMElement("E", "T", "Element", property_sets={"P": {"Length": QuantityValue(4, "widget", custom)}}))
    restored = BIMModel.from_canonical_dict(model.canonical_dict())
    assert restored.digest() == model.digest()
    assert restored.elements["E"].property_sets["P"]["Length"].si_value == 10.0


def test_snapshot_schema_mismatch_is_rejected():
    model = make_model()
    snapshot = model.canonical_dict()
    snapshot["schema"] = "future-bim/99"
    with pytest.raises(ValueError, match="unsupported BIM schema"):
        BIMModel.from_canonical_dict(snapshot)


def test_non_finite_material_property_is_rejected():
    with pytest.raises(ValueError, match="finite"):
        MaterialDefinition("M", "Material", "concrete", {"density": float("inf")})


def test_material_quantity_property_roundtrips():
    model = make_model()
    restored = BIMModel.from_canonical_dict(model.canonical_dict())
    q = restored.materials["MAT-CONC"].properties["compressive_strength"]
    assert isinstance(q, QuantityValue)
    assert q.unit == "MPa"


def test_bim_digest_is_deterministic_independent_of_insertion_order():
    left = make_model()
    right = make_model()
    assert left.digest() == right.digest()


def test_duplicate_physical_port_pair_is_detected():
    model = make_model()
    model.add_type(ElementTypeDefinition("TYPE", "Pipe", "IfcPipeSegment", "mechanical"))
    model.add_element(BIMElement("A", "TYPE", "A"))
    model.add_element(BIMElement("B", "TYPE", "B"))
    model.add_port(Port("PA", "A", PortDomain.HYDRONIC, PortDirection.BIDIRECTIONAL, "DN50"))
    model.add_port(Port("PB", "B", PortDomain.HYDRONIC, PortDirection.BIDIRECTIONAL, "DN50"))
    model.connect_ports(PortConnection("C1", "PA", "PB"))
    model.connect_ports(PortConnection("C2", "PB", "PA"))
    assert "DUPLICATE_PORT_CONNECTION" in {e["code"] for e in model.validate()["errors"]}


def test_quantity_from_conflicting_registry_is_rejected():
    model = make_model()
    alternate = UnitRegistry([UnitDefinition("mm", Dimension(length=1), 0.01)])
    model.elements["WALL-01"].property_sets["Pset_WallCommon"]["Thickness"] = QuantityValue(200, "mm", alternate)
    report = model.validate()
    assert "QUANTITY_UNIT_UNREGISTERED_OR_CONFLICTING" in {e["code"] for e in report["errors"]}


def test_type_allowed_materials_are_checked_against_element_material_ids():
    model = make_model()
    model.add_material(MaterialDefinition("MAT-GLASS", "Glass", "glazing"))
    model.elements["WALL-01"].material_ids = ("MAT-GLASS",)
    report = model.validate()
    assert "ELEMENT_MATERIAL_MISSING" not in {e["code"] for e in report["errors"]}
    # The explicit material assignment and type category contract remain authoritative.
    model.assign_material(MaterialAssignment("WALL-01", "MAT-GLASS"))
    assert "MATERIAL_CATEGORY_NOT_ALLOWED" in {e["code"] for e in model.validate()["errors"]}


def test_bim_canonical_snapshot_conforms_to_json_schema():
    jsonschema = pytest.importorskip("jsonschema")
    import json
    from pathlib import Path
    model = make_model()
    model.add_material(MaterialDefinition("MAT-INS", "Insulation", "insulation"))
    model.assign_material(MaterialAssignment("WALL-01", "MAT-INS", "insulation",
        QuantityValue(50, "mm", model.unit_registry), layer_index=0))
    model.add_type(ElementTypeDefinition("TYPE-PUMP", "Pump", "IfcPump", "mechanical"))
    model.add_type(ElementTypeDefinition("TYPE-PIPE", "Pipe", "IfcPipeSegment", "mechanical"))
    model.add_element(BIMElement("PUMP", "TYPE-PUMP", "Pump"))
    model.add_element(BIMElement("PIPE", "TYPE-PIPE", "Pipe"))
    model.add_port(Port("P-OUT", "PUMP", PortDomain.HYDRONIC, PortDirection.OUT, "DN50",
        QuantityValue(50, "mm", model.unit_registry), SpatialPoint(0, 0, 0, "site-local")))
    model.add_port(Port("P-IN", "PIPE", PortDomain.HYDRONIC, PortDirection.IN, "DN50",
        QuantityValue(50, "mm", model.unit_registry), SpatialPoint(1, 0, 0, "site-local")))
    model.connect_ports(PortConnection("CONN", "P-OUT", "P-IN"))
    model.add_system(SystemDefinition("SYS", "Hydronic", PortDomain.HYDRONIC, ("PUMP", "PIPE"), ("P-OUT", "P-IN")))
    model.add_relationship(BIMRelationship("PUMP", "serves", "PIPE", ("survey-001",)))
    schema_path = Path(__file__).resolve().parents[3] / "schemas" / "continuum-bim-v1.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.validate(model.canonical_dict(), schema)


def test_layer_assignments_require_unique_contiguous_indices():
    model = make_model()
    model.add_material(MaterialDefinition("MAT-INS", "Insulation", "insulation"))
    model.assign_material(MaterialAssignment("WALL-01", "MAT-CONC", "layer",
        QuantityValue(150, "mm", model.unit_registry), layer_index=0))
    model.assign_material(MaterialAssignment("WALL-01", "MAT-INS", "insulation",
        QuantityValue(50, "mm", model.unit_registry), layer_index=2))
    assert "MATERIAL_LAYER_INDEX_GAP" in {e["code"] for e in model.validate()["errors"]}


def test_layer_indices_are_preserved_in_canonical_snapshot():
    model = make_model()
    model.add_material(MaterialDefinition("MAT-INS", "Insulation", "insulation"))
    model.assign_material(MaterialAssignment("WALL-01", "MAT-CONC", "layer",
        QuantityValue(150, "mm", model.unit_registry), layer_index=0))
    model.assign_material(MaterialAssignment("WALL-01", "MAT-INS", "insulation",
        QuantityValue(50, "mm", model.unit_registry), layer_index=1))
    restored = BIMModel.from_canonical_dict(model.canonical_dict())
    assert restored.digest() == model.digest()
    assert [a.layer_index for a in restored.material_assignments if a.layer_index is not None] == [0, 1]


def test_relationship_evidence_must_be_registered():
    model = make_model()
    model.add_type(ElementTypeDefinition("TYPE", "Generic", "IfcBuildingElementProxy", "architecture"))
    model.add_element(BIMElement("E2", "TYPE", "Element 2"))
    with pytest.raises(ValueError, match="unknown evidence"):
        model.add_relationship(BIMRelationship("WALL-01", "references", "E2", ("missing-source",)))


def test_hosting_relationship_cycle_is_detected():
    model = make_model()
    model.add_type(ElementTypeDefinition("TYPE", "Generic", "IfcBuildingElementProxy", "architecture"))
    model.add_element(BIMElement("E2", "TYPE", "Element 2"))
    model.add_relationship(BIMRelationship("WALL-01", "hosts", "E2"))
    model.add_relationship(BIMRelationship("E2", "hosts", "WALL-01"))
    assert "AGGREGATION_CYCLE" in {e["code"] for e in model.validate()["errors"]}


def test_multiple_aggregation_or_hosting_parents_are_detected():
    model = make_model()
    model.add_type(ElementTypeDefinition("TYPE", "Generic", "IfcBuildingElementProxy", "architecture"))
    model.add_element(BIMElement("E2", "TYPE", "Element 2"))
    model.add_element(BIMElement("E3", "TYPE", "Element 3"))
    model.add_relationship(BIMRelationship("WALL-01", "aggregates", "E2"))
    model.add_relationship(BIMRelationship("E3", "hosts", "E2"))
    assert "MULTIPLE_BIM_CONTAINMENT_PARENTS" in {e["code"] for e in model.validate()["errors"]}


def test_spatial_kind_must_be_declared_enum():
    with pytest.raises(ValueError, match="SpatialKind"):
        SpatialContainer("SITE", "Site", "site")


def test_system_domain_must_be_declared_enum():
    with pytest.raises(ValueError, match="PortDomain"):
        SystemDefinition("SYS", "System", "hydronic")


def test_port_max_connections_rejects_boolean():
    with pytest.raises(ValueError, match="positive integer"):
        Port("P", "E", PortDomain.DATA, PortDirection.BIDIRECTIONAL, "RJ45", max_connections=True)


def test_port_nominal_size_mismatch_is_detected_after_unit_conversion():
    model = make_model()
    model.add_type(ElementTypeDefinition("TYPE", "Pipe", "IfcPipeSegment", "mechanical"))
    model.add_element(BIMElement("A", "TYPE", "A"))
    model.add_element(BIMElement("B", "TYPE", "B"))
    model.add_port(Port("PA", "A", PortDomain.HYDRONIC, PortDirection.OUT, "PIPE", QuantityValue(50, "mm", model.unit_registry)))
    model.add_port(Port("PB", "B", PortDomain.HYDRONIC, PortDirection.IN, "PIPE", QuantityValue(0.06, "m", model.unit_registry)))
    model.connect_ports(PortConnection("C", "PA", "PB"))
    assert "PORT_NOMINAL_SIZE_MISMATCH" in {e["code"] for e in model.validate()["errors"]}


def test_property_reference_requires_existing_target():
    model = make_model()
    model.elements["WALL-01"].property_sets["Pset_WallCommon"]["ReferenceElement"] = "NOT-THERE"
    assert "PROPERTY_VALUE_INVALID" in {e["code"] for e in model.validate()["errors"]}


def test_bim_repository_create_load_and_hash_chain(tmp_path):
    from continuum_mcp.engineering_platform.core.store import ProjectStore
    repository = BIMProjectRepository(ProjectStore(tmp_path / "bim.sqlite"))
    model = make_model()
    assert repository.create(model, "BIM Repository Test") == 0
    restored, revision = repository.load(model.project_id)
    assert revision == 0
    assert restored.digest() == model.digest()
    assert repository.verify_chain(model.project_id)


def test_bim_repository_commit_is_atomic_and_append_only(tmp_path):
    from continuum_mcp.engineering_platform.core.store import ProjectStore
    from continuum_mcp.engineering_platform.core.store import RevisionConflict
    repository = BIMProjectRepository(ProjectStore(tmp_path / "bim.sqlite"))
    model = make_model()
    repository.create(model, "BIM Repository Test")
    model.add_type(ElementTypeDefinition("TYPE-DOOR", "Door", "IfcDoor", "architecture"))
    model.add_element(BIMElement("DOOR-01", "TYPE-DOOR", "Entrance Door", source_refs=("survey-001",)))
    revision = repository.commit(model, expected_revision=0, event_id="evt-001", actor_id="architect-01",
        reason="Add entrance door", subject_ids=("DOOR-01",), evidence_refs=("survey-001",))
    assert revision == 1
    assert repository.verify_chain(model.project_id)
    loaded, stored_revision = repository.load(model.project_id)
    assert stored_revision == 1
    assert loaded.digest() == model.digest()
    import json
    after_payload = json.loads(repository.events(model.project_id)[0]["after_json"])
    assert after_payload["snapshot_digest"] == loaded.digest()
    with pytest.raises(RevisionConflict):
        repository.commit(model, expected_revision=0, event_id="evt-stale", actor_id="architect-01",
            reason="Stale write", subject_ids=("DOOR-01",))
    assert len(repository.events(model.project_id)) == 1


def test_bim_repository_refuses_invalid_model(tmp_path):
    from continuum_mcp.engineering_platform.core.store import ProjectStore
    repository = BIMProjectRepository(ProjectStore(tmp_path / "bim.sqlite"))
    model = make_model()
    model.elements["WALL-01"].property_sets["Pset_WallCommon"].pop("FireRating")
    with pytest.raises(ValueError, match="invalid BIM model"):
        repository.create(model, "Invalid Model")


def test_bim_repository_refuses_unknown_event_evidence(tmp_path):
    from continuum_mcp.engineering_platform.core.store import ProjectStore
    repository = BIMProjectRepository(ProjectStore(tmp_path / "bim.sqlite"))
    model = make_model()
    repository.create(model, "BIM Repository Test")
    with pytest.raises(ValueError, match="unknown BIM event evidence"):
        repository.commit(model, expected_revision=0, event_id="evt-bad", actor_id="actor", reason="test",
            evidence_refs=("not-a-source",))


def test_supported_property_mutation_updates_revision_and_revalidates():
    model = make_model()
    before = model.revision
    model.set_element_property("WALL-01", "Pset_WallCommon", "FireRating", "90 min")
    assert model.revision == before + 1
    assert model.validate()["valid"]
    assert model.elements["WALL-01"].property_sets["Pset_WallCommon"]["FireRating"] == "90 min"


def test_supported_spatial_mutation_rejects_unknown_container():
    model = make_model()
    with pytest.raises(KeyError, match="unknown spatial container"):
        model.set_element_spatial_container("WALL-01", "NOWHERE")


def test_replace_element_requires_registered_references():
    from dataclasses import replace
    model = make_model()
    updated = replace(model.elements["WALL-01"], geometry_ref="missing")
    with pytest.raises(ValueError, match="unknown geometry"):
        model.replace_element(updated)


def test_relationship_validation_detects_evidence_removed_after_insertion():
    model = make_model()
    model.add_type(ElementTypeDefinition("TYPE", "Generic", "IfcBuildingElementProxy", "architecture"))
    model.add_element(BIMElement("E2", "TYPE", "Element 2"))
    model.add_relationship(BIMRelationship("WALL-01", "references", "E2", ("survey-001",)))
    model.source_refs.remove("survey-001")
    assert "RELATIONSHIP_EVIDENCE_MISSING" in {e["code"] for e in model.validate()["errors"]}


def test_property_definition_unknown_unit_is_reported():
    model = BIMModel("P", units="m", horizontal_crs="CRS", vertical_datum="VD")
    model.add_property_set_definition(PropertySetDefinition("PSET", "Pset", (
        PropertyDefinition("Length", "quantity", unit="unknown-unit"),)))
    report = model.validate()
    assert "PROPERTY_DEFINITION_UNIT_UNKNOWN" in {e["code"] for e in report["errors"]}


def test_property_definition_unit_dimension_mismatch_is_reported():
    model = BIMModel("P", units="m", horizontal_crs="CRS", vertical_datum="VD")
    model.add_property_set_definition(PropertySetDefinition("PSET", "Pset", (
        PropertyDefinition("Load", "quantity", unit="kN", dimension=Dimension(length=1)),)))
    report = model.validate()
    assert "PROPERTY_DEFINITION_DIMENSION_MISMATCH" in {e["code"] for e in report["errors"]}


def test_property_definition_rejects_non_numeric_limits():
    with pytest.raises(ValueError, match="finite number"):
        PropertyDefinition("Code", "text", minimum="A")


def test_material_fraction_rejects_non_numeric_input():
    with pytest.raises(ValueError, match="finite number"):
        MaterialAssignment("E", "M", volume_fraction="half")


def test_layer_index_rejects_boolean_input():
    with pytest.raises(ValueError, match="non-negative integer"):
        MaterialAssignment("E", "M", "layer", QuantityValue(1, "mm", UnitRegistry()), layer_index=True)


def test_empty_repository_subject_list_is_rejected(tmp_path):
    from continuum_mcp.engineering_platform.core.store import ProjectStore
    repository = BIMProjectRepository(ProjectStore(tmp_path / "bim.sqlite"))
    model = make_model()
    repository.create(model, "BIM Repository Test")
    with pytest.raises(ValueError, match="at least one subject"):
        repository.commit(model, expected_revision=0, event_id="evt-empty", actor_id="actor",
                          reason="invalid", subject_ids=())


def test_valid_property_reference_is_accepted():
    model = make_model()
    model.add_type(ElementTypeDefinition("TYPE-DOOR", "Door", "IfcDoor", "architecture"))
    model.add_element(BIMElement("DOOR", "TYPE-DOOR", "Door"))
    model.set_element_property("WALL-01", "Pset_WallCommon", "ReferenceElement", "DOOR")
    assert model.validate()["valid"]
