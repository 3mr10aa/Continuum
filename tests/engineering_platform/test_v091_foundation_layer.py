import pytest

from continuum_mcp.engineering_platform import (
    Dimension, UnitRegistry, SpatialPoint, SpatialReferenceRegistry,
    ReferenceFrame, CoordinateTransform, Vec3, GeometryRecord,
    FoundationProject, UnitContext, Site, ProjectLevel, Building,
    SourceArtifact, Evidence, Discipline, EngineeringElement,
    DerivationRecord, ApprovalRecord, Fact, GroundModel, Confidence,
    SurveyVertex, TerrainSurface, GeotechnicalBorehole, SoilStratum,
    GroundwaterObservation, ProjectGraph,
)


def test_quantity_conversion_and_dimension_guard():
    units = UnitRegistry()
    total = units.quantity(2, "ft") + units.quantity(6, "in")
    assert total.to("m").value == pytest.approx(0.762)
    assert units.quantity(1, "MPa").to("N/mm2").value == pytest.approx(1)
    assert units.quantity(180, "deg").to("rad").value == pytest.approx(3.141592653589793)
    with pytest.raises(ValueError):
        units.quantity(1, "m") + units.quantity(1, "m2")
    with pytest.raises(ValueError):
        units.quantity(90, "deg") + units.quantity(1, "1")


def test_quantity_algebra_keeps_result_dimensions():
    units = UnitRegistry()
    force = units.quantity(2, "kN")
    length = units.quantity(3, "m")
    moment = force * length
    assert moment.dimension == Dimension(1, 2, -2, 0, 0, 0)
    assert moment.to("kJ").value == pytest.approx(6)
    density = units.quantity(1800, "kg/m3")
    assert density.to("kg/m3").value == pytest.approx(1800)
    with pytest.raises(ZeroDivisionError):
        force / units.quantity(0, "N")


def test_spatial_registry_resolves_forward_and_reverse_transform():
    registry = SpatialReferenceRegistry()
    registry.add_frame(ReferenceFrame("local", "LOCAL", "VD1", "m"))
    registry.add_frame(ReferenceFrame("grid", "EPSG:32636", "VD1", "m"))
    registry.add_frame(ReferenceFrame("site", "SITE", "VD1", "m"))
    registry.add_transform(CoordinateTransform("a", "local", "grid",
        (1,0,0,100, 0,1,0,200, 0,0,1,5, 0,0,0,1), "translation", "survey", 0.01))
    registry.add_transform(CoordinateTransform("b", "grid", "site",
        (1,0,0,10, 0,1,0,20, 0,0,1,0, 0,0,0,1), "translation", "control", 0.02))
    point = registry.transform_point(SpatialPoint(1, 2, 3, "local"), "site")
    assert (point.x, point.y, point.z) == pytest.approx((111, 222, 8))
    back = registry.transform_point(point, "local")
    assert (back.x, back.y, back.z) == pytest.approx((1, 2, 3))


def test_spatial_registry_fails_on_ambiguous_shortest_paths():
    registry = SpatialReferenceRegistry()
    for frame in ("a", "b", "c", "d"):
        registry.add_frame(ReferenceFrame(frame, frame, "VD", "m"))
    matrix = (1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1)
    registry.add_transform(CoordinateTransform("ab", "a", "b", matrix, "id", "test"))
    registry.add_transform(CoordinateTransform("bd", "b", "d", matrix, "id", "test"))
    registry.add_transform(CoordinateTransform("ac", "a", "c", matrix, "id", "test"))
    registry.add_transform(CoordinateTransform("cd", "c", "d", matrix, "id", "test"))
    with pytest.raises(ValueError, match="ambiguous"):
        registry.resolve("a", "d")


def test_spatial_registry_rejects_implicit_unit_change():
    registry = SpatialReferenceRegistry()
    registry.add_frame(ReferenceFrame("m", "LOCAL-A", "VD", "m"))
    registry.add_frame(ReferenceFrame("ft", "LOCAL-B", "VD", "ft"))
    matrix = (1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1)
    with pytest.raises(ValueError, match="unit"):
        registry.add_transform(CoordinateTransform("bad", "m", "ft", matrix, "id", "unknown"))


