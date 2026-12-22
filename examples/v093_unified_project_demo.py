"""Create, validate, persist and rehydrate one Foundation + BIM aggregate."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from continuum_mcp.engineering_platform import (
    BIMModel, BIMElement, ElementTypeDefinition, PropertyDefinition,
    PropertySetDefinition, SpatialContainer, SpatialKind,
    FoundationProject, UnitContext, Site, ProjectLevel, Building,
    ReferenceFrame, SourceArtifact, Evidence, Discipline, EngineeringElement,
    GeometryRecord, Vec3, ProjectStore, UnifiedEngineeringProject,
    UnifiedProjectRepository,
)


def build_demo_project() -> UnifiedEngineeringProject:
    foundation = FoundationProject("CONTINUUM-DEMO", "Continuum Unified Demo", UnitContext.declared("m"))
    foundation.add_site(Site("SITE-01", "Demo Site",
        ReferenceFrame("SITE-LOCAL", "EPSG:32636", "EGM2008", "m")))
    foundation.add_level(ProjectLevel("LEVEL-00", "Ground Floor", 0.0, UnitContext.declared("m")))
    foundation.add_building(Building("BUILDING-01", "Demo Building", "SITE-01", ("LEVEL-00",)))
    foundation.add_source(SourceArtifact("SRC-SURVEY-01", "inputs/site-survey.dwg",
        "application/acad", "a" * 64, revision="A"))
    foundation.add_element(EngineeringElement("ENG-WALL-01", Discipline.ARCHITECTURE,
        "wall", None, evidence=[Evidence("SRC-SURVEY-01", "dxf", method="entity_import")]))
    foundation.add_geometry_record("ENG-WALL-01", GeometryRecord("GEOM-WALL-01", "polyline",
        (Vec3(0, 0, 0), Vec3(8, 0, 0)), "m", "SITE-LOCAL"))

    bim = BIMModel("CONTINUUM-DEMO", units="m", horizontal_crs="EPSG:32636", vertical_datum="EGM2008")
    bim.register_source("SRC-SURVEY-01")
    bim.register_geometry("GEOM-WALL-01")
    bim.register_reference_frame("SITE-LOCAL")
    bim.add_property_set_definition(PropertySetDefinition("Pset_WallCommon", "Wall Common", (
        PropertyDefinition("FireRating", "text", required=True),
        PropertyDefinition("LoadBearing", "boolean", required=True),
    )))
    bim.add_type(ElementTypeDefinition("TYPE-WALL-01", "Architectural Wall", "IfcWall", "architecture",
        property_set_ids=("Pset_WallCommon",)))
    bim.add_spatial_container(SpatialContainer("SITE-01", "Demo Site", SpatialKind.SITE))
    bim.add_spatial_container(SpatialContainer("BUILDING-01", "Demo Building", SpatialKind.BUILDING, "SITE-01"))
    bim.add_spatial_container(SpatialContainer("LEVEL-00", "Ground Floor", SpatialKind.STOREY, "BUILDING-01"))
    bim.add_spatial_container(SpatialContainer("SPACE-LOBBY", "Lobby", SpatialKind.SPACE, "LEVEL-00"))
    bim.add_element(BIMElement("BIM-WALL-01", "TYPE-WALL-01", "Lobby External Wall", "SPACE-LOBBY",
        {"Pset_WallCommon": {"FireRating": "120 min", "LoadBearing": True}},
        source_refs=("SRC-SURVEY-01",), geometry_ref="GEOM-WALL-01"))

    project = UnifiedEngineeringProject(foundation, bim)
    project.bind_element("BIM-WALL-01", "ENG-WALL-01")
    return project


def main() -> None:
    project = build_demo_project()
    report = project.validate()
    if not report["valid"]:
        raise SystemExit("Unified project failed validation: " + json.dumps(report["issues"], ensure_ascii=False))

    restored = UnifiedEngineeringProject.from_snapshot(project.snapshot())
    if restored.digest() != project.digest():
        raise SystemExit("Unified project snapshot round-trip digest mismatch")

    with tempfile.TemporaryDirectory(prefix="continuum-unified-") as directory:
        repository = UnifiedProjectRepository(ProjectStore(Path(directory) / "project.sqlite"))
        repository.create(project, "Unified Demo")
        loaded, revision = repository.load(project.id)
        if loaded.digest() != project.digest() or revision != 0 or not repository.verify_chain(project.id):
            raise SystemExit("Unified SQLite persistence verification failed")

    print(json.dumps({
        "valid": True,
        "project_id": project.id,
        "validation": report,
        "round_trip_digest_equal": True,
        "sqlite_repository_verified": True,
        "initial_revision": 0,
    }, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
