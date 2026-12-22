import hashlib
import json
import zipfile
from dataclasses import replace

import pytest

from continuum_mcp.engineering_platform.core.solid_model import (
    SolidDocument, SolidIntegrityError, SolidSource, probe_solid_kernel,
    validate_simple_polygon_xy,
)

pytestmark = pytest.mark.skipif(not probe_solid_kernel().get("available"), reason="OpenCascade OCP is optional")


def make_document():
    doc = SolidDocument("P-SOLID", "FRAME-MM", tolerance_mm=1e-6)
    doc.register_source(SolidSource("design-source", hashlib.sha256(b"design input").hexdigest(),
                                    "application/json", "R1"))
    return doc


def test_native_kernel_is_available_and_reports_capabilities():
    report = probe_solid_kernel()
    assert report["available"] is True
    assert report["kernel"] == "OCCT"
    assert "exact_brep" in report["capabilities"]


def test_box_creates_exact_closed_brep_and_reports_analytic_properties():
    doc = make_document()
    body = doc.make_box("BOX-1", "Concrete block", 100, 200, 300,
                        origin_mm=(10, 20, 30), source_refs=("design-source",),
                        engineering_element_id="E-01")
    assert body.report.valid
    assert body.report.solids == 1
    assert body.report.volume == pytest.approx(6_000_000.0, rel=1e-10)
    assert body.report.surface_area == pytest.approx(220_000.0, rel=1e-10)
    assert body.report.bounds == pytest.approx((10, 20, 30, 110, 220, 330), abs=2e-6)
    assert doc.validate()["valid"]


def test_geometry_signature_absorbs_only_sub_tolerance_step_bounds_expansion():
    doc = make_document()
    body = doc.make_box("SIG-BOX", "Signature tolerance box", 100, 200, 300,
                        source_refs=("design-source",))
    report = body.report
    # STEP may conservatively expand OCCT's bounding box within the declared
    # linear-tolerance envelope after fuzzy Boolean operations.
    expanded = replace(report, bounds=tuple(
        value + (doc.tolerance_mm * 0.5 if index >= 3 else -doc.tolerance_mm * 0.5)
        for index, value in enumerate(report.bounds)
    ))
    assert doc._signature(expanded) == doc._signature(report)
    materially_changed = replace(report, bounds=tuple(
        value + (doc.tolerance_mm * 100 if index >= 3 else -doc.tolerance_mm * 100)
        for index, value in enumerate(report.bounds)
    ))
    assert doc._signature(materially_changed) != doc._signature(report)


def test_cylinder_has_expected_volume_and_positive_solid_topology():
    doc = make_document()
    body = doc.make_cylinder("CYL-1", "Pile", 50, 1000, source_refs=("design-source",))
    assert body.report.solids == 1
    assert body.report.volume == pytest.approx(3.141592653589793 * 50**2 * 1000, rel=1e-9)
    assert body.report.faces >= 3


def test_extruded_concave_profile_is_a_real_solid():
    doc = make_document()
    body = doc.extrude_polygon_xy("PRISM-1", "L profile",
        ((0, 0), (100, 0), (100, 30), (30, 30), (30, 100), (0, 100)),
        200, source_refs=("design-source",))
    # L-profile area = 100*30 + 30*70; volume = area * 200.
    assert body.report.volume == pytest.approx(1_020_000.0, rel=1e-8)
    assert body.report.solids == 1


@pytest.mark.parametrize("points", [
    ((0, 0), (10, 10), (0, 10), (10, 0)),  # bow-tie
    ((0, 0), (5, 0), (10, 0)),             # zero area
    ((0, 0), (10, 0), (10, 10), (0, 10), (0, 0), (10, 0)),
])
def test_invalid_or_self_intersecting_profiles_are_rejected(points):
    with pytest.raises(ValueError):
        validate_simple_polygon_xy(points)


def test_polygon_accepts_explicit_closing_point_and_normalizes_it():
    points = validate_simple_polygon_xy(((0, 0), (10, 0), (10, 10), (0, 10), (0, 0)))
    assert len(points) == 4