def test_geometry_record_checks_polygon_self_intersection_and_planarity():
    bowtie = GeometryRecord("bow", "polygon", (
        Vec3(0,0,0), Vec3(2,2,0), Vec3(0,2,0), Vec3(2,0,0)), "m", "site", True)
    report = bowtie.validate()
    assert not report["valid"]
    assert any(issue.startswith("SELF_INTERSECTION") for issue in report["issues"])
    nonplanar = GeometryRecord("np", "polygon", (
        Vec3(0,0,0), Vec3(1,0,0), Vec3(1,1,0.1), Vec3(0,1,0)), "m", "site", True)
    assert "NON_PLANAR_POLYGON" in nonplanar.validate()["issues"]


def test_geometry_record_valid_polygon_area_and_mesh_closedness():
    polygon = GeometryRecord("p", "polygon", (
        Vec3(0,0,0), Vec3(2,0,0), Vec3(2,1,0), Vec3(0,1,0)), "m", "site", True)
    assert polygon.validate()["valid"]
    assert polygon.validate()["area"] == pytest.approx(2.0)
    assert polygon.validate()["area_unit"] == "m2"
    assert polygon.validate()["length"] == pytest.approx(6.0)
    tetra = GeometryRecord("tetra", "mesh", (
        Vec3(0,0,0), Vec3(1,0,0), Vec3(0,1,0), Vec3(0,0,1)), "m", "site",
        faces=((0,2,1),(0,1,3),(1,2,3),(2,0,3)))
    assert tetra.validate(require_closed_mesh=True)["valid"]


def test_foundation_project_integrates_provenance_and_approval():
    project = FoundationProject("P", "Foundation demo", UnitContext.declared("m"))
    project.add_site(Site("S", "Site", ReferenceFrame("RF", "EPSG:32636", "EGM96", "m")))
    project.add_level(ProjectLevel("L0", "Ground", 0, UnitContext.declared("m")))
    project.add_building(Building("B", "Building", "S", ("L0",)))
    source = SourceArtifact("SRC", "survey.dwg", "application/acad", "a"*64)
    project.add_source(source)
    element = EngineeringElement("W1", Discipline.ARCHITECTURE, "wall", None,
                                 evidence=[Evidence("SRC", "dwg", confidence=Confidence.OBSERVED)])
    project.add_element(element)
    derivation = DerivationRecord("D1", "W1", "measured_wall_height", ("SRC",),
                                  {"method": "dimension"}, "Continuum", "dev.2", "b"*64)
    project.add_derivation(derivation)
    derived = Fact("W1", "height", 3.2, (), "D1", confidence="derived")
    project.add_fact(derived)
    approval = ApprovalRecord("A1", "W1", "reviewer", "approved", "checked against section",
                              ("SRC",), "wall height")
    project.add_approval(approval)
    approved = Fact("W1", "height_approved", 3.2, ("SRC",), approval_ref="A1", confidence="approved")
    project.add_fact(approved)
    assert project.validate()["valid"]
    before = project.digest()
    project.graph.elements["W1"].properties["material"] = "concrete"
    assert project.digest() != before


def test_foundation_project_rejects_unknown_provenance_refs():
    project = FoundationProject("P", "P", UnitContext.declared("m"))
    project.graph.add_element(EngineeringElement("W", Discipline.ARCHITECTURE, "wall", None))
    with pytest.raises(ValueError, match="unknown"):
        project.add_fact(Fact("W", "height", 3, ("MISSING",)))
    with pytest.raises(ValueError, match="unknown"):
        project.add_derivation(DerivationRecord("D", "W", "calc", ("MISSING",), {}, "tool", "1", "a"*64))


def test_ground_model_preserves_unknown_strata_and_checks_collar():
    vertices = (SurveyVertex(0,0,10,"A","survey"), SurveyVertex(10,0,10,"B","survey"),
                SurveyVertex(0,10,10,"C","survey"))
    surface = TerrainSurface("EG", vertices, ((0,1,2),), "EPSG:32636", "EGM96", "m", ("survey",))
    borehole = GeotechnicalBorehole("BH1", 2, 2, 10.1, 10, "EPSG:32636", "EGM96", "m",
        (SoilStratum("S1", 1, 3, "clay", evidence_refs=("log#1",)),
         SoilStratum("S2", 5, 8, "sand", evidence_refs=("log#2",))),
        ("borehole-log",), (GroundwaterObservation(4, "2026-01-01", "standpipe", ("gw#1",), True),))
    ground = GroundModel("G", "SITE", "EPSG:32636", "EGM96", "m")
    ground.add_surface(surface)
    ground.add_borehole(borehole)
    check = ground.collar_check("BH1", "EG", 0.2)
    assert check["passed"] and check["residual"] == pytest.approx(0.1)
    profile = ground.stratigraphy_profile("BH1")
    assert [item["kind"] for item in profile["intervals"]] == [
        "unknown_gap", "logged_stratum", "unknown_gap", "logged_stratum", "unknown_gap"]
    assert profile["unknown_depth"] == pytest.approx(5)
    assert ground.groundwater_elevations("BH1")[0]["groundwater_elevation"] == pytest.approx(6.1)


