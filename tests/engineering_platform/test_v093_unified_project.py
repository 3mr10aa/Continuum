import json
from dataclasses import replace

import pytest

from continuum_mcp.engineering_platform import (
    BIMModel, BIMElement, ElementTypeDefinition, PropertyDefinition,
    PropertySetDefinition, SpatialContainer, SpatialKind,
    FoundationProject, UnitContext, Site, ProjectLevel, Building,
    ReferenceFrame, SourceArtifact, Evidence, Discipline, EngineeringElement,
    GeometryRecord, Vec3, ProjectStore, RevisionConflict,
    UnifiedEngineeringProject, UnifiedProjectRepository,
)


def make_foundation(*, project_id="P-001", unit="m", crs="EPSG:32636", datum="EGM2008",
                    geometry_id="geom-wall-001", source_id="survey-001"):
    project = FoundationProject(project_id, "Unified Demo", UnitContext.declared(unit))
    frame = ReferenceFrame("site-local", crs, datum, unit)
    project.add_site(Site("SITE-01", "Project Site", frame))
    project.add_level(ProjectLevel("LVL-00", "Ground Floor", 0.0, UnitContext.declared(unit)))
    project.add_building(Building("BLDG-01", "Building A", "SITE-01", ("LVL-00",)))
    project.add_source(SourceArtifact(source_id, "survey.dwg", "application/acad", "a" * 64))
    project.add_element(EngineeringElement("WALL-01", Discipline.ARCHITECTURE, "wall", None,
        evidence=[Evidence(source_id, "dwg")]))
    project.add_geometry_record("WALL-01", GeometryRecord(geometry_id, "polyline",
        (Vec3(0, 0, 0), Vec3(5, 0, 0)), unit, "site-local"))
    return project


def make_bim(*, project_id="P-001", unit="m", crs="EPSG:32636", datum="EGM2008",
             geometry_id="geom-wall-001", source_id="survey-001"):
    model = BIMModel(project_id, units=unit, horizontal_crs=crs, vertical_datum=datum)
    model.register_source(source_id)
    model.register_geometry(geometry_id)
    model.register_reference_frame("site-local")
    pset = PropertySetDefinition("Pset_WallCommon", "Wall Common", (
        PropertyDefinition("FireRating", "text", required=True),
    ))
    model.add_property_set_definition(pset)
    model.add_type(ElementTypeDefinition("TYPE-WALL-01", "Wall", "IfcWall", "architecture",
        property_set_ids=("Pset_WallCommon",)))
    model.add_spatial_container(SpatialContainer("SITE-01", "Project Site", SpatialKind.SITE))
    model.add_spatial_container(SpatialContainer("BLDG-01", "Building A", SpatialKind.BUILDING, "SITE-01"))
    model.add_spatial_container(SpatialContainer("LVL-00", "Ground Floor", SpatialKind.STOREY, "BLDG-01"))
    model.add_spatial_container(SpatialContainer("SPACE-01", "Lobby", SpatialKind.SPACE, "LVL-00"))
    model.add_element(BIMElement("WALL-01", "TYPE-WALL-01", "External Wall A", "SPACE-01",
        {"Pset_WallCommon": {"FireRating": "120 min"}}, source_refs=(source_id,),
        geometry_ref=geometry_id))
    return model


def make_unified(**kwargs):
    project = UnifiedEngineeringProject(make_foundation(**kwargs), make_bim(**kwargs))
    project.bind_element("WALL-01", "WALL-01")
    return project


def codes(report):
    return {issue["code"] for issue in report["issues"]}


def test_valid_foundation_and_bim_models_form_one_valid_aggregate():
    project = make_unified()
    report = project.validate()
    assert report["valid"], report["issues"]
    assert report["counts"] == {
        "bim_elements": 1, "mapped_elements": 1, "foundation_elements": 1,
        "shared_sources": 1, "shared_geometries": 1,
    }


def test_project_identity_mismatch_is_reported():
    project = UnifiedEngineeringProject(make_foundation(), make_bim(project_id="OTHER"))
    project.bind_element("WALL-01", "WALL-01")
    assert "PROJECT_ID_MISMATCH" in codes(project.validate())