def test_boolean_fuse_cut_common_match_analytic_reference_volumes():
    doc = make_document()
    left = doc.make_box("A", "A", 10, 10, 10, source_refs=("design-source",))
    right = doc.make_box("B", "B", 10, 10, 10, origin_mm=(5, 0, 0), source_refs=("design-source",))
    fused = doc.boolean("FUSED", "Fuse", "fuse", "A", "B", expected_volume_mm3=1500)
    cut = doc.boolean("CUT", "Cut", "cut", "A", "B", expected_volume_mm3=500)
    common = doc.boolean("COMMON", "Common", "common", "A", "B", expected_volume_mm3=500)
    assert fused.report.volume == pytest.approx(1500, rel=1e-9)
    assert cut.report.volume == pytest.approx(500, rel=1e-9)
    assert common.report.volume == pytest.approx(500, rel=1e-9)
    assert doc.bodies["A"].report.volume == pytest.approx(1000)  # source body is immutable
    assert doc.validate()["valid"]


def test_boolean_volume_invariant_failure_is_atomic():
    doc = make_document()
    doc.make_box("A", "A", 10, 10, 10, source_refs=("design-source",))
    doc.make_box("B", "B", 10, 10, 10, origin_mm=(5, 0, 0), source_refs=("design-source",))
    before = (len(doc.bodies), len(doc.features))
    with pytest.raises(SolidIntegrityError, match="volume invariant"):
        doc.boolean("BAD", "Bad expected", "fuse", "A", "B", expected_volume_mm3=999)
    assert (len(doc.bodies), len(doc.features)) == before


def test_disjoint_common_operation_is_rejected_without_partial_body():
    doc = make_document()
    doc.make_box("A", "A", 10, 10, 10, source_refs=("design-source",))
    doc.make_box("B", "B", 10, 10, 10, origin_mm=(20, 0, 0), source_refs=("design-source",))
    with pytest.raises((SolidIntegrityError, RuntimeError)):
        doc.boolean("EMPTY", "Empty common", "common", "A", "B")
    assert "EMPTY" not in doc.bodies
    assert len(doc.features) == 2


def test_disjoint_fuse_requires_explicit_multi_solid_acceptance():
    doc = make_document()
    doc.make_box("A", "A", 10, 10, 10, source_refs=("design-source",))
    doc.make_box("B", "B", 10, 10, 10, origin_mm=(20, 0, 0), source_refs=("design-source",))
    with pytest.raises(SolidIntegrityError, match="expected one solid"):
        doc.boolean("FUSED", "Disjoint fuse", "fuse", "A", "B")
    body = doc.boolean("ASSEMBLY", "Disjoint assembly", "fuse", "A", "B", allow_multi_solid=True)
    assert body.report.solids == 2
    assert doc.validate()["valid"]


def test_unknown_sources_and_empty_source_lists_fail_closed():
    doc = make_document()
    with pytest.raises(KeyError, match="unknown solid source"):
        doc.make_box("A", "A", 1, 1, 1, source_refs=("missing",))
    with pytest.raises(ValueError, match="at least one"):
        doc.make_box("B", "B", 1, 1, 1, source_refs=())
    assert not doc.bodies


def test_non_finite_dimensions_fuzzy_tolerance_and_invalid_boolean_are_rejected():
    doc = make_document()
    with pytest.raises(ValueError):
        doc.make_box("A", "A", float("nan"), 1, 1, source_refs=("design-source",))
    doc.make_box("A", "A", 1, 1, 1, source_refs=("design-source",))
    doc.make_box("B", "B", 1, 1, 1, origin_mm=(0.5, 0, 0), source_refs=("design-source",))
    with pytest.raises(ValueError):
        doc.boolean("X", "bad", "intersect", "A", "B")
    with pytest.raises(ValueError):
        doc.boolean("X", "bad", "fuse", "A", "B", fuzzy_tolerance_mm=-1)


def test_feature_history_is_ordered_and_records_parent_inputs():
    doc = make_document()
    doc.make_box("A", "A", 1, 1, 1, source_refs=("design-source",))
    doc.make_box("B", "B", 1, 1, 1, origin_mm=(0.5, 0, 0), source_refs=("design-source",))
    doc.boolean("C", "C", "fuse", "A", "B")
    feature = doc.features[-1]
    assert feature.input_body_ids == ("A", "B")
    assert feature.output_body_id == "C"
    assert feature.source_refs == ("design-source",)
    assert doc.validate()["valid"]