def test_ground_model_rejects_vertical_datum_mismatch():
    ground = GroundModel("G", "S", "EPSG:32636", "EGM96", "m")
    vertices = (SurveyVertex(0,0,0,"A","s"), SurveyVertex(1,0,0,"B","s"), SurveyVertex(0,1,0,"C","s"))
    wrong = TerrainSurface("T", vertices, ((0,1,2),), "EPSG:32636", "LOCAL", "m", ("s",))
    with pytest.raises(ValueError, match="datum"):
        ground.add_surface(wrong)


def test_project_graph_cycle_detection_is_iterative_for_deep_graph():
    graph = ProjectGraph()
    for i in range(1500):
        graph.elements[str(i)] = EngineeringElement(str(i), Discipline.CIVIL, "node", None)
    for i in range(1499):
        graph.relations.append((str(i), "contained_in", str(i+1)))
    assert graph.validate() == []
    graph.relations.append(("1499", "contained_in", "0"))
    assert any(f.code == "RELATION_CYCLE" for f in graph.validate())


def test_foundation_project_binds_ground_model_to_site_reference():
    project = FoundationProject("P", "Ground integration", UnitContext.declared("m"))
    project.add_site(Site("S", "Site", ReferenceFrame("RF", "EPSG:32636", "EGM96", "m"),
                          terrain_surface_ids=("TIN",)))
    project.add_source(SourceArtifact("survey", "survey.csv", "text/csv", "c"*64))
    model = GroundModel("GM", "S", "EPSG:32636", "EGM96", "m")
    vertices = (SurveyVertex(0,0,0,"A","survey"), SurveyVertex(1,0,0,"B","survey"),
                SurveyVertex(0,1,0,"C","survey"))
    project.add_ground_model(model)
    project.add_ground_surface("GM", TerrainSurface("TIN", vertices, ((0,1,2),), "EPSG:32636", "EGM96", "m", ("survey",)))
    assert project.validate()["valid"]
    wrong = GroundModel("BAD", "S", "EPSG:32636", "LOCAL", "m")
    with pytest.raises(ValueError, match="spatial reference"):
        project.add_ground_model(wrong)


def test_project_store_roundtrips_canonical_dataclass_snapshot(tmp_path):
    from continuum_mcp.engineering_platform import ProjectStore
    project = FoundationProject("P", "Persistence", UnitContext.declared("m"))
    project.add_site(Site("S", "Site", ReferenceFrame("RF", "EPSG:32636", "EGM96", "m")))
    store = ProjectStore(tmp_path / "foundation.sqlite")
    store.create_project("P", "Persistence", project.snapshot())
    loaded = store.load_snapshot("P")
    assert loaded["snapshot"]["schema"] == "continuum-foundation/1"
    assert loaded["snapshot_digest"] == project.digest()
    assert store.verify_chain("P")


def test_geometry_record_rejects_unknown_or_nonlinear_coordinate_unit():
    with pytest.raises(ValueError, match="unknown unit"):
        GeometryRecord("bad", "point", (Vec3(0,0,0),), "mystery", "RF")
    with pytest.raises(ValueError, match="length unit"):
        GeometryRecord("bad-area", "point", (Vec3(0,0,0),), "m2", "RF")


def test_closed_mesh_requires_consistent_face_orientation():
    bad_orientation = GeometryRecord("bad-tetra", "mesh", (
        Vec3(0,0,0), Vec3(1,0,0), Vec3(0,1,0), Vec3(0,0,1)), "m", "RF",
        faces=((0,2,1),(0,1,3),(1,2,3),(2,3,0)))
    report = bad_orientation.validate(require_closed_mesh=True)
    assert not report["valid"]
    assert "INCONSISTENT_FACE_ORIENTATION" in report["issues"]


def test_foundation_revision_tracks_supported_mutations():
    project = FoundationProject("P", "Revision", UnitContext.declared("m"))
    assert project.revision == 0
    project.add_site(Site("S", "Site", ReferenceFrame("RF", "EPSG:32636", "EGM96", "m")))
    project.add_level(ProjectLevel("L", "Level", 0, UnitContext.declared("m")))
    project.add_building(Building("B", "Building", "S", ("L",)))
    assert project.revision == 3
    assert project.model.revision == 3
    project.add_source(SourceArtifact("SRC", "source.dwg", "application/acad", "d"*64))
    assert project.revision == 4
    assert project.validate()["revision"] == 4


