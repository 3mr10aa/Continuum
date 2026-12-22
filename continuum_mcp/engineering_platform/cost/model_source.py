"""Normalise the Continuum unified/BIM model into measured facts for cost and 4D.

The cost system never reads application files directly. It reads one normalised
view built here, from a ``BIMModel`` (``continuum-bim/1``), a
``UnifiedEngineeringProject`` or an equivalent plain mapping. Every number that
reaches a quantity keeps its provenance: which property, which unit, which
element, which source reference.

Missing data stays missing. Nothing is defaulted to zero and no dimension is
invented: an element without a usable dimension is reported as a finding by the
take-off engine instead of being measured by assumption.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from ..core.contracts import canonical_digest
from ..core.foundation import Dimension

__all__ = [
    "MODEL_LENGTH_FACTORS",
    "Dimensions",
    "GeometryMeasures",
    "MaterialLayer",
    "ElementSnapshot",
    "ModelView",
    "ModelSourceError",
    "build_model_view",
    "measures_from_solid_document",
]


class ModelSourceError(ValueError):
    """The supplied model cannot be read without guessing."""


# Length unit -> metres. Only explicitly known units are accepted; a unit that
# is not listed raises instead of being assumed to be metres.
MODEL_LENGTH_FACTORS: dict[str, float] = {
    "m": 1.0, "meter": 1.0, "metre": 1.0, "meters": 1.0, "metres": 1.0,
    "mm": 1e-3, "millimeter": 1e-3, "millimetre": 1e-3,
    "cm": 1e-2, "centimeter": 1e-2, "centimetre": 1e-2,
    "km": 1e3, "ft": 0.3048, "foot": 0.3048, "feet": 0.3048,
    "in": 0.0254, "inch": 0.0254, "inches": 0.0254,
    "us_survey_ft": 1200.0 / 3937.0,
}

_LENGTH = Dimension(length=1)
_AREA = Dimension(length=2)
_VOLUME = Dimension(length=3)
_MASS = Dimension(mass=1)

_DIMENSION_NAMES = {_LENGTH: "length", _AREA: "area", _VOLUME: "volume", _MASS: "mass"}

# Canonical dimension property names, in order of preference. IFC Qto_* names
# come first because they are the standard place a take-off quantity is stored.
_LENGTH_PROPERTIES = ("Length", "Width", "Height", "Depth", "Thickness", "Perimeter",
                      "CrossSectionHeight", "CrossSectionWidth", "BarLength")
_AREA_PROPERTIES = ("NetSideArea", "GrossSideArea", "NetArea", "GrossArea",
                    "NetFootprintArea", "GrossFootprintArea", "CrossSectionArea", "Area")
_VOLUME_PROPERTIES = ("NetVolume", "GrossVolume", "Volume")


def _length_factor(unit: str) -> float:
    key = str(unit).strip().lower()
    if key not in MODEL_LENGTH_FACTORS:
        raise ModelSourceError(f"unknown model length unit: {unit!r}")
    return MODEL_LENGTH_FACTORS[key]


def _dimension_power(dimension: Dimension) -> int:
    for candidate, name in _DIMENSION_NAMES.items():
        if dimension == candidate:
            return {"length": 1, "area": 2, "volume": 3, "mass": 0}[name]
    return -1


@dataclass(frozen=True)
class Dimensions:
    """Dimensions in SI metres (areas m2, volumes m3). ``None`` means not supplied."""

    length_m: float | None = None
    width_m: float | None = None
    height_m: float | None = None
    depth_m: float | None = None
    thickness_m: float | None = None
    net_area_m2: float | None = None
    gross_area_m2: float | None = None
    net_volume_m3: float | None = None
    gross_volume_m3: float | None = None
    provenance: Mapping[str, str] = field(default_factory=dict)

    def get(self, name: str) -> float | None:
        return getattr(self, name, None)

    @property
    def has_plan_area(self) -> bool:
        return self.net_area_m2 is not None or self.gross_area_m2 is not None

    @property
    def area_m2(self) -> float | None:
        return self.net_area_m2 if self.net_area_m2 is not None else self.gross_area_m2

    @property
    def volume_m3(self) -> float | None:
        if self.net_volume_m3 is not None:
            return self.net_volume_m3
        if self.gross_volume_m3 is not None:
            return self.gross_volume_m3
        if self.length_m is not None and self.width_m is not None and self.depth_m is not None:
            return self.length_m * self.width_m * self.depth_m
        if self.length_m is not None and self.width_m is not None and self.height_m is not None:
            return self.length_m * self.width_m * self.height_m
        if self.area_m2 is not None and self.thickness_m is not None:
            return self.area_m2 * self.thickness_m
        return None

    def as_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if k != "provenance" and v is not None}


@dataclass(frozen=True)
class GeometryMeasures:
    """Measures produced by a geometry kernel (BREP), already in SI units.

    ``formwork_area_m2`` is only populated by a producer that classifies which
    faces are contact faces; a total surface area is not formwork and is never
    substituted for it.
    """

    volume_m3: float | None = None
    total_surface_area_m2: float | None = None
    formwork_area_m2: float | None = None
    footprint_area_m2: float | None = None
    computed_by: str = ""
    evidence_ref: str = ""

    def __post_init__(self):
        for name in ("volume_m3", "total_surface_area_m2", "formwork_area_m2", "footprint_area_m2"):
            value = getattr(self, name)
            if value is not None and (not math.isfinite(value) or value < 0):
                raise ModelSourceError(f"geometry measure {name} must be finite and non-negative")
        if not self.computed_by:
            raise ModelSourceError("geometry measures require the name of the producing kernel")

    def as_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v not in (None, "")}


@dataclass(frozen=True)
class MaterialLayer:
    material_id: str
    name: str
    category: str
    role: str = "primary"
    thickness_m: float | None = None
    volume_fraction: float | None = None

    @property
    def is_insulation(self) -> bool:
        return "insulat" in self.category.lower() or "insulat" in self.name.lower() or self.role == "insulation"

    @property
    def is_steel(self) -> bool:
        return "steel" in self.category.lower() or "reinforc" in self.category.lower() or self.role == "reinforcement"


@dataclass(frozen=True)
class ElementSnapshot:
    element_id: str
    name: str
    ifc_class: str
    type_name: str
    discipline: str
    predefined_type: str
    storey_id: str | None
    storey_name: str | None
    properties: Mapping[str, Any]
    property_units: Mapping[str, str]
    materials: tuple[MaterialLayer, ...]
    dimensions: Dimensions
    geometry: GeometryMeasures | None
    source_refs: tuple[str, ...]
    external_ids: Mapping[str, str] = field(default_factory=dict)

    def prop(self, name: str, default: Any = None) -> Any:
        """Case-insensitive property lookup, bare name first then ``Pset.Name``."""
        if name in self.properties:
            return self.properties[name]
        lowered = name.lower()
        for key, value in self.properties.items():
            if key.lower() == lowered:
                return value
            if key.lower().split(".")[-1] == lowered:
                return value
        return default

    def number(self, name: str) -> float | None:
        value = self.prop(name)
        if isinstance(value, bool) or value is None:
            return None
        if isinstance(value, (int, float)) and math.isfinite(float(value)):
            return float(value)
        return None

    def material_by_category(self, *categories: str) -> MaterialLayer | None:
        wanted = {c.lower() for c in categories}
        for layer in self.materials:
            if layer.category.lower() in wanted:
                return layer
        return None

    @property
    def concrete_grade(self) -> str | None:
        """Concrete grade as written by the model (e.g. ``C30``), never inferred."""
        for layer in self.materials:
            if "concret" in layer.category.lower() or "concret" in layer.name.lower():
                grade = _extract_grade(layer.name)
                return grade or layer.name
        for key in ("Grade", "ConcreteGrade", "StrengthClass"):
            value = self.prop(key)
            if isinstance(value, str) and value.strip():
                return _extract_grade(value) or value.strip()
        return None

    @property
    def steel_grade(self) -> str | None:
        for layer in self.materials:
            if layer.is_steel:
                return _extract_grade(layer.name) or layer.name
        return None


_GRADE_PATTERN = re.compile(r"\b([CB])\s?-?(\d{2,3})([A-Za-z])?\b")


def _extract_grade(text: str) -> str | None:
    match = _GRADE_PATTERN.search(text or "")
    if not match:
        return None
    suffix = (match.group(3) or "").upper()
    return f"{match.group(1).upper()}{match.group(2)}{suffix}"


class ModelView:
    """Read-only view of one model revision with the relationships cost work needs."""

    def __init__(self, *, project_id: str, units: str, elements: Mapping[str, ElementSnapshot],
                 hosts: Mapping[str, tuple[str, ...]], fills: Mapping[str, tuple[str, ...]],
                 schema: str, digest: str, source_count: int = 0):
        self.project_id = project_id
        self.units = units
        self.elements = dict(elements)
        self._hosts = {k: tuple(v) for k, v in hosts.items()}
        self._fills = {k: tuple(v) for k, v in fills.items()}
        self.schema = schema
        self.digest = digest
        self.source_count = source_count

    def hosted_openings(self, element_id: str) -> tuple[ElementSnapshot, ...]:
        return tuple(self.elements[oid] for oid in self._hosts.get(element_id, ()) if oid in self.elements)

    def hosting_element(self, element_id: str) -> ElementSnapshot | None:
        for host_id in self._fills.get(element_id, ()):
            if host_id in self.elements:
                return self.elements[host_id]
        return None

    def by_class(self, *ifc_classes: str) -> tuple[ElementSnapshot, ...]:
        wanted = {c.lower() for c in ifc_classes}
        return tuple(e for e in self.sorted_elements() if e.ifc_class.lower() in wanted)

    def sorted_elements(self) -> tuple[ElementSnapshot, ...]:
        return tuple(self.elements[k] for k in sorted(self.elements))

    def storeys(self) -> tuple[str, ...]:
        names = {e.storey_name for e in self.elements.values() if e.storey_name}
        return tuple(sorted(names))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "project_id": self.project_id,
            "units": self.units,
            "digest": self.digest,
            "element_count": len(self.elements),
            "source_count": self.source_count,
        }


def _property_value(value: Any, unit_power: int, model_factor: float) -> tuple[float | str | bool | None, str]:
    """Return the SI value and the unit text for one property value."""
    if isinstance(value, bool):
        return value, ""
    if isinstance(value, str):
        return value, ""
    if hasattr(value, "si_value") and hasattr(value, "dimension"):
        dimension = value.dimension
        power = _dimension_power(dimension)
        if power == 0:  # mass
            return float(value.si_value), "kg"
        if power < 0:  # not a base dimension this system measures with
            return float(value.si_value), str(getattr(value, "unit", ""))
        return float(value.si_value), {1: "m", 2: "m2", 3: "m3"}[power]
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise ModelSourceError("property value is not finite")
        if unit_power == 0:
            return float(value), ""
        return float(value) * (model_factor ** unit_power), {1: "m", 2: "m2", 3: "m3"}[unit_power] + " (model unit)"
    return None, ""


def _flatten_properties(property_sets: Mapping[str, Mapping[str, Any]], model_factor: float
                        ) -> tuple[dict[str, Any], dict[str, str]]:
    values: dict[str, Any] = {}
    units: dict[str, str] = {}
    for set_name in sorted(property_sets):
        for prop_name in sorted(property_sets[set_name]):
            raw = property_sets[set_name][prop_name]
            if raw is None:
                continue
            # Decide the dimensional power from the canonical name so a plain
            # number is interpreted in the model's own unit system.
            power = 0
            lower = prop_name.lower()
            if lower in {p.lower() for p in _AREA_PROPERTIES} or lower.endswith("area"):
                power = 2
            elif lower in {p.lower() for p in _VOLUME_PROPERTIES} or lower.endswith("volume"):
                power = 3
            elif lower in {p.lower() for p in _LENGTH_PROPERTIES} or lower.endswith(("length", "width", "height", "depth", "thickness")):
                power = 1
            value, unit_text = _property_value(raw, power, model_factor)
            if value is None:
                continue
            qualified = f"{set_name}.{prop_name}"
            values[qualified] = value
            values.setdefault(prop_name, value)
            if unit_text:
                units[qualified] = unit_text
                units.setdefault(prop_name, unit_text)
    return values, units


def _pick_dimension(properties: Mapping[str, Any], names: Iterable[str]) -> tuple[float | None, str | None]:
    for name in names:
        lowered = name.lower()
        for key, value in properties.items():
            if "." in key:
                continue
            if key.lower() == lowered and isinstance(value, (int, float)) and not isinstance(value, bool):
                return float(value), key
    return None, None


def _dimensions_from_properties(properties: Mapping[str, Any], units: Mapping[str, str]) -> Dimensions:
    length, length_key = _pick_dimension(properties, ("Length", "BarLength"))
    width, width_key = _pick_dimension(properties, ("Width",))
    height, height_key = _pick_dimension(properties, ("Height",))
    depth, depth_key = _pick_dimension(properties, ("Depth",))
    thickness, thickness_key = _pick_dimension(properties, ("Thickness",))
    net_area, net_area_key = _pick_dimension(properties, ("NetArea", "Area"))
    gross_area, gross_area_key = _pick_dimension(properties, ("GrossArea", "GrossFootprintArea", "NetFootprintArea"))
    net_volume, net_volume_key = _pick_dimension(properties, ("NetVolume", "Volume"))
    gross_volume, gross_volume_key = _pick_dimension(properties, ("GrossVolume",))
    provenance = {}
    for field_name, key in (("length_m", length_key), ("width_m", width_key), ("height_m", height_key),
                            ("depth_m", depth_key), ("thickness_m", thickness_key),
                            ("net_area_m2", net_area_key), ("gross_area_m2", gross_area_key),
                            ("net_volume_m3", net_volume_key), ("gross_volume_m3", gross_volume_key)):
        if key is not None:
            unit = units.get(key, "")
            provenance[field_name] = f"property {key}" + (f" [{unit}]" if unit else "")
    return Dimensions(length, width, height, depth, thickness, net_area, gross_area,
                      net_volume, gross_volume, provenance)


def _storey_of(spatial: Mapping[str, Any], container_id: str | None) -> tuple[str | None, str | None]:
    current = container_id
    seen = set()
    while current and current not in seen:
        seen.add(current)
        container = spatial.get(current)
        if container is None:
            return current, None
        kind = getattr(container.kind, "value", container.kind)
        if kind == "storey":
            return container.id, container.name
        current = container.parent_id
    return None, None


def _materials_for(model: Any, element_id: str) -> tuple[MaterialLayer, ...]:
    layers: list[MaterialLayer] = []
    for assignment in getattr(model, "material_assignments", ()) or ():
        if assignment.element_id != element_id:
            continue
        material = model.materials.get(assignment.material_id)
        if material is None:
            continue
        thickness = None
        if assignment.thickness is not None:
            thickness = float(assignment.thickness.si_value)
        layers.append(MaterialLayer(material.id, material.name, material.category,
                                    assignment.role, thickness, assignment.volume_fraction))
    layers.sort(key=lambda l: (l.role != "primary", l.name))
    return tuple(layers)


def _element_from_bim(model: Any, element: Any, model_factor: float,
                      geometry_measures: Mapping[str, GeometryMeasures] | None) -> ElementSnapshot:
    type_def = model.types.get(element.type_id)
    properties, units = _flatten_properties(element.property_sets, model_factor)
    storey_id, storey_name = _storey_of(model.spatial, element.spatial_container_id)
    measures = None
    if geometry_measures:
        measures = geometry_measures.get(element.id) or geometry_measures.get(element.geometry_ref or "")
    return ElementSnapshot(
        element_id=element.id,
        name=element.name,
        ifc_class=getattr(type_def, "ifc_class", "") or "",
        type_name=getattr(type_def, "name", element.type_id),
        discipline=getattr(type_def, "discipline", "") or "",
        predefined_type=getattr(type_def, "predefined_type", "NOTDEFINED"),
        storey_id=storey_id,
        storey_name=storey_name,
        properties=properties,
        property_units=units,
        materials=_materials_for(model, element.id),
        dimensions=_dimensions_from_properties(properties, units),
        geometry=measures,
        source_refs=tuple(element.source_refs),
        external_ids=dict(element.external_ids),
    )


def _mapping_model(model: Mapping[str, Any], model_factor: float,
                   geometry_measures: Mapping[str, GeometryMeasures] | None) -> ModelView:
    elements: dict[str, ElementSnapshot] = {}
    for raw in model.get("elements", ()):
        element_id = str(raw.get("id", "")).strip()
        if not element_id:
            raise ModelSourceError("mapping model element is missing an id")
        if element_id in elements:
            raise ModelSourceError(f"duplicate element id in mapping model: {element_id}")
        properties, units = _flatten_properties(raw.get("property_sets", {}) or {}, model_factor)
        for key, value in (raw.get("properties") or {}).items():
            power = 2 if key.lower().endswith("area") else 3 if key.lower().endswith("volume") else 1 if key.lower().endswith(
                ("length", "width", "height", "depth", "thickness")) else 0
            converted, unit_text = _property_value(value, power, model_factor)
            if converted is None:
                continue
            properties[key] = converted
            if unit_text:
                units[key] = unit_text
        layers = tuple(
            MaterialLayer(str(m.get("id") or m.get("name") or "material"),
                          str(m.get("name", "")), str(m.get("category", "")),
                          str(m.get("role", "primary")),
                          float(m["thickness_m"]) if m.get("thickness_m") is not None else None)
            for m in raw.get("materials", ())
        )
        measures = None
        if geometry_measures:
            measures = geometry_measures.get(element_id) or geometry_measures.get(str(raw.get("geometry_ref") or ""))
        if measures is None and raw.get("geometry_measures"):
            payload = dict(raw["geometry_measures"])
            measures = GeometryMeasures(**payload)
        elements[element_id] = ElementSnapshot(
            element_id=element_id,
            name=str(raw.get("name", element_id)),
            ifc_class=str(raw.get("ifc_class", "")),
            type_name=str(raw.get("type_name", raw.get("ifc_class", ""))),
            discipline=str(raw.get("discipline", "")),
            predefined_type=str(raw.get("predefined_type", "NOTDEFINED")),
            storey_id=raw.get("storey_id"),
            storey_name=raw.get("storey_name") or raw.get("storey"),
            properties=properties,
            property_units=units,
            materials=layers,
            dimensions=_dimensions_from_properties(properties, units),
            geometry=measures,
            source_refs=tuple(raw.get("source_refs", ())),
            external_ids=dict(raw.get("external_ids", {}) or {}),
        )
    hosts: dict[str, list[str]] = {}
    fills: dict[str, list[str]] = {}
    for rel in model.get("relationships", ()):
        relation = str(rel.get("relation", "")).lower()
        source, target = str(rel.get("source", "")), str(rel.get("target", ""))
        if relation == "hosts":
            hosts.setdefault(source, []).append(target)
            fills.setdefault(target, []).append(source)
        elif relation == "fills":
            fills.setdefault(source, []).append(target)
    digest = canonical_digest({"project_id": model.get("project_id"), "elements": sorted(elements),
                               "relationships": model.get("relationships", [])})
    return ModelView(project_id=str(model.get("project_id", "")), units=str(model.get("units", "m")),
                     elements=elements, hosts=hosts, fills=fills, schema="continuum-cost-model/1", digest=digest)


def build_model_view(model: Any, *, geometry_measures: Mapping[str, GeometryMeasures] | None = None) -> ModelView:
    """Build the cost view from a BIMModel, a UnifiedEngineeringProject or a mapping."""
    if model is None:
        raise ModelSourceError("a model is required")
    bim = getattr(model, "bim", None)
    if bim is not None and hasattr(bim, "elements"):
        model = bim
    if hasattr(model, "elements") and hasattr(model, "units") and not isinstance(model, Mapping):
        model_factor = _length_factor(model.units)
        elements = {eid: _element_from_bim(model, element, model_factor, geometry_measures)
                    for eid, element in model.elements.items()}
        hosts: dict[str, list[str]] = {}
        fills: dict[str, list[str]] = {}
        for relationship in getattr(model, "relationships", ()) or ():
            relation = getattr(relationship.relation, "value", relationship.relation)
            if relation == "hosts":
                hosts.setdefault(relationship.source_id, []).append(relationship.target_id)
                fills.setdefault(relationship.target_id, []).append(relationship.source_id)
            elif relation == "fills":
                fills.setdefault(relationship.source_id, []).append(relationship.target_id)
        digest = model.digest() if hasattr(model, "digest") else canonical_digest(sorted(elements))
        return ModelView(project_id=getattr(model, "project_id", ""), units=model.units, elements=elements,
                         hosts=hosts, fills=fills, schema=getattr(model, "schema", "continuum-bim/1"),
                         digest=digest, source_count=len(getattr(model, "source_refs", ()) or ()))
    if isinstance(model, Mapping):
        return _mapping_model(model, _length_factor(model.get("units", "m")), geometry_measures)
    raise ModelSourceError(f"unsupported model type: {type(model).__name__}")


def measures_from_solid_document(document: Any) -> dict[str, GeometryMeasures]:
    """Convert native BREP bodies into per-element geometry measures.

    Volumes come from the kernel's own shape report. Total surface area is kept
    as evidence only; it is not formwork contact area.
    """
    measures: dict[str, GeometryMeasures] = {}
    bodies = getattr(document, "bodies", None)
    if bodies is None:
        raise ModelSourceError("solid document does not expose bodies")
    for body in bodies.values() if isinstance(bodies, Mapping) else bodies:
        element_id = getattr(body, "bim_element_id", None)
        report = getattr(body, "report", None)
        if element_id is None or report is None:
            continue
        volume = getattr(report, "volume", None)
        area = getattr(report, "surface_area", None)
        measures[element_id] = GeometryMeasures(
            volume_m3=(float(volume) / 1e9) if volume is not None else None,
            total_surface_area_m2=(float(area) / 1e6) if area is not None else None,
            computed_by="core.solid_model native BREP shape report (OCCT)",
            evidence_ref=f"solid-body:{getattr(body, 'id', element_id)}",
        )
    return measures