def test_length_unit_mismatch_is_reported():
    project = UnifiedEngineeringProject(make_foundation(unit="m"), make_bim(unit="ft"))
    project.bind_element("WALL-01", "WALL-01")
    assert "PROJECT_LENGTH_UNIT_MISMATCH" in codes(project.validate())


def test_non_length_bim_unit_is_reported_without_crashing():
    project = make_unified()
    project.bim.units = "m2"
    assert "PROJECT_LENGTH_UNIT_INVALID" in codes(project.validate())


def test_horizontal_crs_and_vertical_datum_must_match_foundation_site():
    project = UnifiedEngineeringProject(make_foundation(), make_bim(crs="EPSG:4326", datum="LOCAL"))
    project.bind_element("WALL-01", "WALL-01")
    assert "PROJECT_SPATIAL_REFERENCE_MISMATCH" in codes(project.validate())


def test_each_bim_site_is_checked_against_its_own_foundation_frame():
    foundation = make_foundation()
    foundation.add_site(Site("SITE-02", "Second Site",
        ReferenceFrame("site-02-frame", "EPSG:4326", "LOCAL", "m")))
    bim = make_bim()
    bim.add_spatial_container(SpatialContainer("SITE-02", "Second Site", SpatialKind.SITE))
    project = UnifiedEngineeringProject(foundation, bim)
    project.bind_element("WALL-01", "WALL-01")
    assert "BIM_SITE_SPATIAL_REFERENCE_MISMATCH" in codes(project.validate())


def test_bim_and_foundation_element_disciplines_must_match():
    project = make_unified()
    project.bim.types["TYPE-WALL-01"] = ElementTypeDefinition(
        "TYPE-WALL-01", "Wall", "IfcWall", "structure")
    assert "ELEMENT_DISCIPLINE_MISMATCH" in codes(project.validate())


def test_bim_source_must_exist_in_foundation_provenance():
    project = UnifiedEngineeringProject(make_foundation(), make_bim(source_id="other-source"))
    project.bind_element("WALL-01", "WALL-01")
    assert "BIM_SOURCE_NOT_IN_FOUNDATION" in codes(project.validate())


def test_bim_frame_must_exist_in_foundation_registry():
    project = make_unified()
    project.bim.reference_frame_ids.add("unregistered-frame")
    assert "BIM_REFERENCE_FRAME_NOT_IN_FOUNDATION" in codes(project.validate())


def test_bim_geometry_must_exist_in_foundation_geometry_records():
    project = UnifiedEngineeringProject(make_foundation(), make_bim(geometry_id="geom-other"))
    project.bind_element("WALL-01", "WALL-01")
    assert "BIM_GEOMETRY_NOT_IN_FOUNDATION" in codes(project.validate())


def test_element_binding_is_required_by_default():
    project = UnifiedEngineeringProject(make_foundation(), make_bim())
    assert "BIM_ELEMENT_BINDING_MISSING" in codes(project.validate())
    assert project.validate(require_all_bindings=False)["valid"]


def test_duplicate_or_conflicting_element_bindings_are_rejected():
    project = make_unified()
    with pytest.raises(ValueError, match="duplicate element binding"):
        project.bind_element("WALL-01", "WALL-01")
    with pytest.raises(KeyError, match="unknown BIM element"):
        project.bind_element("UNKNOWN", "WALL-01")
    with pytest.raises(KeyError, match="unknown engineering element"):
        project.bind_element("WALL-01", "UNKNOWN")


def test_multiple_bim_objects_can_refine_one_foundation_element():
    project = make_unified()
    project.bim.add_element(BIMElement("WALL-02", "TYPE-WALL-01", "Wall panel", "SPACE-01",
        {"Pset_WallCommon": {"FireRating": "60 min"}}, source_refs=("survey-001",),
        geometry_ref="geom-wall-001"))
    project.bind_element("WALL-02", "WALL-01")
    report = project.validate()
    assert report["valid"], report["issues"]
    assert report["counts"]["mapped_elements"] == 2


