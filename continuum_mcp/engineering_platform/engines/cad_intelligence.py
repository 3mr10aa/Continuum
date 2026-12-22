"""Evidence-preserving CAD interpretation and explicit architectural reconstruction.

The engine never guesses semantics from layer names. A caller must supply a
versioned layer rule. Geometry reconstruction is allowed only for supported
entity types with explicit dimensions and units.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite
from typing import Any


@dataclass(frozen=True)
class LayerSemanticRule:
    layer: str
    semantic_kind: str
    ifc_class: str
    entity_types: tuple[str, ...]
    properties: dict[str, Any] = field(default_factory=dict)
    wall_thickness: float | None = None
    wall_height: float | None = None
    linear_unit: str = "mm"

    def __post_init__(self):
        if not self.layer.strip() or not self.semantic_kind.strip() or not self.ifc_class.strip():
            raise ValueError("layer, semantic_kind and ifc_class are required")
        if not self.entity_types or any(not x.strip() for x in self.entity_types):
            raise ValueError("explicit entity_types are required")
        if self.semantic_kind == "wall_centerline":
            if self.wall_thickness is None or self.wall_height is None:
                raise ValueError("wall reconstruction requires explicit thickness and height")
            if not isfinite(self.wall_thickness) or not isfinite(self.wall_height) or min(self.wall_thickness, self.wall_height) <= 0:
                raise ValueError("wall thickness and height must be finite and positive")
        if self.linear_unit not in {"mm", "m", "ft"}:
            raise ValueError("linear_unit must be mm, m or ft")


@dataclass(frozen=True)
class SemanticCadFeature:
    feature_id: str
    source_path: str
    source_handle: str
    source_layer: str
    source_entity_type: str
    semantic_kind: str
    ifc_class: str
    properties: dict[str, Any]
    source_geometry: dict[str, Any]
    source_units_code: int = 0
    status: str = "candidate"
    inference: str = "explicit_layer_rule"


@dataclass(frozen=True)
class WallSolidResult:
    feature: SemanticCadFeature
    shape: Any
    report: Any
    footprint_area: float
    source_length: float
    linear_unit: str


def interpret_drawing(drawing, rules: list[LayerSemanticRule] | tuple[LayerSemanticRule, ...]):
    """Map drawing entities using exact caller-supplied rules; unmapped entities stay unmapped."""
    rule_map = {}
    for rule in rules:
        if rule.layer in rule_map:
            raise ValueError(f"duplicate semantic rule for layer {rule.layer!r}")
        rule_map[rule.layer] = rule
    features = []
    for entity in drawing.entities:
        rule = rule_map.get(entity.layer)
        if rule is None or entity.entity_type not in rule.entity_types:
            continue
        if not entity.handle:
            raise ValueError(f"entity on {entity.layer!r} has no stable CAD handle")
        feature_id = f"cad:{entity.handle}"
        features.append(SemanticCadFeature(
            feature_id=feature_id, source_path=drawing.source_path,
            source_handle=entity.handle, source_layer=entity.layer,
            source_entity_type=entity.entity_type, semantic_kind=rule.semantic_kind,
            ifc_class=rule.ifc_class, properties=dict(rule.properties),
            source_geometry=dict(entity.geometry), source_units_code=int(getattr(drawing, "units_code", 0))))
    return tuple(features)


def reconstruct_wall_solid(feature: SemanticCadFeature, rule: LayerSemanticRule, *, adapter=None,
                           z_base: float = 0.0) -> WallSolidResult:
    """Turn an explicitly mapped 2D LWPOLYLINE wall axis into a valid OCCT prism.

    The centreline is buffered by half the declared thickness in the source unit,
    then extruded by the declared height. Curved bulges are rejected rather than
    silently flattened; use a curve-aware reconstruction workflow for those.
    """
    if feature.semantic_kind != "wall_centerline" or rule.semantic_kind != "wall_centerline":
        raise ValueError("feature and rule must both declare wall_centerline semantics")
    if feature.source_layer != rule.layer or feature.source_entity_type != "LWPOLYLINE":
        raise ValueError("wall feature does not match the explicit LWPOLYLINE rule")
    if not isfinite(float(z_base)):
        raise ValueError("z_base must be finite")
    unit_codes = {2: "ft", 4: "mm", 6: "m"}
    source_unit = unit_codes.get(feature.source_units_code)
    if source_unit is not None and source_unit != rule.linear_unit:
        raise ValueError(f"DXF drawing units {source_unit} conflict with explicit rule units {rule.linear_unit}")
    elevation = float(feature.source_geometry.get("elevation", 0.0))
    extrusion = tuple(float(v) for v in feature.source_geometry.get("extrusion", (0.0, 0.0, 1.0)))
    if len(extrusion) != 3 or not all(isfinite(v) for v in extrusion):
        raise ValueError("DXF extrusion must be a finite XYZ vector")
    if any(abs(a-b) > 1e-9 for a,b in zip(extrusion, (0.0, 0.0, 1.0))):
        raise ValueError("only world-XY DXF polylines are supported; transformed OCS needs a dedicated adapter")
    if not isfinite(elevation): raise ValueError("DXF elevation must be finite")
    vertices = feature.source_geometry.get("vertices") or ()
    if len(vertices) < 2:
        raise ValueError("wall centreline requires at least two vertices")
    xy = []
    for vertex in vertices:
        if len(vertex) < 5:
            raise ValueError("DXF LWPOLYLINE vertex tuple must preserve x,y,start-width,end-width,bulge")
        x, y, _start_width, _end_width, bulge = map(float, vertex[:5])
        if not all(isfinite(v) for v in (x, y, bulge)):
            raise ValueError("wall centreline contains non-finite coordinates")
        if abs(bulge) > 1e-12:
            raise ValueError("bulged wall centreline segments require curve-aware reconstruction")
        xy.append((x, y))
    if len(set(xy)) < 2:
        raise ValueError("wall centreline has zero length")
    try:
        from shapely.geometry import LineString
    except ImportError as exc:
        raise RuntimeError("wall BREP reconstruction requires optional dependency shapely") from exc
    line = LineString(xy)
    if not line.is_valid or line.length <= 1e-12:
        raise ValueError("wall centreline is invalid or degenerate")
    footprint = line.buffer(rule.wall_thickness / 2.0, cap_style="flat", join_style="mitre")
    if footprint.geom_type != "Polygon" or not footprint.is_valid or footprint.area <= 0:
        raise ValueError("wall footprint is not one valid simple polygon")
    if len(footprint.interiors):
        raise ValueError("wall footprint holes are not supported by this reconstruction method")
    if adapter is None:
        from ..adapters.opencascade import OpenCascadeAdapter
        adapter = OpenCascadeAdapter(linear_unit="mm")
    to_mm = {"mm": 1.0, "m": 1000.0, "ft": 304.8}[rule.linear_unit]
    polygon_mm = [(float(x) * to_mm, float(y) * to_mm) for x, y in list(footprint.exterior.coords)[:-1]]
    shape = adapter.make_prism_from_polygon_xy(polygon_mm,
        height=float(rule.wall_height) * to_mm, z_base=(float(z_base) + elevation) * to_mm)
    report = adapter.inspect(shape)
    if not report.valid or report.solids != 1 or report.volume is None or report.volume <= 0:
        raise RuntimeError("reconstructed wall did not produce one valid solid")
    return WallSolidResult(feature, shape, report, float(footprint.area), float(line.length), rule.linear_unit)


def record_wall_solid_in_document(result: WallSolidResult, document, *, body_id: str,
                                 source_refs: tuple[str, ...],
                                 engineering_element_id: str | None = None):
    """Store an explicit DXF-derived wall BREP in the native SolidDocument history.

    The source-to-kernel unit conversion was performed by reconstruct_wall_solid;
    this adapter records both source metadata and the mm BREP in the same lineage.
    """
    if not isinstance(result, WallSolidResult):
        raise TypeError("result must be a WallSolidResult")
    parameters = {
        "cad_feature_id": result.feature.feature_id,
        "source_path": result.feature.source_path,
        "source_handle": result.feature.source_handle,
        "source_layer": result.feature.source_layer,
        "source_entity_type": result.feature.source_entity_type,
        "semantic_kind": result.feature.semantic_kind,
        "ifc_class": result.feature.ifc_class,
        "source_linear_unit": result.linear_unit,
        "kernel_linear_unit": "mm",
        "source_centerline_length": float(result.source_length),
        "source_footprint_area": float(result.footprint_area),
        "source_geometry": dict(result.feature.source_geometry),
        "semantic_properties": dict(result.feature.properties),
    }
    return document.add_native_shape(body_id, result.feature.feature_id, result.shape,
        operation="dxf_wall_solid_reconstruction", parameters=parameters,
        source_refs=source_refs, engineering_element_id=engineering_element_id)