def test_foundation_validation_flags_missing_ground_evidence():
    project = FoundationProject("P", "Evidence", UnitContext.declared("m"))
    project.add_site(Site("S", "Site", ReferenceFrame("RF", "EPSG:32636", "EGM96", "m")))
    model = GroundModel("GM", "S", "EPSG:32636", "EGM96", "m")
    vertices = (SurveyVertex(0,0,0,"A","unregistered-survey"),
                SurveyVertex(1,0,0,"B","unregistered-survey"),
                SurveyVertex(0,1,0,"C","unregistered-survey"))
    project.add_ground_model(model)
    project.add_ground_surface("GM", TerrainSurface("TIN", vertices, ((0,1,2),),
        "EPSG:32636", "EGM96", "m", ("unregistered-survey",)))
    report = project.validate()
    assert not report["valid"]
    assert any(issue["code"] == "GROUND_EVIDENCE_SOURCE_MISSING" for issue in report["issues"])


def test_foundation_validation_does_not_treat_unreferenced_observation_as_verified():
    project = FoundationProject("P", "No source", UnitContext.declared("m"))
    project.graph.add_element(EngineeringElement("W", Discipline.ARCHITECTURE, "wall", None))
    report = project.validate()
    assert not report["valid"]
    assert any(issue["code"] == "ELEMENT_OBSERVED_WITHOUT_SOURCE" for issue in report["issues"])


def test_derivation_record_requires_real_result_digest():
    with pytest.raises(ValueError, match="SHA-256"):
        DerivationRecord("D", "W", "calc", ("SRC",), {}, "tool", "1", "not-a-digest")


def test_ground_model_terrain_sources_must_be_registered_in_project():
    project = FoundationProject("P", "Ground provenance", UnitContext.declared("m"))
    project.add_site(Site("S", "Site", ReferenceFrame("RF", "EPSG:32636", "EGM96", "m"),
                          terrain_surface_ids=("TIN",)))
    model = GroundModel("GM", "S", "EPSG:32636", "EGM96", "m")
    vertices = (SurveyVertex(0,0,0,"A","survey-source"), SurveyVertex(1,0,0,"B","survey-source"),
                SurveyVertex(0,1,0,"C","survey-source"))
    project.add_ground_model(model)
    project.add_ground_surface("GM", TerrainSurface("TIN", vertices, ((0,1,2),),
        "EPSG:32636", "EGM96", "m", ("survey-source",)))
    assert not project.validate()["valid"]
    project.add_source(SourceArtifact("survey-source", "survey.csv", "text/csv", "e"*64))
    assert project.validate()["valid"]