def test_bound_element_evidence_must_be_shared():
    project = make_unified()
    project.bim.register_source("another-source")
    project.bim.elements["WALL-01"].source_refs = ("another-source",)
    assert "ELEMENT_EVIDENCE_NOT_SHARED" in codes(project.validate())


def test_bound_element_geometry_ids_must_match():
    project = make_unified()
    project.bim.register_geometry("geom-other")
    project.bim.elements["WALL-01"].geometry_ref = "geom-other"
    assert "BOUND_ELEMENT_GEOMETRY_MISMATCH" in codes(project.validate())


def test_bim_site_building_and_storey_are_cross_checked():
    project = make_unified()
    project.bim.spatial["BLDG-01"] = SpatialContainer("BLDG-01", "Building A", SpatialKind.BUILDING, "OTHER-SITE")
    assert "BIM_BUILDING_SITE_MISMATCH" in codes(project.validate())
    project.bim.spatial["LVL-00"] = SpatialContainer("LVL-00", "Ground Floor", SpatialKind.STOREY, "OTHER-BUILDING")
    assert "BIM_STOREY_BUILDING_MISMATCH" in codes(project.validate())


def test_unknown_bim_site_and_building_are_reported():
    project = make_unified()
    project.bim.spatial["SITE-EXTRA"] = SpatialContainer("SITE-EXTRA", "Extra Site", SpatialKind.SITE)
    project.bim.spatial["BLDG-EXTRA"] = SpatialContainer("BLDG-EXTRA", "Extra Building", SpatialKind.BUILDING, "SITE-01")
    result = codes(project.validate())
    assert "BIM_SITE_NOT_IN_FOUNDATION" in result
    assert "BIM_BUILDING_NOT_IN_FOUNDATION" in result


def test_snapshot_roundtrip_preserves_digest_and_bindings():
    project = make_unified()
    snapshot = project.snapshot()
    loaded = UnifiedEngineeringProject.from_snapshot(snapshot)
    assert loaded.digest() == project.digest()
    assert loaded.element_bindings == project.element_bindings
    assert loaded.validate()["valid"]


def test_snapshot_digest_detects_tampering():
    snapshot = make_unified().snapshot()
    snapshot["bim"]["elements"][0]["name"] = "Tampered wall"
    with pytest.raises(ValueError, match="content digest mismatch"):
        UnifiedEngineeringProject.from_snapshot(snapshot)


def test_unified_snapshot_rejects_unknown_schema():
    with pytest.raises(ValueError, match="schema"):
        UnifiedEngineeringProject.from_snapshot({"schema": "wrong"})


def test_repository_create_load_and_verify_event_chain(tmp_path):
    project = make_unified()
    repository = UnifiedProjectRepository(ProjectStore(tmp_path / "unified.sqlite"))
    assert repository.create(project, "Unified Demo") == 0
    loaded, revision = repository.load("P-001")
    assert revision == 0
    assert loaded.digest() == project.digest()
    assert repository.verify_chain("P-001")


def test_repository_commit_records_snapshot_digest_and_loads_revision(tmp_path):
    project = make_unified()
    repository = UnifiedProjectRepository(ProjectStore(tmp_path / "unified.sqlite"))
    repository.create(project, "Unified Demo")
    project.bim.replace_element(replace(project.bim.elements["WALL-01"], name="External Wall Updated"))
    new_revision = repository.commit(project, expected_revision=0, event_id="EV-001",
        actor_id="engineer-01", reason="Update element name", subject_ids=("WALL-01",),
        before={"name": "External Wall A"}, after={"name": "External Wall Updated"},
        evidence_refs=("survey-001",))
    assert new_revision == 1
    loaded, revision = repository.load("P-001")
    assert revision == 1
    assert loaded.bim.elements["WALL-01"].name == "External Wall Updated"
    event = repository.events("P-001")[-1]
    assert json.loads(event["after_json"])["snapshot_digest"] == loaded.snapshot()["content_digest"]