def test_step_bundle_roundtrip_preserves_solid_properties_and_feature_history(tmp_path):
    doc = make_document()
    doc.make_box("WALL-01", "Wall", 200, 3000, 2800, source_refs=("design-source",),
                  engineering_element_id="E-WALL")
    doc.make_cylinder("PILE-01", "Pile", 300, 12000, origin_mm=(5000, 0, -12000),
                      source_refs=("design-source",), engineering_element_id="E-PILE")
    bundle = tmp_path / "solid-document.zip"
    write_report = doc.export_bundle(bundle)
    assert write_report["zip_integrity"] == "passed"
    loaded = SolidDocument.load_bundle(bundle)
    assert loaded.validate()["valid"]
    assert set(loaded.bodies) == set(doc.bodies)
    assert len(loaded.features) == len(doc.features)
    for body_id in doc.bodies:
        assert loaded.bodies[body_id].report.volume == pytest.approx(doc.bodies[body_id].report.volume, rel=1e-8)
        assert loaded.bodies[body_id].report.bounds == pytest.approx(doc.bodies[body_id].report.bounds, abs=2e-6)
    assert loaded.bodies["WALL-01"].engineering_element_id == "E-WALL"


def test_step_bundle_detects_payload_tampering(tmp_path):
    doc = make_document()
    doc.make_box("A", "A", 10, 10, 10, source_refs=("design-source",))
    bundle = tmp_path / "good.zip"
    doc.export_bundle(bundle)
    changed = tmp_path / "changed.zip"
    with zipfile.ZipFile(bundle, "r") as src, zipfile.ZipFile(changed, "w") as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename.endswith(".step"):
                data += b"\n/* tampered */\n"
            dst.writestr(item.filename, data)
    with pytest.raises(SolidIntegrityError, match="hash/size mismatch"):
        SolidDocument.load_bundle(changed)


def test_step_bundle_detects_manifest_tampering(tmp_path):
    doc = make_document()
    doc.make_box("A", "A", 10, 10, 10, source_refs=("design-source",))
    bundle = tmp_path / "good.zip"
    doc.export_bundle(bundle)
    changed = tmp_path / "changed.zip"
    with zipfile.ZipFile(bundle, "r") as src, zipfile.ZipFile(changed, "w") as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "manifest.json":
                manifest = json.loads(data)
                manifest["project_id"] = "TAMPERED"
                data = json.dumps(manifest).encode()
            dst.writestr(item.filename, data)
    with pytest.raises(SolidIntegrityError, match="manifest digest mismatch"):
        SolidDocument.load_bundle(changed)


def test_step_bundle_rejects_path_traversal(tmp_path):
    doc = make_document()
    doc.make_box("A", "A", 10, 10, 10, source_refs=("design-source",))
    bundle = tmp_path / "good.zip"
    doc.export_bundle(bundle)
    changed = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(bundle, "r") as src, zipfile.ZipFile(changed, "w") as dst:
        for item in src.infolist():
            dst.writestr(item.filename, src.read(item.filename))
        dst.writestr("../outside.txt", b"no")
    with pytest.raises(SolidIntegrityError, match="unsafe archive path"):
        SolidDocument.load_bundle(changed)


def test_step_bundle_rejects_missing_manifest_or_wrong_schema(tmp_path):
    empty = tmp_path / "empty.zip"
    with zipfile.ZipFile(empty, "w") as archive:
        archive.writestr("readme.txt", "no manifest")
    with pytest.raises(SolidIntegrityError, match="unexpected archive entry"):
        SolidDocument.load_bundle(empty)


def test_document_rejects_non_mm_unit_to_prevent_silent_coordinate_scaling():
    from continuum_mcp.engineering_platform.adapters.opencascade import OpenCascadeAdapter
    with pytest.raises(ValueError):
        OpenCascadeAdapter(linear_unit="m")
    doc = SolidDocument("P", "FRAME-MM")
    assert doc.linear_unit == "mm"


def test_sphere_creation_matches_analytic_volume():
    doc = make_document()
    body = doc.make_sphere("SPHERE-1", "Bearing", 25, center_mm=(10, 20, 30),
                           source_refs=("design-source",))
    assert body.report.volume == pytest.approx(4.0 / 3.0 * 3.141592653589793 * 25**3, rel=1e-9)
    assert body.report.solids == 1


