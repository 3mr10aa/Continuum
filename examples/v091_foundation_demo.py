"""Small smoke demo for the v0.9.0-dev.2 integrated foundation layer."""
from __future__ import annotations

from continuum_mcp.engineering_platform import (
    FoundationProject, UnitContext, Site, ReferenceFrame, ProjectLevel,
    Building, SourceArtifact, GroundModel, SurveyVertex, TerrainSurface,
)


def main() -> None:
    project = FoundationProject("P-001", "Continuum Foundation Demo", UnitContext.declared("m"))
    project.add_site(Site("SITE-01", "Main Site",
        ReferenceFrame("RF-01", "EPSG:32636", "EGM96", "m"),
        terrain_surface_ids=("EXISTING-GROUND",)))
    project.add_level(ProjectLevel("L0", "Ground", 0.0, UnitContext.declared("m")))
    project.add_building(Building("B-01", "Building A", "SITE-01", ("L0",)))
    project.add_source(SourceArtifact("SURVEY-01", "survey.csv", "text/csv", "a" * 64))
    ground = GroundModel("GROUND-01", "SITE-01", "EPSG:32636", "EGM96", "m")
    project.add_ground_model(ground)
    vertices = (
        SurveyVertex(0, 0, 10, "P1", "SURVEY-01"),
        SurveyVertex(20, 0, 11, "P2", "SURVEY-01"),
        SurveyVertex(0, 20, 10.5, "P3", "SURVEY-01"),
    )
    project.add_ground_surface("GROUND-01", TerrainSurface(
        "EXISTING-GROUND", vertices, ((0, 1, 2),),
        "EPSG:32636", "EGM96", "m", ("SURVEY-01",)))
    report = project.validate()
    print(report)
    if not report["valid"]:
        raise SystemExit(1)
    restored = FoundationProject.from_snapshot(project.snapshot())
    assert restored.digest() == project.digest()
    print({"project_digest": project.digest(), "revision": project.revision,
           "round_trip": "passed"})


if __name__ == "__main__":
    main()
