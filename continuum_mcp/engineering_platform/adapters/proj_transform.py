"""Auditable CRS transformations through PROJ/pyproj without affine approximations.

The transformation is explicitly selected with ballpark operations disabled. Missing
mandatory grids or a missing best operation fail closed instead of silently degrading.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from typing import Iterable, Sequence


def _finite(value, label: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{label} must be finite")
    return result


@dataclass(frozen=True)
class ProjTransformResult:
    source_crs: str
    target_crs: str
    operation_name: str
    operation_definition: str
    accuracy_m: float | None
    axis_policy: str
    source_points: tuple[tuple[float, ...], ...]
    target_points: tuple[tuple[float, ...], ...]
    coordinate_epoch: float | None
    vertical_coordinate_handling: str
    digest: str


class ProjCoordinateTransformer:
    """Transform coordinates using a non-ballpark operation selected by PROJ."""

    def __init__(self, source_crs: str, target_crs: str, *, max_accuracy_m: float | None = None,
                 require_vertical_transformation: bool = False):
        if not isinstance(source_crs, str) or not source_crs.strip():
            raise ValueError("source_crs is required")
        if not isinstance(target_crs, str) or not target_crs.strip():
            raise ValueError("target_crs is required")
        self.source_crs = source_crs.strip()
        self.target_crs = target_crs.strip()
        self.max_accuracy_m = None if max_accuracy_m is None else _finite(max_accuracy_m, "maximum accuracy")
        if self.max_accuracy_m is not None and self.max_accuracy_m < 0:
            raise ValueError("maximum accuracy must be non-negative")
        try:
            import pyproj
            from pyproj import CRS
            from pyproj.transformer import TransformerGroup
        except ImportError as exc:
            raise RuntimeError("CRS transformation requires optional dependency pyproj") from exc
        self.pyproj_version = str(pyproj.__version__)
        self.proj_version = str(pyproj.proj_version_str)
        self.source = CRS.from_user_input(self.source_crs)
        self.target = CRS.from_user_input(self.target_crs)
        self.source_has_vertical = (len(self.source.axis_info) >= 3 and
            any(str(axis.direction).lower() in {"up", "down"} for axis in self.source.axis_info))
        self.target_has_vertical = (len(self.target.axis_info) >= 3 and
            any(str(axis.direction).lower() in {"up", "down"} for axis in self.target.axis_info))
        self.vertical_transform_capable = self.source_has_vertical and self.target_has_vertical
        self.require_vertical_transformation = bool(require_vertical_transformation)
        if self.require_vertical_transformation and not self.vertical_transform_capable:
            raise ValueError("vertical transformation requires source and target CRS with explicit vertical axes")
        group = TransformerGroup(self.source, self.target, always_xy=True, allow_ballpark=False)
        if not group.transformers:
            missing = [getattr(op, "name", str(op)) for op in group.unavailable_operations]
            raise RuntimeError(f"no non-ballpark coordinate operation is available; unavailable={missing}")
        if not group.best_available:
            missing = [getattr(op, "name", str(op)) for op in group.unavailable_operations]
            raise RuntimeError(f"best coordinate operation requires unavailable resources; refusing fallback: {missing}")
        self.transformer = group.transformers[0]
        accuracy = float(self.transformer.accuracy)
        self.accuracy_m = None if accuracy < 0 else accuracy
        if self.max_accuracy_m is not None:
            if self.accuracy_m is None:
                raise RuntimeError("selected coordinate operation has unknown stated accuracy")
            if self.accuracy_m > self.max_accuracy_m:
                raise RuntimeError(
                    f"coordinate operation accuracy {self.accuracy_m} m exceeds limit {self.max_accuracy_m} m"
                )
        self.operation_name = str(self.transformer.description or self.transformer.name or "unnamed PROJ operation")
        self.operation_definition = str(self.transformer.definition or "")

    def transform_points(self, points: Iterable[Sequence[float]], *, coordinate_epoch: float | None = None) -> ProjTransformResult:
        source_points = []
        target_points = []
        epoch = None if coordinate_epoch is None else _finite(coordinate_epoch, "coordinate epoch")
        is_dynamic = bool(getattr(self.source, "is_dynamic", False) or getattr(self.target, "is_dynamic", False))
        if is_dynamic and epoch is None:
            raise ValueError("dynamic CRS transformation requires an explicit coordinate_epoch")
        for index, point in enumerate(points):
            values = tuple(_finite(v, f"point[{index}] coordinate") for v in point)
            if len(values) not in {2, 3}:
                raise ValueError(f"point[{index}] must contain XY or XYZ coordinates")
            if len(values) == 2:
                x, y = self.transformer.transform(values[0], values[1], errcheck=True)
                output = (float(x), float(y))
            else:
                if not self.vertical_transform_capable:
                    # A 2D CRS operation does not change the vertical datum.
                    # Transform XY only and explicitly pass Z through unchanged.
                    x, y = self.transformer.transform(values[0], values[1], errcheck=True)
                    z = values[2]
                elif epoch is None:
                    x, y, z = self.transformer.transform(values[0], values[1], values[2], errcheck=True)
                else:
                    x, y, z, _ = self.transformer.transform(values[0], values[1], values[2], tt=epoch, errcheck=True)
                output = (float(x), float(y), float(z))
            if not all(math.isfinite(v) for v in output):
                raise RuntimeError(f"PROJ returned non-finite coordinates for point {index}")
            source_points.append(values)
            target_points.append(output)
        has_xyz_input = any(len(point) == 3 for point in source_points)
        if not has_xyz_input:
            vertical_handling = "no_vertical_coordinate_supplied"
        elif self.vertical_transform_capable:
            vertical_handling = "transformed_in_declared_vertical_crs"
        else:
            vertical_handling = "z_pass_through_unmodified"
        payload = {
            "source_crs": self.source.to_wkt(), "target_crs": self.target.to_wkt(),
            "operation": self.operation_name, "definition": self.operation_definition,
            "accuracy_m": self.accuracy_m, "axis_policy": "always_xy", "coordinate_epoch": epoch,
            "vertical_coordinate_handling": vertical_handling,
            "source_points": source_points, "target_points": target_points,
            "pyproj_version": self.pyproj_version, "proj_version": self.proj_version,
        }
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"),
                                                ensure_ascii=False, allow_nan=False).encode()).hexdigest()
        return ProjTransformResult(self.source.to_string(), self.target.to_string(), self.operation_name,
            self.operation_definition, self.accuracy_m, "always_xy", tuple(source_points), tuple(target_points),
            epoch, vertical_handling, digest)

    def capability_report(self) -> dict:
        return {
            "available": True,
            "source_crs": self.source.to_string(),
            "target_crs": self.target.to_string(),
            "operation": self.operation_name,
            "accuracy_m": self.accuracy_m,
            "ballpark_allowed": False,
            "best_operation_available": True,
            "axis_policy": "always_xy",
            "source_has_vertical_axis": self.source_has_vertical,
            "target_has_vertical_axis": self.target_has_vertical,
            "vertical_transform_capable": self.vertical_transform_capable,
            "require_vertical_transformation": self.require_vertical_transformation,
            "pyproj_version": self.pyproj_version,
            "proj_version": self.proj_version,
        }