def test_rigid_transform_preserves_volume_and_records_new_feature():
    doc = make_document()
    source = doc.make_box("A", "Source", 10, 20, 30, source_refs=("design-source",))
    transformed = doc.transform_rigid("A", "A-ROTATED", "Rotated",
        matrix=((0, -1, 0), (1, 0, 0), (0, 0, 1)),
        translation_mm=(100, 200, 300))
    assert transformed.report.volume == pytest.approx(source.report.volume, rel=1e-12)
    assert transformed.report.bounds == pytest.approx((80, 200, 300, 100, 210, 330), abs=2e-6)
    assert transformed.feature_id != source.feature_id
    assert doc.validate()["valid"]


def test_rigid_transform_rejects_scale_shear_and_reflection():
    doc = make_document()
    doc.make_box("A", "Source", 10, 10, 10, source_refs=("design-source",))
    with pytest.raises(ValueError, match="orthonormal"):
        doc.transform_rigid("A", "SCALED", "Scaled", matrix=((2,0,0),(0,1,0),(0,0,1)))
    with pytest.raises(ValueError, match="determinant"):
        doc.transform_rigid("A", "MIRRORED", "Mirrored", matrix=((-1,0,0),(0,1,0),(0,0,1)))
    assert "SCALED" not in doc.bodies and "MIRRORED" not in doc.bodies


def test_step_import_requires_source_digest_match(tmp_path):
    from continuum_mcp.engineering_platform.adapters.opencascade import OpenCascadeAdapter
    adapter = OpenCascadeAdapter()
    step = tmp_path / "input.step"
    adapter.write_step(adapter.make_box(10, 10, 10), step)
    content = step.read_bytes()
    bad = SolidDocument("P-SOLID", "FRAME-MM")
    bad.register_source(SolidSource("wrong-source", hashlib.sha256(b"different").hexdigest()))
    with pytest.raises(SolidIntegrityError, match="not represented"):
        bad.import_step("IMPORTED", "Imported", step, source_refs=("wrong-source",))
    good = SolidDocument("P-SOLID", "FRAME-MM")
    good.register_source(SolidSource("step-source", hashlib.sha256(content).hexdigest(), "model/step"))
    body = good.import_step("IMPORTED", "Imported", step, source_refs=("step-source",))
    assert body.report.volume == pytest.approx(1000, rel=1e-9)
    assert good.validate()["valid"]


def test_step_bundle_names_are_collision_resistant_for_sanitized_ids(tmp_path):
    doc = make_document()
    doc.make_box("A/B", "Slash ID", 10, 10, 10, source_refs=("design-source",))
    doc.make_box("A_B", "Underscore ID", 20, 10, 10, source_refs=("design-source",))
    bundle = tmp_path / "collision-safe.zip"
    doc.export_bundle(bundle)
    with zipfile.ZipFile(bundle) as archive:
        body_paths = [name for name in archive.namelist() if name.startswith("bodies/")]
    assert len(body_paths) == 2
    assert len(set(body_paths)) == 2
    loaded = SolidDocument.load_bundle(bundle)
    assert set(loaded.bodies) == {"A/B", "A_B"}


def test_unified_project_bridge_requires_matching_frame_units_and_sources():
    from continuum_mcp.engineering_platform.core.foundation import FoundationProject, GeometryRecord, UnitContext
    from continuum_mcp.engineering_platform.core.project import Site
    from continuum_mcp.engineering_platform.core.coordinates import ReferenceFrame
    from continuum_mcp.engineering_platform.core.provenance import SourceArtifact
    from continuum_mcp.engineering_platform.core.contracts import Evidence, Discipline, EngineeringElement
    from continuum_mcp.engineering_platform.core.bim_domain import BIMModel, BIMElement, ElementTypeDefinition, SpatialContainer, SpatialKind
    from continuum_mcp.engineering_platform.core.unified_project import UnifiedEngineeringProject
    from continuum_mcp.engineering_platform.core.geometry_kernel import Vec3

    source_digest = hashlib.sha256(b"design input").hexdigest()
    foundation = FoundationProject("P-SOLID", "Solid Project", UnitContext.declared("mm"))
    foundation.add_site(Site("SITE", "Site", ReferenceFrame("FRAME-MM", "LOCAL", "LOCAL", "mm")))
    foundation.add_source(SourceArtifact("design-source", "design.json", "application/json", source_digest))
    foundation.add_element(EngineeringElement("E-01", Discipline.ARCHITECTURE, "Wall", None,
                                               evidence=[Evidence("design-source", "design input")]))
    foundation.add_geometry_record("E-01", GeometryRecord("geom-E-01", "polyline",
        (Vec3(0, 0, 0), Vec3(100, 0, 0)), "mm", "FRAME-MM"))

    bim = BIMModel("P-SOLID", units="mm", horizontal_crs="LOCAL", vertical_datum="LOCAL")
    bim.register_source("design-source")
    bim.register_geometry("geom-E-01")
    bim.register_reference_frame("FRAME-MM")
    bim.add_type(ElementTypeDefinition("TYPE-WALL", "Wall", "IfcWall", "architecture"))
    bim.add_spatial_container(SpatialContainer("SITE", "Site", SpatialKind.SITE))
    bim.add_element(BIMElement("BIM-WALL", "TYPE-WALL", "Wall", source_refs=("design-source",),
                               geometry_ref="geom-E-01"))
    unified = UnifiedEngineeringProject(foundation, bim)
    unified.bind_element("BIM-WALL", "E-01")

    doc = SolidDocument("P-SOLID", "FRAME-MM")
    doc.register_source(SolidSource("design-source", source_digest, "application/json"))
    doc.make_box("BODY-WALL", "Wall solid", 100, 200, 300,
                 source_refs=("design-source",), engineering_element_id="E-01")
    doc.bind_bim_element("BODY-WALL", "BIM-WALL", unified)
    report = doc.validate_against_unified_project(unified, require_element_bindings=True)
    assert report["valid"], report["issues"]


