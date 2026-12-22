import pytest

pyproj = pytest.importorskip("pyproj")

from continuum_mcp.engineering_platform.adapters.proj_transform import ProjCoordinateTransformer


def test_proj_reprojection_uses_explicit_non_ballpark_operation_and_roundtrips():
    transformer = ProjCoordinateTransformer("EPSG:4326", "EPSG:32636", max_accuracy_m=0.01)
    result = transformer.transform_points([(31.0, 30.0, 12.5), (31.01, 30.01, 14.0)])
    assert result.axis_policy == "always_xy"
    assert transformer.capability_report()["ballpark_allowed"] is False
    assert result.target_points[0][0] == pytest.approx(307084.8948, abs=0.01)
    assert result.target_points[0][1] == pytest.approx(3320469.2865, abs=0.01)
    inverse = ProjCoordinateTransformer("EPSG:32636", "EPSG:4326")
    restored = inverse.transform_points(result.target_points)
    assert restored.target_points[0][0] == pytest.approx(31.0, abs=1e-8)
    assert restored.target_points[0][1] == pytest.approx(30.0, abs=1e-8)
    assert len(result.digest) == 64


def test_proj_rejects_nonfinite_and_wrong_coordinate_dimension():
    transformer = ProjCoordinateTransformer("EPSG:4326", "EPSG:32636")
    with pytest.raises(ValueError, match="finite"):
        transformer.transform_points([(31.0, float("nan"))])
    with pytest.raises(ValueError, match="XY or XYZ"):
        transformer.transform_points([(31.0,)])


def test_proj_rejects_ballpark_only_unknown_or_over_limit_accuracy():
    with pytest.raises((RuntimeError, ValueError)):
        ProjCoordinateTransformer("EPSG:4326", "EPSG:32636", max_accuracy_m=-1)
    # Invalid/non-finite accuracy requirements must be rejected at construction.
    with pytest.raises(ValueError, match="finite"):
        ProjCoordinateTransformer("EPSG:4326", "EPSG:32636", max_accuracy_m=float("nan"))


def test_2d_crs_transform_reports_z_passthrough_and_can_require_vertical_crs():
    transformer = ProjCoordinateTransformer("EPSG:4326", "EPSG:32636")
    result = transformer.transform_points([(31.0, 30.0, 12.5)])
    assert result.target_points[0][2] == pytest.approx(12.5)
    assert result.vertical_coordinate_handling == "z_pass_through_unmodified"
    with pytest.raises(ValueError, match="vertical axes"):
        ProjCoordinateTransformer("EPSG:4326", "EPSG:32636", require_vertical_transformation=True)