def test_repository_refuses_invalid_aggregate(tmp_path):
    project = UnifiedEngineeringProject(make_foundation(), make_bim())
    repository = UnifiedProjectRepository(ProjectStore(tmp_path / "unified.sqlite"))
    with pytest.raises(ValueError, match="cannot persist invalid"):
        repository.create(project, "Invalid")


def test_repository_optimistic_concurrency_rejects_stale_revision(tmp_path):
    project = make_unified()
    repository = UnifiedProjectRepository(ProjectStore(tmp_path / "unified.sqlite"))
    repository.create(project, "Unified Demo")
    project.bim.replace_element(replace(project.bim.elements["WALL-01"], name="Updated"))
    repository.commit(project, expected_revision=0, event_id="EV-001", actor_id="a",
        reason="first change", subject_ids=("WALL-01",))
    with pytest.raises(RevisionConflict):
        repository.commit(project, expected_revision=0, event_id="EV-002", actor_id="a",
            reason="stale change", subject_ids=("WALL-01",))


def test_repository_rejects_unknown_event_subject_and_evidence(tmp_path):
    project = make_unified()
    repository = UnifiedProjectRepository(ProjectStore(tmp_path / "unified.sqlite"))
    repository.create(project, "Unified Demo")
    with pytest.raises(ValueError, match="unknown unified-project event subjects"):
        repository.commit(project, expected_revision=0, event_id="EV-001", actor_id="a",
            reason="invalid subject", subject_ids=("NOPE",))
    with pytest.raises(ValueError, match="unknown unified-project event evidence"):
        repository.commit(project, expected_revision=0, event_id="EV-002", actor_id="a",
            reason="invalid evidence", evidence_refs=("NOPE",))


def test_repository_rejects_event_without_reason_or_actor(tmp_path):
    project = make_unified()
    repository = UnifiedProjectRepository(ProjectStore(tmp_path / "unified.sqlite"))
    repository.create(project, "Unified Demo")
    with pytest.raises(ValueError, match="event id/type, actor, reason"):
        repository.commit(project, expected_revision=0, event_id="EV-001", actor_id="",
            reason="", subject_ids=("P-001",))


def test_repository_empty_event_chain_is_valid_for_new_project(tmp_path):
    project = make_unified()
    repository = UnifiedProjectRepository(ProjectStore(tmp_path / "unified.sqlite"))
    repository.create(project, "Unified Demo")
    assert repository.verify_chain("P-001")
    assert repository.events("P-001") == []


def test_repository_multiple_commits_keep_snapshot_digest_continuity(tmp_path):
    project = make_unified()
    repository = UnifiedProjectRepository(ProjectStore(tmp_path / "unified.sqlite"))
    repository.create(project, "Unified Demo")

    project.bim.replace_element(replace(project.bim.elements["WALL-01"], name="Revision 1"))
    repository.commit(project, expected_revision=0, event_id="EV-001", actor_id="a",
        reason="first change", subject_ids=("WALL-01",))
    first_digest = project.snapshot()["content_digest"]

    project.bim.replace_element(replace(project.bim.elements["WALL-01"], name="Revision 2"))
    repository.commit(project, expected_revision=1, event_id="EV-002", actor_id="a",
        reason="second change", subject_ids=("WALL-01",))

    events = repository.events("P-001")
    assert json.loads(events[1]["before_json"])["snapshot_digest"] == first_digest
    assert repository.verify_chain("P-001")
    loaded, revision = repository.load("P-001")
    assert revision == 2
    assert loaded.bim.elements["WALL-01"].name == "Revision 2"


def test_unified_project_json_schema_validates_persistable_snapshot():
    jsonschema = pytest.importorskip("jsonschema")
    from pathlib import Path

    project = make_unified()
    instance = json.loads(ProjectStore._json(project.snapshot()))
    schema_path = Path(__file__).resolve().parents[3] / "schemas" / "continuum-unified-project-v1.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    errors = list(jsonschema.Draft202012Validator(schema).iter_errors(instance))
    assert not errors, [error.message for error in errors]