def test_unified_project_bridge_rejects_unit_and_missing_provenance():
    from continuum_mcp.engineering_platform.core.foundation import FoundationProject, UnitContext
    from continuum_mcp.engineering_platform.core.project import Site
    from continuum_mcp.engineering_platform.core.coordinates import ReferenceFrame
    from continuum_mcp.engineering_platform.core.bim_domain import BIMModel
    from continuum_mcp.engineering_platform.core.unified_project import UnifiedEngineeringProject
    foundation = FoundationProject("P", "P", UnitContext.declared("m"))
    foundation.add_site(Site("S", "S", ReferenceFrame("F", "LOCAL", "LOCAL", "m")))
    bim = BIMModel("P", units="m", horizontal_crs="LOCAL", vertical_datum="LOCAL")
    unified = UnifiedEngineeringProject(foundation, bim)
    doc = SolidDocument("P", "F")
    doc.register_source(SolidSource("source", hashlib.sha256(b"x").hexdigest()))
    doc.make_box("B", "Body", 1, 1, 1, source_refs=("source",))
    codes = {issue["code"] for issue in doc.validate_against_unified_project(unified)["issues"]}
    assert "SOLID_FRAME_UNIT_MISMATCH" in codes
    assert "SOLID_SOURCE_NOT_IN_FOUNDATION" in codes


def test_solid_body_binding_to_bim_element_is_explicit_and_persisted(tmp_path):
    # Reuse the complete, source-backed unified-project fixture built inline above.
    from continuum_mcp.engineering_platform.core.foundation import FoundationProject, GeometryRecord, UnitContext
    from continuum_mcp.engineering_platform.core.project import Site
    from continuum_mcp.engineering_platform.core.coordinates import ReferenceFrame
    from continuum_mcp.engineering_platform.core.provenance import SourceArtifact
    from continuum_mcp.engineering_platform.core.contracts import Evidence, Discipline, EngineeringElement
    from continuum_mcp.engineering_platform.core.bim_domain import BIMModel, BIMElement, ElementTypeDefinition, SpatialContainer, SpatialKind
    from continuum_mcp.engineering_platform.core.unified_project import UnifiedEngineeringProject
    from continuum_mcp.engineering_platform.core.geometry_kernel import Vec3

    digest = hashlib.sha256(b"binding source").hexdigest()
    foundation = FoundationProject("P-BIND", "Binding", UnitContext.declared("mm"))
    foundation.add_site(Site("SITE", "Site", ReferenceFrame("FRAME", "LOCAL", "LOCAL", "mm")))
    foundation.add_source(SourceArtifact("SRC", "input.json", "application/json", digest))
    foundation.add_element(EngineeringElement("E1", Discipline.ARCHITECTURE, "wall", None,
                                               evidence=[Evidence("SRC", "json")]))
    foundation.add_geometry_record("E1", GeometryRecord("G1", "polyline", (Vec3(0, 0, 0), Vec3(10, 0, 0)), "mm", "FRAME"))
    bim = BIMModel("P-BIND", units="mm", horizontal_crs="LOCAL", vertical_datum="LOCAL")
    bim.register_source("SRC"); bim.register_geometry("G1"); bim.register_reference_frame("FRAME")
    bim.add_type(ElementTypeDefinition("T1", "Wall", "IfcWall", "architecture"))
    bim.add_spatial_container(SpatialContainer("SITE", "Site", SpatialKind.SITE))
    bim.add_element(BIMElement("B1", "T1", "Wall", source_refs=("SRC",), geometry_ref="G1"))
    unified = UnifiedEngineeringProject(foundation, bim)
    unified.bind_element("B1", "E1")
    doc = SolidDocument("P-BIND", "FRAME")
    doc.register_source(SolidSource("SRC", digest, "application/json"))
    doc.make_box("SOLID-1", "Wall", 10, 10, 10, source_refs=("SRC",), engineering_element_id="E1")
    doc.bind_bim_element("SOLID-1", "B1", unified)
    assert doc.validate_against_unified_project(unified, require_element_bindings=True)["valid"]
    bundle = tmp_path / "bound.zip"
    doc.export_bundle(bundle)
    restored = SolidDocument.load_bundle(bundle)
    assert restored.bodies["SOLID-1"].bim_element_ids == ("B1",)


