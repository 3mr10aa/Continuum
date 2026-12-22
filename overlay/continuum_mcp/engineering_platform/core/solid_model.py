"""Phase 4: native BREP solid modeling and auditable geometry bundles.

This module deliberately delegates geometric construction and Boolean topology to
OpenCascade (OCCT). It does not substitute triangle meshes for exact BREP solids.
The current adapter contract is millimetres; project coordinates in other units
must be explicitly converted before a SolidDocument is created.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
import zipfile
from typing import Any, Mapping, Sequence

from ..adapters.opencascade import OpenCascadeAdapter, ShapeReport


class SolidModelError(RuntimeError):
    """A native solid operation or solid package failed its contract."""


class SolidIntegrityError(SolidModelError):
    """A BREP, its metadata, or its package integrity check failed."""


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object key: {key}")
        result[key] = value
    return result


def _require_text(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value.strip()


def _finite(value: float, label: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{label} must be finite")
    return result


def _positive(value: float, label: str) -> float:
    result = _finite(value, label)
    if result <= 0:
        raise ValueError(f"{label} must be greater than zero")
    return result


def _unique_texts(values: Sequence[str], label: str) -> tuple[str, ...]:
    result = tuple(_require_text(v, label) for v in values)
    if len(result) != len(set(result)):
        raise ValueError(f"{label} contains duplicates")
    return result


def _segment_intersection(a, b, c, d, tolerance: float) -> bool:
    """Inclusive 2D segment intersection used to reject self-crossing profiles."""
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    def on_segment(p, q, r):
        return (min(p[0], r[0]) - tolerance <= q[0] <= max(p[0], r[0]) + tolerance and
                min(p[1], r[1]) - tolerance <= q[1] <= max(p[1], r[1]) + tolerance)

    o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
    scale = max(math.dist(a, b), math.dist(c, d), 1.0)
    orient_tolerance = tolerance * scale
    if ((o1 > orient_tolerance and o2 < -orient_tolerance) or
        (o1 < -orient_tolerance and o2 > orient_tolerance)) and \
       ((o3 > orient_tolerance and o4 < -orient_tolerance) or
        (o3 < -orient_tolerance and o4 > orient_tolerance)):
        return True
    return ((abs(o1) <= orient_tolerance and on_segment(a, c, b)) or
            (abs(o2) <= orient_tolerance and on_segment(a, d, b)) or
            (abs(o3) <= orient_tolerance and on_segment(c, a, d)) or
            (abs(o4) <= orient_tolerance and on_segment(c, b, d)))


def validate_simple_polygon_xy(points: Sequence[Sequence[float]], *, tolerance: float = 1e-9) -> tuple[tuple[float, float], ...]:
    """Validate a finite, non-self-intersecting polygon and return normalized vertices."""
    tolerance = _positive(tolerance, "tolerance")
    if len(points) < 3:
        raise ValueError("profile requires at least three points")
    coords = []
    for index, point in enumerate(points):
        if len(point) != 2:
            raise ValueError(f"profile point {index} must be an XY pair")
        coords.append((_finite(point[0], f"point[{index}].x"),
                       _finite(point[1], f"point[{index}].y")))
    if len(coords) > 3 and math.dist(coords[0], coords[-1]) <= tolerance:
        coords.pop()
    if len(coords) < 3:
        raise ValueError("profile requires at least three distinct points")
    for index, point in enumerate(coords):
        nxt = coords[(index + 1) % len(coords)]
        if math.dist(point, nxt) <= tolerance:
            raise ValueError(f"profile contains a zero-length edge at index {index}")
    if len(set(coords)) != len(coords):
        raise ValueError("profile contains duplicate vertices")
    n = len(coords)
    for i in range(n):
        a, b = coords[i], coords[(i + 1) % n]
        for j in range(i + 1, n):
            # Adjacent edges share an expected endpoint; skip those pairs.
            if j == i or j == (i + 1) % n or (j + 1) % n == i:
                continue
            c, d = coords[j], coords[(j + 1) % n]
            if _segment_intersection(a, b, c, d, tolerance):
                raise ValueError(f"profile self-intersection between edges {i} and {j}")
    twice_area = sum(coords[i][0] * coords[(i + 1) % len(coords)][1] -
                     coords[(i + 1) % len(coords)][0] * coords[i][1]
                     for i in range(len(coords)))
    perimeter = sum(math.dist(coords[i], coords[(i + 1) % len(coords)]) for i in range(len(coords)))
    if abs(twice_area) <= 2.0 * tolerance * perimeter:
        raise ValueError("profile area is zero or below linear-tolerance envelope")
    return tuple(coords)


@dataclass(frozen=True)
class SolidSource:
    id: str
    sha256: str
    media_type: str = "application/octet-stream"
    revision: str | None = None

    def __post_init__(self):
        _require_text(self.id, "source id")
        digest = _require_text(self.sha256, "source SHA-256").lower()
        if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
            raise ValueError("source SHA-256 must contain 64 hexadecimal characters")
        object.__setattr__(self, "sha256", digest)
        _require_text(self.media_type, "source media type")


@dataclass(frozen=True)
class SolidFeature:
    id: str
    operation: str
    name: str
    output_body_id: str
    input_body_ids: tuple[str, ...]
    parameters: Mapping[str, Any]
    source_refs: tuple[str, ...]
    result_signature: str
    kernel: str
    kernel_version: str

    def __post_init__(self):
        _require_text(self.id, "feature id")
        _require_text(self.operation, "feature operation")
        _require_text(self.name, "feature name")
        _require_text(self.output_body_id, "output body id")
        if len(self.input_body_ids) != len(set(self.input_body_ids)):
            raise ValueError("feature input body ids contain duplicates")
        if len(self.result_signature) != 64 or any(ch not in "0123456789abcdef" for ch in self.result_signature.lower()):
            raise ValueError("feature result signature must be a SHA-256 hex digest")


@dataclass
class SolidBody:
    id: str
    name: str
    frame_id: str
    linear_unit: str
    shape: Any = field(repr=False, compare=False)
    report: ShapeReport
    feature_id: str
    source_refs: tuple[str, ...]
    engineering_element_id: str | None = None
    bim_element_ids: tuple[str, ...] = ()


class SolidDocument:
    """An auditable, feature-history-backed collection of exact OCCT BREP bodies.

    Coordinates are millimetres. Operations are append-only: source bodies remain
    unchanged and each successful feature creates a distinct output body.
    """
    schema = "continuum-solid-document/1"
    linear_unit = "mm"

    def __init__(self, project_id: str, frame_id: str, *, tolerance_mm: float = 1e-7,
                 adapter: OpenCascadeAdapter | None = None):
        self.project_id = _require_text(project_id, "project id")
        self.frame_id = _require_text(frame_id, "coordinate frame id")
        self.tolerance_mm = _positive(tolerance_mm, "tolerance_mm")
        self.adapter = adapter or OpenCascadeAdapter(linear_unit="mm")
        if self.adapter.linear_unit != "mm":
            raise ValueError("SolidDocument currently requires an OpenCascade mm adapter")
        self.sources: dict[str, SolidSource] = {}
        self.bodies: dict[str, SolidBody] = {}
        self.features: list[SolidFeature] = []

    def register_source(self, source: SolidSource) -> None:
        if not isinstance(source, SolidSource):
            raise TypeError("source must be a SolidSource")
        if source.id in self.sources:
            if self.sources[source.id] == source:
                raise ValueError(f"duplicate source id: {source.id}")
            raise ValueError(f"conflicting source definition: {source.id}")
        self.sources[source.id] = source

    def _validate_sources(self, refs: Sequence[str]) -> tuple[str, ...]:
        result = _unique_texts(refs, "source reference")
        if not result:
            raise ValueError("solid geometry requires at least one registered source reference")
        missing = sorted(set(result) - set(self.sources))
        if missing:
            raise KeyError(f"unknown solid source references: {missing}")
        return result

    def _inspect_solid(self, shape: Any, *, allow_multi_solid: bool = False) -> ShapeReport:
        if shape is None or shape.IsNull():
            raise SolidIntegrityError("native kernel returned a null BREP shape")
        try:
            report = self.adapter.inspect(shape)
        except Exception as exc:
            raise SolidIntegrityError(f"OpenCascade could not inspect the BREP: {exc}") from exc
        if not report.valid:
            raise SolidIntegrityError("OpenCascade BRepCheck_Analyzer reports an invalid shape")
        if report.solids <= 0:
            raise SolidIntegrityError("shape contains no closed solid")
        if report.solids != 1 and not allow_multi_solid:
            raise SolidIntegrityError(f"expected one solid; kernel returned {report.solids}")
        if report.volume is None or not math.isfinite(report.volume) or report.volume <= self.tolerance_mm ** 3:
            raise SolidIntegrityError("solid volume is zero, non-finite or below tolerance")
        if not math.isfinite(report.surface_area) or report.surface_area <= 0:
            raise SolidIntegrityError("solid surface area is zero or non-finite")
        bounds = report.bounds
        if len(bounds) != 6 or not all(math.isfinite(value) for value in bounds):
            raise SolidIntegrityError("solid bounds are not finite")
        # BRepCheck validity is necessary but not the only acceptance condition:
        # every shell in the returned body must be topologically closed.
        from OCP.BRep import BRep_Tool
        from OCP.TopAbs import TopAbs_SHELL
        from OCP.TopExp import TopExp_Explorer
        explorer = TopExp_Explorer(shape, TopAbs_SHELL)
        shell_count = 0
        while explorer.More():
            shell_count += 1
            if not BRep_Tool.IsClosed_s(explorer.Current()):
                raise SolidIntegrityError("shape contains an open shell")
            explorer.Next()
        if shell_count < report.solids:
            raise SolidIntegrityError("solid topology does not contain a closed shell for every solid")
        return report

    @staticmethod
    def _report_payload(report: ShapeReport) -> dict[str, Any]:
        return {
            "valid": report.valid, "linear_unit": report.linear_unit,
            "solids": report.solids, "shells": report.shells, "faces": report.faces,
            "edges": report.edges, "vertices": report.vertices,
            "volume_mm3": report.volume, "surface_area_mm2": report.surface_area,
            "bounds_mm": list(report.bounds),
            "center_of_mass_mm": list(report.center_of_mass) if report.center_of_mass is not None else None,
        }

    def _signature(self, report: ShapeReport) -> str:
        # STEP round-trips may conservatively expand OCCT bounding boxes by a
        # fraction of the modeling tolerance (notably after fuzzy Booleans).
        # Use the same 10x envelope enforced by the bundle metric comparison;
        # payload SHA-256 still protects the exact serialized STEP bytes.
        length_quantum = max(self.tolerance_mm * 10.0, 1e-6)
        extents = (report.bounds[3] - report.bounds[0],
                   report.bounds[4] - report.bounds[1],
                   report.bounds[5] - report.bounds[2])
        # Derive dimensional quanta from quantized extents so harmless STEP
        # bbox-envelope changes do not alter the signature metadata itself.
        characteristic_quantum = max(length_quantum, 1e-6)
        characteristic_length = max(
            round(max(extents) / characteristic_quantum) * characteristic_quantum, 1.0
        )
        # Propagate a linear modeling tolerance into area/volume dimensions.
        area_quantum = max(self.tolerance_mm * characteristic_length, 1e-12)
        volume_quantum = max(self.tolerance_mm * characteristic_length ** 2, 1e-12)
        def quantize(value, quantum):
            return int(round(float(value) / quantum))
        payload = {
            "kernel": "OCCT", "kernel_version": self.adapter.kernel_version,
            "unit": "mm", "solids": report.solids, "shells": report.shells,
            "faces": report.faces, "edges": report.edges, "vertices": report.vertices,
            "volume_mm3": quantize(report.volume or 0.0, volume_quantum),
            "area_mm2": quantize(report.surface_area, area_quantum),
            "bounds_mm": [quantize(v, length_quantum) for v in report.bounds],
            "center_mm": [quantize(v, length_quantum) for v in report.center_of_mass] if report.center_of_mass else None,
            "quantization": {"length_mm": length_quantum, "area_mm2": area_quantum,
                             "volume_mm3": volume_quantum},
        }
        return _sha256(_canonical_json(payload))

    def _add_body(self, *, body_id: str, name: str, shape: Any, feature_id: str,
                  source_refs: Sequence[str], engineering_element_id: str | None = None,
                  allow_multi_solid: bool = False) -> SolidBody:
        body_id = _require_text(body_id, "body id")
        name = _require_text(name, "body name")
        if body_id in self.bodies:
            raise ValueError(f"duplicate solid body id: {body_id}")
        refs = self._validate_sources(source_refs)
        if engineering_element_id is not None:
            engineering_element_id = _require_text(engineering_element_id, "engineering element id")
        report = self._inspect_solid(shape, allow_multi_solid=allow_multi_solid)
        body = SolidBody(body_id, name, self.frame_id, "mm", shape, report,
                         feature_id, refs, engineering_element_id)
        self.bodies[body_id] = body
        return body

    def _append_feature(self, *, feature_id: str, operation: str, name: str,
                        output_body_id: str, input_body_ids: Sequence[str],
                        parameters: Mapping[str, Any], source_refs: Sequence[str],
                        body: SolidBody) -> SolidFeature:
        if any(feature.id == feature_id for feature in self.features):
            raise ValueError(f"duplicate feature id: {feature_id}")
        try:
            canonical_parameters = json.loads(_canonical_json(dict(parameters)).decode("utf-8"))
        except (TypeError, ValueError) as exc:
            raise ValueError("feature parameters must be finite JSON-compatible values") from exc
        feature = SolidFeature(
            feature_id, operation, name, output_body_id, tuple(input_body_ids),
            canonical_parameters, tuple(source_refs), self._signature(body.report),
            "OpenCascade", self.adapter.kernel_version,
        )
        self.features.append(feature)
        return feature

    def _create_primitive(self, *, body_id: str, name: str, operation: str,
                          parameters: Mapping[str, Any], source_refs: Sequence[str],
                          engineering_element_id: str | None, shape: Any) -> SolidBody:
        feature_id = f"feature:{body_id}"
        # Body and feature insertion occur only after native BREP validation.
        body = self._add_body(body_id=body_id, name=name, shape=shape, feature_id=feature_id,
                              source_refs=source_refs, engineering_element_id=engineering_element_id)
        self._append_feature(feature_id=feature_id, operation=operation, name=name,
                             output_body_id=body_id, input_body_ids=(), parameters=parameters,
                             source_refs=body.source_refs, body=body)
        return body

    def add_native_shape(self, body_id: str, name: str, shape: Any, *, operation: str,
                         parameters: Mapping[str, Any], source_refs: Sequence[str],
                         input_body_ids: Sequence[str] = (),
                         engineering_element_id: str | None = None,
                         allow_multi_solid: bool = False) -> SolidBody:
        """Record a BREP produced by another native adapter as a document feature."""
        operation = _require_text(operation, "native shape operation")
        input_ids = tuple(_require_text(value, "input body id") for value in input_body_ids)
        if len(input_ids) != len(set(input_ids)):
            raise ValueError("native shape input body ids contain duplicates")
        missing_inputs = sorted(set(input_ids) - set(self.bodies))
        if missing_inputs:
            raise KeyError(f"native shape references unknown input bodies: {missing_inputs}")
        inherited_sources = tuple(ref for input_id in input_ids for ref in self.bodies[input_id].source_refs)
        combined_sources = tuple(dict.fromkeys((*inherited_sources, *source_refs)))
        body = self._add_body(body_id=body_id, name=name, shape=shape,
                              feature_id=f"feature:{body_id}", source_refs=combined_sources,
                              engineering_element_id=engineering_element_id,
                              allow_multi_solid=allow_multi_solid)
        self._append_feature(feature_id=f"feature:{body_id}", operation=operation,
            name=name, output_body_id=body_id, input_body_ids=input_ids,
            parameters=dict(parameters), source_refs=body.source_refs, body=body)
        return body

    def make_box(self, body_id: str, name: str, dx_mm: float, dy_mm: float, dz_mm: float,
                 *, origin_mm: Sequence[float] = (0.0, 0.0, 0.0),
                 source_refs: Sequence[str], engineering_element_id: str | None = None) -> SolidBody:
        dims = [_positive(v, label) for v, label in ((dx_mm, "dx_mm"), (dy_mm, "dy_mm"), (dz_mm, "dz_mm"))]
        if len(origin_mm) != 3:
            raise ValueError("origin_mm must be a finite XYZ triple")
        origin = [_finite(v, "origin coordinate") for v in origin_mm]
        shape = self.adapter.make_box(*dims, origin=tuple(origin))
        return self._create_primitive(body_id=body_id, name=name, operation="box",
            parameters={"dimensions_mm": dims, "origin_mm": origin}, source_refs=source_refs,
            engineering_element_id=engineering_element_id, shape=shape)

    def make_cylinder(self, body_id: str, name: str, radius_mm: float, height_mm: float,
                      *, origin_mm: Sequence[float] = (0.0, 0.0, 0.0),
                      axis: Sequence[float] = (0.0, 0.0, 1.0),
                      source_refs: Sequence[str], engineering_element_id: str | None = None) -> SolidBody:
        radius = _positive(radius_mm, "radius_mm")
        height = _positive(height_mm, "height_mm")
        if len(origin_mm) != 3 or len(axis) != 3:
            raise ValueError("origin_mm and axis must be finite XYZ triples")
        origin = [_finite(v, "origin coordinate") for v in origin_mm]
        axis_values = [_finite(v, "axis component") for v in axis]
        norm = math.sqrt(sum(v * v for v in axis_values))
        if norm <= self.tolerance_mm * 1e-6:
            raise ValueError("cylinder axis cannot be zero")
        shape = self.adapter.make_cylinder(radius, height, tuple(origin), tuple(axis_values))
        return self._create_primitive(body_id=body_id, name=name, operation="cylinder",
            parameters={"radius_mm": radius, "height_mm": height,
                         "origin_mm": origin, "axis": axis_values}, source_refs=source_refs,
            engineering_element_id=engineering_element_id, shape=shape)

    def make_sphere(self, body_id: str, name: str, radius_mm: float,
                    *, center_mm: Sequence[float] = (0.0, 0.0, 0.0),
                    source_refs: Sequence[str], engineering_element_id: str | None = None) -> SolidBody:
        radius = _positive(radius_mm, "radius_mm")
        if len(center_mm) != 3:
            raise ValueError("center_mm must be a finite XYZ triple")
        center = [_finite(v, "center coordinate") for v in center_mm]
        shape = self.adapter.make_sphere(radius, tuple(center))
        return self._create_primitive(body_id=body_id, name=name, operation="sphere",
            parameters={"radius_mm": radius, "center_mm": center}, source_refs=source_refs,
            engineering_element_id=engineering_element_id, shape=shape)

    def transform_rigid(self, body_id: str, output_body_id: str, name: str, *,
                        matrix: Sequence[Sequence[float]], translation_mm: Sequence[float] = (0.0, 0.0, 0.0),
                        source_refs: Sequence[str] = (),
                        engineering_element_id: str | None = None) -> SolidBody:
        """Create a new body after a rigid rotation/translation; source remains unchanged."""
        source = self.bodies[body_id]
        if len(matrix) != 3 or any(len(row) != 3 for row in matrix) or len(translation_mm) != 3:
            raise ValueError("matrix must be 3x3 and translation_mm must be an XYZ triple")
        matrix_values = [[_finite(value, "rotation matrix value") for value in row] for row in matrix]
        translation = [_finite(value, "translation coordinate") for value in translation_mm]
        refs = self._validate_sources(tuple(dict.fromkeys((*source.source_refs, *source_refs))))
        shape = self.adapter.transform_rigid(source.shape, matrix_values, translation)
        body = self._add_body(body_id=output_body_id, name=name, shape=shape,
                              feature_id=f"feature:{output_body_id}", source_refs=refs,
                              engineering_element_id=engineering_element_id)
        self._append_feature(feature_id=f"feature:{output_body_id}", operation="rigid_transform",
            name=name, output_body_id=output_body_id, input_body_ids=(body_id,),
            parameters={"rotation_matrix": matrix_values, "translation_mm": translation,
                        "scale_applied": False}, source_refs=refs, body=body)
        return body

    def extrude_polygon_xy(self, body_id: str, name: str, points_xy_mm: Sequence[Sequence[float]],
                           height_mm: float, *, z_base_mm: float = 0.0,
                           source_refs: Sequence[str], engineering_element_id: str | None = None) -> SolidBody:
        points = validate_simple_polygon_xy(points_xy_mm, tolerance=self.tolerance_mm)
        height = _positive(height_mm, "height_mm")
        z_base = _finite(z_base_mm, "z_base_mm")
        shape = self.adapter.make_prism_from_polygon_xy(points, height=height, z_base=z_base)
        return self._create_primitive(body_id=body_id, name=name, operation="extrude_polygon_xy",
            parameters={"profile_xy_mm": [list(p) for p in points], "height_mm": height,
                         "z_base_mm": z_base}, source_refs=source_refs,
            engineering_element_id=engineering_element_id, shape=shape)

    def boolean(self, body_id: str, name: str, operation: str, left_body_id: str,
                right_body_id: str, *, fuzzy_tolerance_mm: float = 0.0,
                source_refs: Sequence[str] = (), engineering_element_id: str | None = None,
                allow_multi_solid: bool = False, expected_volume_mm3: float | None = None,
                volume_tolerance_mm3: float | None = None) -> SolidBody:
        if left_body_id == right_body_id:
            raise ValueError("Boolean operation requires two distinct input bodies")
        try:
            left, right = self.bodies[left_body_id], self.bodies[right_body_id]
        except KeyError as exc:
            raise KeyError(f"unknown Boolean input body: {exc.args[0]}") from exc
        if operation not in {"fuse", "cut", "common"}:
            raise ValueError("operation must be fuse, cut or common")
        fuzzy = _finite(fuzzy_tolerance_mm, "fuzzy_tolerance_mm")
        if fuzzy < 0:
            raise ValueError("fuzzy_tolerance_mm cannot be negative")
        combined_sources = tuple(dict.fromkeys((*left.source_refs, *right.source_refs, *source_refs)))
        refs = self._validate_sources(combined_sources)
        shape = self.adapter.boolean(operation, left.shape, right.shape, fuzzy_tolerance=fuzzy)
        body = self._add_body(body_id=body_id, name=name, shape=shape,
                              feature_id=f"feature:{body_id}", source_refs=refs,
                              engineering_element_id=engineering_element_id,
                              allow_multi_solid=allow_multi_solid)
        if expected_volume_mm3 is not None:
            expected = _positive(expected_volume_mm3, "expected_volume_mm3")
            tolerance = (max(self.tolerance_mm ** 3, expected * 1e-8)
                         if volume_tolerance_mm3 is None else _positive(volume_tolerance_mm3, "volume_tolerance_mm3"))
            if abs(float(body.report.volume) - expected) > tolerance:
                del self.bodies[body_id]
                raise SolidIntegrityError(
                    f"Boolean volume invariant failed: actual={body.report.volume}, expected={expected}, tolerance={tolerance}")
        self._append_feature(feature_id=f"feature:{body_id}", operation=f"boolean:{operation}", name=name,
            output_body_id=body_id, input_body_ids=(left_body_id, right_body_id),
            parameters={"operation": operation, "fuzzy_tolerance_mm": fuzzy,
                        "allow_multi_solid": bool(allow_multi_solid),
                        "expected_volume_mm3": expected_volume_mm3,
                        "volume_tolerance_mm3": volume_tolerance_mm3},
            source_refs=refs, body=body)
        return body

    def import_step(self, body_id: str, name: str, step_path: str | Path, *,
                    source_refs: Sequence[str], engineering_element_id: str | None = None,
                    allow_multi_solid: bool = False) -> SolidBody:
        path = Path(step_path)
        if not path.is_file() or path.stat().st_size <= 0:
            raise FileNotFoundError(path)
        source_digest = _sha256(path.read_bytes())
        refs = self._validate_sources(source_refs)
        if not any(self.sources[ref].sha256 == source_digest for ref in refs):
            raise SolidIntegrityError("imported STEP file digest is not represented by the registered source evidence")
        shape = self.adapter.read_step(path)
        body = self._add_body(body_id=body_id, name=name, shape=shape,
                              feature_id=f"feature:{body_id}", source_refs=refs,
                              engineering_element_id=engineering_element_id,
                              allow_multi_solid=allow_multi_solid)
        self._append_feature(feature_id=f"feature:{body_id}", operation="import_step", name=name,
            output_body_id=body_id, input_body_ids=(),
            parameters={"source_file_name": path.name, "source_file_sha256": source_digest,
                        "allow_multi_solid": bool(allow_multi_solid)},
            source_refs=body.source_refs, body=body)
        return body

    def heal(self, body_id: str, *, output_body_id: str, name: str,
             source_refs: Sequence[str] = (), require_valid: bool = True,
             engineering_element_id: str | None = None) -> SolidBody:
        source = self.bodies[body_id]
        refs = self._validate_sources(tuple(dict.fromkeys((*source.source_refs, *source_refs))))
        healed, report = self.adapter.heal(source.shape, require_valid=require_valid)
        body = self._add_body(body_id=output_body_id, name=name, shape=healed,
                              feature_id=f"feature:{output_body_id}", source_refs=refs,
                              engineering_element_id=engineering_element_id)
        self._append_feature(feature_id=f"feature:{output_body_id}", operation="heal",
            name=name, output_body_id=output_body_id, input_body_ids=(body_id,),
            parameters={"require_valid": bool(require_valid), "healing_report": report},
            source_refs=refs, body=body)
        return body

    def bind_bim_element(self, body_id: str, bim_element_id: str, unified_project: Any) -> None:
        """Attach a solid BREP body to an explicit BIM object in a unified project."""
        body = self.bodies[body_id]
        bim_element_id = _require_text(bim_element_id, "BIM element id")
        if getattr(unified_project, "id", None) != self.project_id:
            raise ValueError("UnifiedEngineeringProject identity does not match SolidDocument")
        bim = getattr(unified_project, "bim", None)
        if bim is None or bim_element_id not in bim.elements:
            raise KeyError(f"unknown BIM element: {bim_element_id}")
        element = bim.elements[bim_element_id]
        if not element.geometry_ref:
            raise ValueError(f"BIM element {bim_element_id} has no explicit geometry reference")
        if element.geometry_ref not in bim.geometry_refs:
            raise ValueError(f"BIM geometry reference is not registered: {element.geometry_ref}")
        if body.engineering_element_id is None:
            raise ValueError("solid body must be bound to an engineering element before BIM binding")
        if unified_project.element_bindings.get(bim_element_id) != body.engineering_element_id:
            raise ValueError("BIM element is not explicitly bound to this body's engineering element")
        if set(body.source_refs) - set(getattr(unified_project.foundation, "sources", {})):
            raise ValueError("solid body provenance is not registered in FoundationProject")
        if bim_element_id in body.bim_element_ids:
            raise ValueError(f"BIM element is already bound to body {body_id}")
        body.bim_element_ids = tuple(sorted((*body.bim_element_ids, bim_element_id)))

    def validate(self) -> dict[str, Any]:
        issues: list[dict[str, str]] = []
        if not self.bodies:
            issues.append({"code": "EMPTY_SOLID_DOCUMENT", "subject": self.project_id,
                           "message": "SolidDocument contains no BREP bodies"})
        known_bodies: set[str] = set()
        known_features: set[str] = set()
        for feature in self.features:
            if feature.id in known_features:
                issues.append({"code": "DUPLICATE_FEATURE_ID", "subject": feature.id,
                               "message": "Feature id is duplicated"})
            known_features.add(feature.id)
            missing = set(feature.input_body_ids) - known_bodies
            if missing:
                issues.append({"code": "FEATURE_INPUT_NOT_PREVIOUS", "subject": feature.id,
                               "message": f"Inputs are not defined before this feature: {sorted(missing)}"})
            if feature.output_body_id not in self.bodies:
                issues.append({"code": "FEATURE_OUTPUT_MISSING", "subject": feature.id,
                               "message": "Feature output body is missing"})
            if not feature.source_refs:
                issues.append({"code": "FEATURE_SOURCE_REQUIRED", "subject": feature.id,
                               "message": "Solid feature must retain at least one source reference"})
            missing_sources = set(feature.source_refs) - set(self.sources)
            if missing_sources:
                issues.append({"code": "FEATURE_SOURCE_MISSING", "subject": feature.id,
                               "message": f"Unknown sources: {sorted(missing_sources)}"})
            known_bodies.add(feature.output_body_id)
        for body_id, body in self.bodies.items():
            if body_id != body.id:
                issues.append({"code": "BODY_KEY_MISMATCH", "subject": body_id,
                               "message": "Body dictionary key differs from body id"})
            if not body.id or not body.name:
                issues.append({"code": "BODY_IDENTITY_INVALID", "subject": body_id,
                               "message": "Body id and name must be non-empty"})
            if body.frame_id != self.frame_id or body.linear_unit != self.linear_unit:
                issues.append({"code": "BODY_SPATIAL_CONTRACT_MISMATCH", "subject": body_id,
                               "message": "Body frame or linear unit differs from document"})
            if not body.source_refs:
                issues.append({"code": "BODY_SOURCE_REQUIRED", "subject": body_id,
                               "message": "Solid body must retain at least one source reference"})
            missing_sources = set(body.source_refs) - set(self.sources)
            if missing_sources:
                issues.append({"code": "BODY_SOURCE_MISSING", "subject": body_id,
                               "message": f"Unknown body source references: {sorted(missing_sources)}"})
            feature = next((item for item in self.features if item.id == body.feature_id), None)
            if feature is None or feature.output_body_id != body_id:
                issues.append({"code": "BODY_FEATURE_MISSING", "subject": body_id,
                               "message": "Body does not reference its producing feature"})
            if len(body.bim_element_ids) != len(set(body.bim_element_ids)):
                issues.append({"code": "BODY_BIM_BINDING_DUPLICATE", "subject": body_id,
                               "message": "Body contains duplicate BIM element bindings"})
            try:
                current = self._inspect_solid(body.shape, allow_multi_solid=True)
                current_signature = self._signature(current)
                if current_signature != self._signature(body.report):
                    issues.append({"code": "BODY_SIGNATURE_STALE", "subject": body_id,
                                   "message": "In-memory BREP no longer matches its recorded inspection signature"})
                if feature is not None and feature.result_signature != current_signature:
                    issues.append({"code": "FEATURE_RESULT_SIGNATURE_MISMATCH", "subject": body_id,
                                   "message": "Producing feature result signature differs from current BREP geometry"})
            except Exception as exc:
                issues.append({"code": "BODY_BREP_INVALID", "subject": body_id, "message": str(exc)})
        return {"valid": not issues, "status": "structure_valid" if not issues else "rejected",
                "project_id": self.project_id, "frame_id": self.frame_id, "linear_unit": self.linear_unit,
                "counts": {"sources": len(self.sources), "bodies": len(self.bodies),
                           "features": len(self.features)}, "issues": issues,
                "kernel": "OpenCascade", "kernel_version": self.adapter.kernel_version,
                "acceptance_scope": "BREP validity, closed-shell checks, positive volume, feature history and provenance references; not engineering design approval"}

    def _manifest_payload(self, step_entries: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "project_id": self.project_id,
            "frame_id": self.frame_id,
            "linear_unit": self.linear_unit,
            "tolerance_mm": self.tolerance_mm,
            "kernel": "OpenCascade",
            "kernel_version": self.adapter.kernel_version,
            "sources": [asdict(self.sources[key]) for key in sorted(self.sources)],
            "features": [{"id": f.id, "operation": f.operation, "name": f.name,
                          "output_body_id": f.output_body_id, "input_body_ids": list(f.input_body_ids),
                          "parameters": dict(f.parameters), "source_refs": list(f.source_refs),
                          "result_signature": f.result_signature, "kernel": f.kernel,
                          "kernel_version": f.kernel_version} for f in self.features],
            "bodies": [{"id": body.id, "name": body.name, "frame_id": body.frame_id,
                        "linear_unit": body.linear_unit, "feature_id": body.feature_id,
                        "source_refs": list(body.source_refs),
                        "engineering_element_id": body.engineering_element_id,
                        "bim_element_ids": list(body.bim_element_ids),
                        "report": self._report_payload(body.report),
                        "shape_signature": self._signature(body.report),
                        "step_entry": step_entries.get(body.id) if step_entries else None}
                       for body in sorted(self.bodies.values(), key=lambda b: b.id)],
        }

    def digest(self) -> str:
        if not self.validate()["valid"]:
            raise SolidIntegrityError("cannot digest an invalid SolidDocument")
        return _sha256(_canonical_json(self._manifest_payload()))

    def export_bundle(self, bundle_path: str | Path) -> dict[str, Any]:
        """Export STEP BREP bodies plus a hash-verified semantic/feature manifest."""
        path = Path(bundle_path)
        if not self.bodies:
            raise SolidIntegrityError("cannot export an empty SolidDocument")
        report = self.validate()
        if not report["valid"]:
            raise SolidIntegrityError(f"SolidDocument validation failed: {report['issues']}")
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
        os.close(fd)
        tmp_path = Path(temp_name)
        try:
            with tempfile.TemporaryDirectory(prefix="continuum-solid-") as temp_dir:
                work = Path(temp_dir)
                step_entries: dict[str, dict[str, Any]] = {}
                step_files: dict[str, Path] = {}
                for body in sorted(self.bodies.values(), key=lambda b: b.id):
                    safe_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", body.id).strip("._") or "body"
                    unique_name = f"{safe_id}-{_sha256(body.id.encode('utf-8'))[:10]}"
                    entry = f"bodies/{unique_name}.step"
                    step_path = work / f"{unique_name}.step"
                    self.adapter.write_step(body.shape, step_path)
                    content = step_path.read_bytes()
                    step_entries[body.id] = {"path": entry, "sha256": _sha256(content), "bytes": len(content)}
                    step_files[body.id] = step_path
                manifest = self._manifest_payload(step_entries)
                manifest["document_digest"] = _sha256(_canonical_json(manifest))
                with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                    archive.writestr("manifest.json", _canonical_json(manifest))
                    for body in sorted(self.bodies.values(), key=lambda b: b.id):
                        archive.write(step_files[body.id], step_entries[body.id]["path"])
            with zipfile.ZipFile(tmp_path, "r") as archive:
                bad = archive.testzip()
                if bad:
                    raise SolidIntegrityError(f"generated bundle failed CRC check: {bad}")
            os.replace(str(tmp_path), str(path))
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass
            raise
        return {"path": str(path), "bytes": path.stat().st_size,
                "sha256": _sha256(path.read_bytes()), "bodies": len(self.bodies),
                "features": len(self.features), "manifest_digest": manifest["document_digest"],
                "zip_integrity": "passed", "linear_unit": "mm"}

    @classmethod
    def load_bundle(cls, bundle_path: str | Path, *, adapter: OpenCascadeAdapter | None = None,
                    max_total_uncompressed_bytes: int = 512 * 1024 * 1024) -> "SolidDocument":
        """Load without extracting archive paths; verify all hashes before STEP import."""
        path = Path(bundle_path)
        if not path.is_file():
            raise FileNotFoundError(path)
        max_total = int(max_total_uncompressed_bytes)
        if max_total <= 0:
            raise ValueError("max_total_uncompressed_bytes must be positive")
        kernel = adapter or OpenCascadeAdapter(linear_unit="mm")
        with zipfile.ZipFile(path, "r") as archive:
            bad = archive.testzip()
            if bad:
                raise SolidIntegrityError(f"bundle CRC check failed at {bad}")
            infos = archive.infolist()
            if len({info.filename for info in infos}) != len(infos):
                raise SolidIntegrityError("bundle contains duplicate archive paths")
            total = sum(info.file_size for info in infos)
            if total > max_total:
                raise SolidIntegrityError("bundle exceeds uncompressed size limit")
            allowed = {"manifest.json"}
            for info in infos:
                parsed = PurePosixPath(info.filename)
                if parsed.is_absolute() or ".." in parsed.parts or "\\" in info.filename:
                    raise SolidIntegrityError(f"unsafe archive path: {info.filename}")
                if info.filename != "manifest.json" and not info.filename.startswith("bodies/"):
                    raise SolidIntegrityError(f"unexpected archive entry: {info.filename}")
            if "manifest.json" not in archive.namelist():
                raise SolidIntegrityError("bundle has no manifest.json")
            try:
                manifest = json.loads(archive.read("manifest.json").decode("utf-8"), object_pairs_hook=_unique_json_object)
            except Exception as exc:
                raise SolidIntegrityError("manifest.json is not valid UTF-8 JSON") from exc
            if manifest.get("schema") != cls.schema:
                raise SolidIntegrityError(f"unsupported solid bundle schema: {manifest.get('schema')!r}")
            if manifest.get("kernel") != "OpenCascade" or not manifest.get("kernel_version"):
                raise SolidIntegrityError("solid bundle has an unsupported or unversioned geometry kernel")
            stored_digest = manifest.get("document_digest")
            digest_payload = dict(manifest)
            digest_payload.pop("document_digest", None)
            if not isinstance(stored_digest, str) or _sha256(_canonical_json(digest_payload)) != stored_digest:
                raise SolidIntegrityError("solid bundle manifest digest mismatch")
            if manifest.get("linear_unit") != "mm":
                raise SolidIntegrityError("unsupported or ambiguous solid bundle linear unit")
            document = cls(manifest["project_id"], manifest["frame_id"],
                           tolerance_mm=float(manifest["tolerance_mm"]), adapter=kernel)
            for item in manifest.get("sources", []):
                document.register_source(SolidSource(**item))
            features = []
            for item in manifest.get("features", []):
                features.append(SolidFeature(item["id"], item["operation"], item["name"],
                    item["output_body_id"], tuple(item.get("input_body_ids", ())),
                    item.get("parameters", {}), tuple(item.get("source_refs", ())),
                    item["result_signature"], item.get("kernel", "OpenCascade"),
                    item.get("kernel_version", "unknown")))
            document.features = features
            body_items = manifest.get("bodies", [])
            if not body_items:
                raise SolidIntegrityError("solid bundle contains no bodies")
            expected_archive_entries = {"manifest.json"}
            with tempfile.TemporaryDirectory(prefix="continuum-solid-load-") as temp_dir:
                for item in body_items:
                    entry = item.get("step_entry")
                    if not isinstance(entry, dict):
                        raise SolidIntegrityError(f"body {item.get('id')} has no STEP entry")
                    entry_path = entry.get("path")
                    parsed = PurePosixPath(str(entry_path))
                    if parsed.is_absolute() or ".." in parsed.parts or not str(entry_path).startswith("bodies/"):
                        raise SolidIntegrityError(f"unsafe STEP manifest path: {entry_path}")
                    expected_archive_entries.add(str(entry_path))
                    if str(entry_path) not in archive.namelist():
                        raise SolidIntegrityError(f"missing STEP entry: {entry_path}")
                    content = archive.read(str(entry_path))
                    if len(content) != int(entry.get("bytes", -1)) or _sha256(content) != entry.get("sha256"):
                        raise SolidIntegrityError(f"STEP payload hash/size mismatch for body {item.get('id')}")
                    step_file = Path(temp_dir) / (re.sub(r"[^A-Za-z0-9_.-]+", "_", str(item["id"])) + ".step")
                    step_file.write_bytes(content)
                    shape = kernel.read_step(step_file)
                    actual = document._inspect_solid(shape, allow_multi_solid=True)
                    expected = item["report"]
                    _compare_shape_reports(expected, actual, volume_rel=1e-7, area_rel=1e-7,
                                           bounds_abs=max(document.tolerance_mm * 10, 1e-6))
                    topology_fields = ("solids", "shells", "faces", "edges", "vertices")
                    changed_topology = [key for key in topology_fields if getattr(actual, key) != int(expected[key])]
                    if changed_topology:
                        raise SolidIntegrityError(f"STEP topology changed on round-trip for {item['id']}: {changed_topology}")
                    body = SolidBody(item["id"], item["name"], item["frame_id"], item["linear_unit"],
                        shape, actual, item["feature_id"], tuple(item["source_refs"]),
                        item.get("engineering_element_id"), tuple(item.get("bim_element_ids", ())))
                    if body.id in document.bodies:
                        raise SolidIntegrityError(f"duplicate body id in manifest: {body.id}")
                    if body.frame_id != document.frame_id or body.linear_unit != "mm":
                        raise SolidIntegrityError(f"body spatial contract mismatch: {body.id}")
                    document.bodies[body.id] = body
            if set(archive.namelist()) != expected_archive_entries:
                raise SolidIntegrityError("bundle entries do not exactly match the manifest")
        validation = document.validate()
        if not validation["valid"]:
            raise SolidIntegrityError(f"loaded SolidDocument failed validation: {validation['issues']}")
        return document

    def validate_against_unified_project(self, unified_project: Any, *,
                                         require_element_bindings: bool = False) -> dict[str, Any]:
        """Cross-check frame, units, source evidence and optional element bindings."""
        issues: list[dict[str, str]] = []
        own_report = self.validate()
        for solid_issue in own_report.get("issues", ()):
            issues.append({"code": "SOLID_" + str(solid_issue.get("code", "INVALID")),
                           "subject": str(solid_issue.get("subject", self.project_id)),
                           "message": str(solid_issue.get("message", "SolidDocument validation issue"))})
        if getattr(unified_project, "id", None) != self.project_id:
            issues.append({"code": "PROJECT_ID_MISMATCH", "subject": self.project_id,
                           "message": "SolidDocument project id differs from UnifiedEngineeringProject"})
        foundation = getattr(unified_project, "foundation", None)
        bim = getattr(unified_project, "bim", None)
        if foundation is None or bim is None:
            issues.append({"code": "UNIFIED_PROJECT_INVALID", "subject": self.project_id,
                           "message": "Expected a UnifiedEngineeringProject with foundation and BIM models"})
        else:
            try:
                unified_report = unified_project.validate(require_all_bindings=False)
                for unified_issue in unified_report.get("issues", ()):
                    issues.append({"code": "UNIFIED_" + str(unified_issue.get("code", "INVALID")),
                                   "subject": str(unified_issue.get("subject", self.project_id)),
                                   "message": str(unified_issue.get("message", "Unified project validation issue"))})
            except Exception as exc:
                issues.append({"code": "UNIFIED_PROJECT_VALIDATION_FAILED", "subject": self.project_id,
                               "message": str(exc)})
            frame = foundation.spatial.frames.get(self.frame_id)
            if frame is None:
                issues.append({"code": "SOLID_FRAME_NOT_REGISTERED", "subject": self.frame_id,
                               "message": "Solid coordinate frame is missing from FoundationProject"})
            elif str(frame.linear_unit).casefold() != self.linear_unit.casefold():
                issues.append({"code": "SOLID_FRAME_UNIT_MISMATCH", "subject": self.frame_id,
                               "message": f"SolidDocument is in mm while project frame uses {frame.linear_unit}; explicit coordinate/unit transformation is required"})
            for body in self.bodies.values():
                missing_sources = sorted(set(body.source_refs) - set(foundation.sources))
                if missing_sources:
                    issues.append({"code": "SOLID_SOURCE_NOT_IN_FOUNDATION", "subject": body.id,
                                   "message": f"Source references are not registered in FoundationProject: {missing_sources}"})
                for source_id in set(body.source_refs) & set(foundation.sources):
                    expected_digest = str(foundation.sources[source_id].sha256).lower()
                    actual_digest = self.sources[source_id].sha256.lower()
                    if expected_digest != actual_digest:
                        issues.append({"code": "SOLID_SOURCE_DIGEST_MISMATCH", "subject": body.id,
                                       "message": f"Source digest differs from FoundationProject for {source_id}"})
                if body.engineering_element_id is not None and body.engineering_element_id not in foundation.graph.elements:
                    issues.append({"code": "SOLID_ENGINEERING_ELEMENT_MISSING", "subject": body.id,
                                   "message": f"Unknown engineering element: {body.engineering_element_id}"})
                for bim_element_id in body.bim_element_ids:
                    bim_element = bim.elements.get(bim_element_id)
                    if bim_element is None:
                        issues.append({"code": "SOLID_BIM_ELEMENT_MISSING", "subject": body.id,
                                       "message": f"Unknown BIM element binding: {bim_element_id}"})
                        continue
                    if not bim_element.geometry_ref or bim_element.geometry_ref not in bim.geometry_refs:
                        issues.append({"code": "SOLID_BIM_GEOMETRY_REF_MISSING", "subject": body.id,
                                       "message": f"BIM element {bim_element_id} has no registered geometry reference"})
                    if unified_project.element_bindings.get(bim_element_id) != body.engineering_element_id:
                        issues.append({"code": "SOLID_BIM_ENGINEERING_BINDING_MISMATCH", "subject": body.id,
                                       "message": f"BIM element {bim_element_id} is not mapped to this engineering element"})
                if require_element_bindings and not body.bim_element_ids:
                    issues.append({"code": "SOLID_BIM_BINDING_MISSING", "subject": body.id,
                                   "message": "Body has no explicit BIM element geometry binding"})
        return {"valid": not issues, "status": "structure_valid" if not issues else "review_required",
                "solid_bodies": len(self.bodies), "issues": issues,
                "acceptance_scope": "project identity, coordinate frame, unit and provenance binding; not IFC conformance or engineering design approval"}


def _compare_shape_reports(expected: Mapping[str, Any], actual: ShapeReport, *,
                           volume_rel: float, area_rel: float, bounds_abs: float) -> dict[str, Any]:
    if expected.get("linear_unit") != actual.linear_unit:
        raise SolidIntegrityError("STEP round-trip unit mismatch")
    if not actual.valid:
        raise SolidIntegrityError("STEP round-trip produced an invalid BREP")
    def close(a: float, b: float, relative: float, absolute: float = 1e-8) -> bool:
        return abs(float(a) - float(b)) <= max(absolute, max(abs(float(a)), abs(float(b))) * relative)
    expected_volume = expected.get("volume_mm3")
    expected_area = expected.get("surface_area_mm2")
    if expected_volume is None or actual.volume is None or not close(expected_volume, actual.volume, volume_rel):
        raise SolidIntegrityError(f"STEP round-trip volume mismatch: {expected_volume} vs {actual.volume}")
    if expected_area is None or not close(expected_area, actual.surface_area, area_rel):
        raise SolidIntegrityError(f"STEP round-trip surface area mismatch: {expected_area} vs {actual.surface_area}")
    expected_bounds = expected.get("bounds_mm", ())
    if len(expected_bounds) != 6 or any(abs(float(a) - float(b)) > bounds_abs
                                        for a, b in zip(expected_bounds, actual.bounds)):
        raise SolidIntegrityError("STEP round-trip bounding box mismatch")
    return {"passed": True, "volume_relative_tolerance": volume_rel,
            "area_relative_tolerance": area_rel, "bounds_absolute_tolerance_mm": bounds_abs,
            "topology_counts": {"solids": actual.solids, "shells": actual.shells,
                                "faces": actual.faces, "edges": actual.edges, "vertices": actual.vertices},
            "proof_scope": "valid BREP, solid count, volume, surface area and bounding-box invariants; not exact parameter/feature or semantic identity"}


def probe_solid_kernel() -> dict[str, Any]:
    from ..adapters.opencascade import probe_opencascade
    result = probe_opencascade()
    result["capabilities"] = ["exact_brep", "closed_shell_validation", "box", "cylinder", "sphere",
                              "polygon_extrusion", "rigid_transform", "boolean_fuse_cut_common", "shape_healing",
                              "step_import_export", "hash_verified_solid_bundles"] if result.get("available") else []
    return result
