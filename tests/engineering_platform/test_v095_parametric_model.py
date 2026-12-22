import hashlib
import pytest

from continuum_mcp.engineering_platform.core.parametric_model import (
    SketchPoint, SketchSegment, SketchConstraint, ParametricSketch,
    ParametricFeature, ParametricDocument,
)
from continuum_mcp.engineering_platform.core.solid_model import SolidSource


def _source():
    return SolidSource("design-source", hashlib.sha256(b"design input").hexdigest(), "application/json", "r1")


def _rectangle_sketch():
    return ParametricSketch(
        "floor-outline",
        (SketchPoint("p0", 0, 0), SketchPoint("p1", 100, 3),
         SketchPoint("p2", 103, 50), SketchPoint("p3", -2, 52)),
        (SketchSegment("s0", "p0", "p1"), SketchSegment("s1", "p1", "p2"),
         SketchSegment("s2", "p2", "p3"), SketchSegment("s3", "p3", "p0")),
        (SketchConstraint("c0", "fixed", ("p0",), target_xy_mm=(0, 0)),
         SketchConstraint("c1", "horizontal", ("s0",)),
         SketchConstraint("c2", "vertical", ("s1",)),
         SketchConstraint("c3", "horizontal", ("s2",)),
         SketchConstraint("c4", "vertical", ("s3",)),
         SketchConstraint("c5", "distance", ("p0", "p1"), value=100),
         SketchConstraint("c6", "distance", ("p1", "p2"), value=50)),
    )


def test_sketch_constraints_solve_rectangle_and_report_dof():
    report = _rectangle_sketch().solve()
    assert report.solved
    assert report.status == "fully_constrained"
    assert report.degrees_of_freedom == 0
    assert report.max_residual < 1e-7
    assert report.points_mm["p2"] == pytest.approx((100, 50), abs=1e-6)


def test_inconsistent_sketch_constraints_fail_closed():
    sketch = ParametricSketch("bad", (SketchPoint("a", 0, 0), SketchPoint("b", 10, 0)), (),
        (SketchConstraint("fa", "fixed", ("a",), target_xy_mm=(0,0)),
         SketchConstraint("fb", "fixed", ("b",), target_xy_mm=(0,0)),
         SketchConstraint("d", "distance", ("a", "b"), value=10)))
    report = sketch.solve()
    assert not report.solved
    assert report.status == "inconsistent_or_not_converged"


def test_feature_regeneration_updates_solid_volume_transactionally():
    model = ParametricDocument("project", "local-mm")
    model.register_source(_source())
    model.add_sketch(_rectangle_sketch())
    model.add_feature(ParametricFeature("floor", "extrude_profile", "floor-body", "Floor",
        {"profile_point_ids": ["p0", "p1", "p2", "p3"], "height_mm": 10},
        source_refs=("design-source",), sketch_id="floor-outline"))
    first_doc, first = model.recompute()
    assert first_doc.bodies["floor-body"].report.volume == pytest.approx(50000, rel=1e-7)
    assert first.sketch_reports["floor-outline"].status == "fully_constrained"
    model.update_feature_parameters("floor", {"height_mm": 20})
    second_doc, second = model.recompute()
    assert second_doc.bodies["floor-body"].report.volume == pytest.approx(100000, rel=1e-7)
    assert second.model_digest != first.model_digest
    prior = model.current_document
    model.update_feature_parameters("floor", {"height_mm": -1})
    with pytest.raises((ValueError, RuntimeError)):
        model.recompute()
    assert model.current_document is prior


def test_boolean_feature_graph_rebuilds_in_dependency_order():
    model = ParametricDocument("project", "local-mm")
    model.register_source(_source())
    model.add_feature(ParametricFeature("wall", "box", "wall-body", "Wall",
        {"dx_mm": 5000, "dy_mm": 200, "dz_mm": 3000}, source_refs=("design-source",)))
    model.add_feature(ParametricFeature("door-void", "box", "door-tool", "Door opening tool",
        {"dx_mm": 900, "dy_mm": 220, "dz_mm": 2100, "origin_mm": [1000,-10,0]},
        source_refs=("design-source",)))
    model.add_feature(ParametricFeature("wall-opened", "boolean_cut", "wall-opened-body", "Wall with door",
        {"fuzzy_tolerance_mm": 1e-7}, input_feature_ids=("wall", "door-void")))
    document, report = model.recompute()
    assert report.feature_order == ("door-void", "wall", "wall-opened")
    assert document.bodies["wall-opened-body"].report.volume == pytest.approx(2.622e9, rel=1e-7)


def test_feature_rejects_missing_dependencies_and_sources():
    model = ParametricDocument("project", "local-mm")
    with pytest.raises(KeyError):
        model.add_feature(ParametricFeature("cut", "boolean_cut", "out", "cut", {}, input_feature_ids=("a", "b")))
    with pytest.raises(KeyError):
        model.add_feature(ParametricFeature("box", "box", "b", "box", {"dx_mm":1,"dy_mm":1,"dz_mm":1}, source_refs=("missing",)))


def test_manifest_is_explicit_about_units_and_provenance():
    model = ParametricDocument("p", "frame")
    model.register_source(_source())
    model.add_feature(ParametricFeature("box", "box", "b", "Box",
        {"dx_mm":1,"dy_mm":2,"dz_mm":3}, source_refs=("design-source",)))
    manifest = model.manifest()
    assert manifest["linear_unit"] == "mm"
    assert manifest["sources"][0]["sha256"] == _source().sha256


def test_parametric_manifest_roundtrip_rebuilds_same_digest():
    model = ParametricDocument("project", "local-mm")
    model.register_source(_source())
    model.add_sketch(_rectangle_sketch())
    model.add_feature(ParametricFeature("floor", "extrude_profile", "floor-body", "Floor",
        {"profile_point_ids": ["p0", "p1", "p2", "p3"], "height_mm": 10},
        source_refs=("design-source",), sketch_id="floor-outline"))
    _, first = model.recompute()
    restored = ParametricDocument.from_manifest(model.manifest())
    _, second = restored.recompute()
    assert second.model_digest == first.model_digest
    assert second.volumes_mm3 == first.volumes_mm3


def test_profile_must_have_an_authored_segment_for_every_boundary_edge():
    base = _rectangle_sketch()
    open_sketch = ParametricSketch("open-profile", base.points, base.segments[:-1],
        (SketchConstraint("c0", "fixed", ("p0",), target_xy_mm=(0, 0)),
         SketchConstraint("c1", "horizontal", ("s0",)),
         SketchConstraint("c2", "vertical", ("s1",)),
         SketchConstraint("c3", "horizontal", ("s2",)),
         SketchConstraint("c4", "fixed", ("p3",), target_xy_mm=(0, 50)),
         SketchConstraint("c5", "distance", ("p0", "p1"), value=100),
         SketchConstraint("c6", "distance", ("p1", "p2"), value=50)))
    model = ParametricDocument("project", "local-mm")
    model.register_source(_source())
    model.add_sketch(open_sketch)
    model.add_feature(ParametricFeature("floor", "extrude_profile", "floor-body", "Floor",
        {"profile_point_ids": ["p0", "p1", "p2", "p3"], "height_mm": 10},
        source_refs=("design-source",), sketch_id="open-profile"))
    with pytest.raises(ValueError, match="authored segment"):
        model.recompute()