def test_solid_bim_binding_rejects_unmapped_or_geometryless_bim_element():
    from types import SimpleNamespace
    doc = make_document()
    doc.make_box("BODY", "Body", 1, 1, 1, source_refs=("design-source",), engineering_element_id="E")
    bim = SimpleNamespace(elements={"BIM": SimpleNamespace(geometry_ref=None)}, geometry_refs=set())
    foundation = SimpleNamespace(sources={"design-source": object()})
    unified = SimpleNamespace(id=doc.project_id, bim=bim, foundation=foundation, element_bindings={"BIM": "E"})
    with pytest.raises(ValueError, match="no explicit geometry reference"):
        doc.bind_bim_element("BODY", "BIM", unified)


def test_unified_project_bridge_detects_source_digest_mismatch():
    from continuum_mcp.engineering_platform.core.foundation import FoundationProject, UnitContext
    from continuum_mcp.engineering_platform.core.project import Site
    from continuum_mcp.engineering_platform.core.coordinates import ReferenceFrame
    from continuum_mcp.engineering_platform.core.provenance import SourceArtifact
    from continuum_mcp.engineering_platform.core.bim_domain import BIMModel
    from continuum_mcp.engineering_platform.core.unified_project import UnifiedEngineeringProject
    foundation = FoundationProject("P", "P", UnitContext.declared("mm"))
    foundation.add_site(Site("S", "S", ReferenceFrame("F", "LOCAL", "LOCAL", "mm")))
    foundation.add_source(SourceArtifact("SRC", "input.json", "application/json", hashlib.sha256(b"expected").hexdigest()))
    bim = BIMModel("P", units="mm", horizontal_crs="LOCAL", vertical_datum="LOCAL")
    unified = UnifiedEngineeringProject(foundation, bim)
    doc = SolidDocument("P", "F")
    doc.register_source(SolidSource("SRC", hashlib.sha256(b"different").hexdigest()))
    doc.make_box("B", "Body", 1, 1, 1, source_refs=("SRC",))
    codes = {issue["code"] for issue in doc.validate_against_unified_project(unified)["issues"]}
    assert "SOLID_SOURCE_DIGEST_MISMATCH" in codes


def test_empty_solid_document_is_not_accepted_as_valid_geometry():
    doc = make_document()
    report = doc.validate()
    assert report["valid"] is False
    assert "EMPTY_SOLID_DOCUMENT" in {issue["code"] for issue in report["issues"]}
    with pytest.raises(SolidIntegrityError):
        doc.digest()


def test_explicit_healing_creates_new_body_and_preserves_original():
    doc = make_document()
    original = doc.make_box("A", "Original", 10, 10, 10, source_refs=("design-source",))
    healed = doc.heal("A", output_body_id="A-HEALED", name="Healed copy")
    assert healed.report.valid
    assert healed.report.volume == pytest.approx(original.report.volume)
    assert doc.bodies["A"].report.volume == pytest.approx(1000)
    assert doc.features[-1].operation == "heal"
    assert doc.validate()["valid"]