def test_foundation_snapshot_rehydrates_full_typed_project_without_loss(tmp_path):
    from continuum_mcp.engineering_platform import Point3, Geometry
    project = FoundationProject("P", "Round trip", UnitContext.declared("m"))
    project.add_site(Site("S", "Site", ReferenceFrame("RF", "EPSG:32636", "EGM96", "m"),
                          terrain_surface_ids=("TIN",)))
    project.add_level(ProjectLevel("L0", "Ground", 0.0, UnitContext.declared("m")))
    project.add_building(Building("B", "Building", "S", ("L0",)))
    project.add_source(SourceArtifact("SRC", "survey.dwg", "application/acad", "f"*64))
    project.add_reference_frame(ReferenceFrame("LOCAL", "LOCAL:1", "EGM96", "m"))
    project.add_transform(CoordinateTransform("LOCAL_TO_SITE", "LOCAL", "RF",
        (1,0,0,100, 0,1,0,200, 0,0,1,0, 0,0,0,1), "site calibration", "survey", 0.01))
    element = EngineeringElement("W1", Discipline.ARCHITECTURE, "wall",
        Geometry("polyline", (Point3(0,0,0), Point3(4,0,0)), False),
        {"thickness_mm": 200}, [Evidence("SRC", "dwg", source_handle="A1")])
    project.add_element(element)
    project.add_geometry_record("W1", GeometryRecord("W1-GEOM", "polyline",
        (Vec3(0,0,0), Vec3(4,0,0)), "m", "RF"))
    project.add_derivation(DerivationRecord("D1", "W1", "measured_length", ("SRC",),
        {"method": "dimension"}, "Continuum", "dev.2", "1"*64))
    derived = Fact("W1", "length_m", 4.0, (), "D1", confidence="derived")
    project.add_fact(derived)
    project.add_approval(ApprovalRecord("A1", "W1", "reviewer", "approved",
        "checked against source drawing", ("SRC",), "geometry"))
    project.add_fact(Fact("W1", "length_approved_m", 4.0, ("SRC",),
                          approval_ref="A1", confidence="approved"))
    ground = GroundModel("GM", "S", "EPSG:32636", "EGM96", "m")
    project.add_ground_model(ground)
    vertices = (SurveyVertex(0,0,10,"P1","SRC"), SurveyVertex(5,0,10,"P2","SRC"),
                SurveyVertex(0,5,10,"P3","SRC"))
    project.add_ground_surface("GM", TerrainSurface("TIN", vertices, ((0,1,2),),
        "EPSG:32636", "EGM96", "m", ("SRC",)))
    borehole = GeotechnicalBorehole("BH1", 1, 1, 10, 5, "EPSG:32636", "EGM96", "m",
        (SoilStratum("CLAY", 0, 2, "clay", evidence_refs=("SRC",)),), ("SRC",),
        (GroundwaterObservation(1.5, "2026-06-01", "standpipe", ("SRC",), True),))
    project.add_borehole("GM", borehole)
    assert project.validate()["valid"]
    snapshot = project.snapshot()
    restored = FoundationProject.from_snapshot(snapshot)
    assert restored.digest() == project.digest()
    assert restored.validate()["valid"]
    assert restored.revision == project.revision
    assert restored.graph.elements["W1"].geometry.points[1].x == pytest.approx(4)
    assert restored.geometry_records["W1"].vertices[1].x == pytest.approx(4)
    assert restored.ground_models["GM"].surfaces["TIN"].vertices[2].z == pytest.approx(10)
    assert restored.ground_models["GM"].boreholes["BH1"].strata[0].description == "clay"
    from continuum_mcp.engineering_platform import ProjectStore
    store = ProjectStore(tmp_path / "full-foundation.sqlite")
    store.create_project("P", "Round trip", snapshot)
    stored_snapshot = store.load_snapshot("P")["snapshot"]
    stored_restore = FoundationProject.from_snapshot(stored_snapshot)
    assert stored_restore.digest() == project.digest()


def test_foundation_snapshot_rejects_unsupported_schema():
    with pytest.raises(ValueError, match="schema"):
        FoundationProject.from_snapshot({"schema": "old"})


def test_polygon_detects_nonadjacent_touching_edges_not_only_proper_crossings():
    touching = GeometryRecord("touching", "polygon", (
        Vec3(0,0,0), Vec3(2,0,0), Vec3(2,2,0),
        Vec3(1,0,0), Vec3(0,2,0)), "m", "RF", True)
    report = touching.validate()
    assert not report["valid"]
    assert any(issue.startswith("SELF_INTERSECTION") for issue in report["issues"])


def test_mesh_validator_flags_orphan_vertices_and_duplicate_faces():
    geometry = GeometryRecord("bad-mesh", "mesh", (
        Vec3(0,0,0), Vec3(1,0,0), Vec3(0,1,0), Vec3(0,0,1), Vec3(5,5,5)),
        "m", "RF", faces=((0,1,2),(0,1,2)))
    report = geometry.validate()
    assert "MESH_ORPHAN_VERTICES" in report["issues"]
    assert "DUPLICATE_MESH_FACE" in report["issues"]


def test_foundation_geometry_record_must_use_registered_frame_and_matching_unit():
    project = FoundationProject("P", "Geometry frame", UnitContext.declared("m"))
    project.add_site(Site("S", "Site", ReferenceFrame("RF", "EPSG:32636", "EGM96", "m")))
    project.add_source(SourceArtifact("SRC", "x.dwg", "application/acad", "a"*64))
    project.add_element(EngineeringElement("W", Discipline.ARCHITECTURE, "wall", None,
        evidence=[Evidence("SRC", "dwg")]))
    with pytest.raises(KeyError, match="unknown spatial frame"):
        project.add_geometry_record("W", GeometryRecord("G", "point", (Vec3(0,0,0),), "m", "MISSING"))
    project.add_reference_frame(ReferenceFrame("FT", "LOCAL:FT", "EGM96", "ft"))
    with pytest.raises(ValueError, match="does not match"):
        project.add_geometry_record("W", GeometryRecord("G", "point", (Vec3(0,0,0),), "m", "FT"))