def test_solid_manifest_schema_accepts_exported_document(tmp_path):
    import jsonschema
    from pathlib import Path
    schema_path = Path(__file__).resolve().parents[3] / "schemas" / "continuum-solid-document-v1.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    doc = make_document()
    doc.make_box("A", "Box", 10, 20, 30, source_refs=("design-source",))
    bundle = tmp_path / "schema.zip"
    doc.export_bundle(bundle)
    with zipfile.ZipFile(bundle) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    jsonschema.Draft202012Validator(schema).validate(manifest)


def test_bundle_load_enforces_uncompressed_size_limit(tmp_path):
    doc = make_document()
    doc.make_box("A", "Box", 10, 10, 10, source_refs=("design-source",))
    bundle = tmp_path / "size.zip"
    doc.export_bundle(bundle)
    with pytest.raises(SolidIntegrityError, match="uncompressed size limit"):
        SolidDocument.load_bundle(bundle, max_total_uncompressed_bytes=100)


def test_direct_opencascade_adapter_rejects_self_intersecting_profile():
    from continuum_mcp.engineering_platform.adapters.opencascade import OpenCascadeAdapter
    adapter = OpenCascadeAdapter()
    with pytest.raises(ValueError, match="self-intersection"):
        adapter.make_prism_from_polygon_xy(((0, 0), (10, 10), (0, 10), (10, 0)), height=10)


def test_unified_project_validation_issues_are_propagated_to_solid_bridge():
    from continuum_mcp.engineering_platform.core.foundation import FoundationProject, UnitContext
    from continuum_mcp.engineering_platform.core.project import Site
    from continuum_mcp.engineering_platform.core.coordinates import ReferenceFrame
    from continuum_mcp.engineering_platform.core.bim_domain import BIMModel
    from continuum_mcp.engineering_platform.core.unified_project import UnifiedEngineeringProject
    foundation = FoundationProject("P", "P", UnitContext.declared("mm"))
    foundation.add_site(Site("S", "S", ReferenceFrame("F", "LOCAL", "LOCAL", "mm")))
    bim = BIMModel("P", units="ft", horizontal_crs="LOCAL", vertical_datum="LOCAL")
    unified = UnifiedEngineeringProject(foundation, bim)
    doc = SolidDocument("P", "F")
    doc.register_source(SolidSource("S", hashlib.sha256(b"x").hexdigest()))
    doc.make_box("B", "Body", 1, 1, 1, source_refs=("S",))
    codes = {issue["code"] for issue in doc.validate_against_unified_project(unified)["issues"]}
    assert "UNIFIED_PROJECT_LENGTH_UNIT_MISMATCH" in codes or "UNIFIED_PROJECT_LENGTH_UNIT_INVALID" in codes


def test_dxf_wall_reconstruction_can_be_registered_as_native_solid_feature():
    pytest.importorskip("shapely")
    from types import SimpleNamespace
    from continuum_mcp.engineering_platform import LayerSemanticRule, reconstruct_wall_solid, record_wall_solid_in_document
    feature = SimpleNamespace(
        semantic_kind="wall_centerline", source_layer="A-WALL", source_entity_type="LWPOLYLINE",
        source_geometry={"vertices": ((0, 0, 0, 0, 0), (1000, 0, 0, 0, 0)),
                         "elevation": 0.0, "extrusion": (0.0, 0.0, 1.0)},
        source_units_code=4, feature_id="cad:WALL-01", source_path="plan.dxf",
        source_handle="WALL-01", properties={"FireRating": "60 min"}, ifc_class="IfcWall")
    rule = LayerSemanticRule("A-WALL", "wall_centerline", "IfcWall", ("LWPOLYLINE",),
                             {}, wall_thickness=200, wall_height=3000, linear_unit="mm")
    result = reconstruct_wall_solid(feature, rule)
    doc = SolidDocument("P-CAD", "CAD-MM")
    doc.register_source(SolidSource("source-dxf", hashlib.sha256(b"plan.dxf").hexdigest(), "image/vnd.dxf"))
    body = record_wall_solid_in_document(result, doc, body_id="BODY-WALL-01",
        source_refs=("source-dxf",), engineering_element_id="E-WALL-01")
    assert body.report.volume == pytest.approx(600_000_000.0, rel=1e-8)
    assert doc.features[-1].operation == "dxf_wall_solid_reconstruction"
    assert doc.features[-1].parameters["cad_feature_id"] == "cad:WALL-01"
    assert doc.validate()["valid"]
