"""Typed, discipline-neutral BIM semantic core for Continuum.

This module models information *about* building elements independently of any
native authoring application. It supplies explicit element types, property-set
contracts, spatial containment, material assignments, systems, ports and typed
relationships. It deliberately does not claim IFC conformance or infer missing
engineering data.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from math import isfinite
from typing import Any, Iterable, Mapping

from .contracts import canonical_digest
from .foundation import Dimension, QuantityValue, UnitDefinition, UnitRegistry, SpatialPoint


class PortDomain(str, Enum):
    ELECTRICAL = "electrical"
    HYDRONIC = "hydronic"
    DOMESTIC_WATER = "domestic_water"
    DRAINAGE = "drainage"
    VENTILATION = "ventilation"
    FIRE_PROTECTION = "fire_protection"
    DATA = "data"
    CONTROL = "control"
    STRUCTURAL = "structural"


class PortDirection(str, Enum):
    IN = "in"
    OUT = "out"
    BIDIRECTIONAL = "bidirectional"


class SpatialKind(str, Enum):
    SITE = "site"
    BUILDING = "building"
    STOREY = "storey"
    SPACE = "space"
    ZONE = "zone"


_ALLOWED_VALUE_KINDS = {"text", "number", "integer", "boolean", "enum", "quantity", "reference"}
_ALLOWED_RELATIONS = {"aggregates", "hosts", "fills", "supports", "serves", "controls", "references", "connected_to"}


def _required_id(value: str, label: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} is required")


def _finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(float(value))


@dataclass(frozen=True)
class PropertyDefinition:
    name: str
    value_kind: str
    required: bool = False
    unit: str | None = None
    dimension: Dimension | None = None
    minimum: float | None = None
    maximum: float | None = None
    allowed_values: tuple[str, ...] = ()
    reference_kind: str | None = None

    def __post_init__(self):
        _required_id(self.name, "property name")
        if self.value_kind not in _ALLOWED_VALUE_KINDS:
            raise ValueError(f"unsupported property value kind: {self.value_kind}")
        if self.minimum is not None and not _finite_number(self.minimum):
            raise ValueError("property minimum must be a finite number")
        if self.maximum is not None and not _finite_number(self.maximum):
            raise ValueError("property maximum must be a finite number")
        if (self.minimum is not None or self.maximum is not None) and self.value_kind not in {"number", "integer", "quantity"}:
            raise ValueError("minimum/maximum are only valid for numeric or quantity properties")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("property minimum cannot exceed maximum")
        if self.dimension is not None and not isinstance(self.dimension, Dimension):
            raise ValueError("property dimension must be a Dimension")
        if self.value_kind == "quantity" and not (self.unit or self.dimension):
            raise ValueError("quantity property requires a unit or dimension")
        if self.value_kind != "quantity" and (self.unit is not None or self.dimension is not None):
            raise ValueError("unit and dimension are only valid for quantity properties")
        if self.value_kind == "enum" and not self.allowed_values:
            raise ValueError("enum property requires allowed_values")
        if self.value_kind != "enum" and self.allowed_values:
            raise ValueError("allowed_values are only valid for enum properties")
        if self.value_kind == "reference" and self.reference_kind not in {"element", "type", "material", "system", "spatial"}:
            raise ValueError("reference property requires a supported reference_kind")
        if self.value_kind != "reference" and self.reference_kind is not None:
            raise ValueError("reference_kind is only valid for reference properties")


@dataclass(frozen=True)
class PropertySetDefinition:
    id: str
    name: str
    properties: tuple[PropertyDefinition, ...]

    def __post_init__(self):
        _required_id(self.id, "property-set definition id")
        _required_id(self.name, "property-set definition name")
        names = [p.name for p in self.properties]
        if len(names) != len(set(names)):
            raise ValueError("property-set definition contains duplicate property names")


@dataclass(frozen=True)
class ElementTypeDefinition:
    id: str
    name: str
    ifc_class: str
    discipline: str
    predefined_type: str = "NOTDEFINED"
    property_set_ids: tuple[str, ...] = ()
    allowed_material_categories: tuple[str, ...] = ()

    def __post_init__(self):
        for value, label in ((self.id, "element type id"), (self.name, "element type name"),
                             (self.ifc_class, "IFC class"), (self.discipline, "discipline")):
            _required_id(value, label)
        if len(self.property_set_ids) != len(set(self.property_set_ids)):
            raise ValueError("element type contains duplicate property-set references")


@dataclass(frozen=True)
class SpatialContainer:
    id: str
    name: str
    kind: SpatialKind
    parent_id: str | None = None
    elevation: QuantityValue | None = None
    external_ids: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self):
        _required_id(self.id, "spatial container id")
        _required_id(self.name, "spatial container name")
        if self.parent_id == self.id:
            raise ValueError("spatial container cannot parent itself")
        if not isinstance(self.kind, SpatialKind):
            raise ValueError("spatial kind must be a SpatialKind value")
        if self.kind == SpatialKind.SITE and self.parent_id is not None:
            raise ValueError("site cannot have a spatial parent")
        if self.elevation is not None:
            if not isinstance(self.elevation, QuantityValue) or self.elevation.dimension != Dimension(length=1):
                raise ValueError("spatial elevation must be a length QuantityValue")
        if any(not k or not v for k, v in self.external_ids.items()):
            raise ValueError("external identifiers must have non-empty keys and values")


@dataclass
class BIMElement:
    id: str
    type_id: str
    name: str
    spatial_container_id: str | None = None
    property_sets: dict[str, dict[str, Any]] = field(default_factory=dict)
    material_ids: tuple[str, ...] = ()
    source_refs: tuple[str, ...] = ()
    geometry_ref: str | None = None
    external_ids: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        for value, label in ((self.id, "BIM element id"), (self.type_id, "element type id"), (self.name, "element name")):
            _required_id(value, label)
        if len(self.material_ids) != len(set(self.material_ids)):
            raise ValueError("element has duplicate material assignments")
        if len(self.source_refs) != len(set(self.source_refs)):
            raise ValueError("element has duplicate source references")
        if any(not k or not v for k, v in self.external_ids.items()):
            raise ValueError("external identifiers must have non-empty keys and values")


@dataclass(frozen=True)
class MaterialDefinition:
    id: str
    name: str
    category: str
    properties: Mapping[str, Any] = field(default_factory=dict)
    source_refs: tuple[str, ...] = ()

    def __post_init__(self):
        for value, label in ((self.id, "material id"), (self.name, "material name"), (self.category, "material category")):
            _required_id(value, label)
        for key, value in self.properties.items():
            _required_id(key, "material property name")
            if isinstance(value, float) and not isfinite(value):
                raise ValueError(f"material property {key} must be finite")
            if not isinstance(value, (str, int, float, bool, QuantityValue)):
                raise TypeError(f"unsupported material property type for {key}")


@dataclass(frozen=True)
class MaterialAssignment:
    element_id: str
    material_id: str
    role: str = "primary"
    thickness: QuantityValue | None = None
    volume_fraction: float | None = None
    layer_index: int | None = None

    def __post_init__(self):
        _required_id(self.element_id, "material assignment element id")
        _required_id(self.material_id, "material assignment material id")
        if self.role not in {"primary", "layer", "coating", "reinforcement", "finish", "insulation"}:
            raise ValueError("unsupported material assignment role")
        if self.thickness is not None:
            if not isinstance(self.thickness, QuantityValue):
                raise ValueError("material thickness must be a QuantityValue")
            if self.thickness.dimension != Dimension(length=1) or self.thickness.si_value <= 0:
                raise ValueError("material thickness must be a positive length quantity")
        if self.role in {"layer", "coating", "finish", "insulation"} and self.thickness is None:
            raise ValueError(f"{self.role} assignment requires thickness")
        if self.role in {"layer", "coating", "finish", "insulation"} and self.layer_index is None:
            raise ValueError(f"{self.role} assignment requires a layer_index")
        if self.layer_index is not None and (not isinstance(self.layer_index, int) or isinstance(self.layer_index, bool) or self.layer_index < 0):
            raise ValueError("layer_index must be a non-negative integer")
        if self.layer_index is not None and self.role not in {"layer", "coating", "finish", "insulation"}:
            raise ValueError("layer_index is only valid for layer-like material assignments")
        if self.volume_fraction is not None and (not _finite_number(self.volume_fraction) or not 0 < self.volume_fraction <= 1):
            raise ValueError("volume_fraction must be a finite number in (0, 1]")


@dataclass(frozen=True)
class Port:
    id: str
    owner_element_id: str
    domain: PortDomain
    direction: PortDirection
    connector: str
    nominal_size: QuantityValue | None = None
    position: SpatialPoint | None = None
    max_connections: int = 1

    def __post_init__(self):
        for value, label in ((self.id, "port id"), (self.owner_element_id, "port owner"), (self.connector, "port connector")):
            _required_id(value, label)
        if self.nominal_size is not None:
            if not isinstance(self.nominal_size, QuantityValue) or self.nominal_size.dimension != Dimension(length=1):
                raise ValueError("port nominal size must be a length QuantityValue")
        if not isinstance(self.domain, PortDomain) or not isinstance(self.direction, PortDirection):
            raise ValueError("port domain and direction must use their declared enums")
        if not isinstance(self.max_connections, int) or isinstance(self.max_connections, bool) or self.max_connections < 1:
            raise ValueError("max_connections must be a positive integer")


@dataclass(frozen=True)
class PortConnection:
    id: str
    first_port_id: str
    second_port_id: str

    def __post_init__(self):
        for value, label in ((self.id, "port connection id"), (self.first_port_id, "first port id"),
                             (self.second_port_id, "second port id")):
            _required_id(value, label)
        if self.first_port_id == self.second_port_id:
            raise ValueError("port cannot connect to itself")


@dataclass(frozen=True)
class SystemDefinition:
    id: str
    name: str
    domain: PortDomain
    element_ids: tuple[str, ...] = ()
    port_ids: tuple[str, ...] = ()
    external_ids: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self):
        _required_id(self.id, "system id")
        _required_id(self.name, "system name")
        if not isinstance(self.domain, PortDomain):
            raise ValueError("system domain must use PortDomain")
        if len(self.element_ids) != len(set(self.element_ids)) or len(self.port_ids) != len(set(self.port_ids)):
            raise ValueError("system contains duplicate members")
        if any(not k or not v for k, v in self.external_ids.items()):
            raise ValueError("system external identifiers must have non-empty keys and values")


@dataclass(frozen=True)
class BIMRelationship:
    source_id: str
    relation: str
    target_id: str
    evidence_refs: tuple[str, ...] = ()

    def __post_init__(self):
        for value, label in ((self.source_id, "relationship source"), (self.relation, "relationship type"),
                             (self.target_id, "relationship target")):
            _required_id(value, label)
        if self.relation not in _ALLOWED_RELATIONS:
            raise ValueError(f"unsupported BIM relationship: {self.relation}")
        if self.source_id == self.target_id:
            raise ValueError("self relationship is not allowed")


class BIMModel:
    """A deterministic in-memory BIM information model with explicit validation.

    All writes should go through add_* methods. The public dictionaries are exposed
    for read compatibility; mutating them directly bypasses revision tracking.
    """

    schema = "continuum-bim/1"

    def __init__(self, project_id: str, *, units: str, horizontal_crs: str, vertical_datum: str,
                 unit_registry: UnitRegistry | None = None):
        for value, label in ((project_id, "project id"), (units, "project units"),
                             (horizontal_crs, "horizontal CRS"), (vertical_datum, "vertical datum")):
            _required_id(value, label)
        self.project_id = project_id
        self.units = units
        self.horizontal_crs = horizontal_crs
        self.vertical_datum = vertical_datum
        self.unit_registry = unit_registry or UnitRegistry()
        self.revision = 0
        self.types: dict[str, ElementTypeDefinition] = {}
        self.property_sets: dict[str, PropertySetDefinition] = {}
        self.spatial: dict[str, SpatialContainer] = {}
        self.elements: dict[str, BIMElement] = {}
        self.materials: dict[str, MaterialDefinition] = {}
        self.material_assignments: list[MaterialAssignment] = []
        self.ports: dict[str, Port] = {}
        self.connections: dict[str, PortConnection] = {}
        self.systems: dict[str, SystemDefinition] = {}
        self.relationships: list[BIMRelationship] = []
        self.source_refs: set[str] = set()
        self.geometry_refs: set[str] = set()
        self.reference_frame_ids: set[str] = set()

    def _touch(self):
        self.revision += 1

    @staticmethod
    def _insert(registry: dict, item, label: str):
        if item.id in registry:
            raise ValueError(f"duplicate {label} id: {item.id}")
        registry[item.id] = item

    def register_source(self, source_id: str):
        _required_id(source_id, "source id")
        if source_id in self.source_refs:
            raise ValueError(f"duplicate source id: {source_id}")
        self.source_refs.add(source_id)
        self._touch()

    def register_reference_frame(self, frame_id: str):
        _required_id(frame_id, "reference frame id")
        if frame_id in self.reference_frame_ids:
            raise ValueError(f"duplicate reference frame id: {frame_id}")
        self.reference_frame_ids.add(frame_id)
        self._touch()

    def register_geometry(self, geometry_id: str):
        _required_id(geometry_id, "geometry id")
        if geometry_id in self.geometry_refs:
            raise ValueError(f"duplicate geometry id: {geometry_id}")
        self.geometry_refs.add(geometry_id)
        self._touch()

    def add_type(self, item: ElementTypeDefinition):
        unknown = set(item.property_set_ids) - set(self.property_sets)
        if unknown:
            raise ValueError(f"element type references unknown property sets: {sorted(unknown)}")
        self._insert(self.types, item, "element type")
        self._touch()

    def add_property_set_definition(self, item: PropertySetDefinition):
        self._insert(self.property_sets, item, "property-set definition")
        self._touch()

    def add_spatial_container(self, item: SpatialContainer):
        self._insert(self.spatial, item, "spatial container")
        self._touch()

    def add_element(self, item: BIMElement):
        if item.type_id not in self.types:
            raise KeyError(f"unknown element type: {item.type_id}")
        if item.spatial_container_id is not None and item.spatial_container_id not in self.spatial:
            raise KeyError(f"unknown spatial container: {item.spatial_container_id}")
        unknown_sources = set(item.source_refs) - self.source_refs
        if unknown_sources:
            raise ValueError(f"unknown element source references: {sorted(unknown_sources)}")
        if item.geometry_ref is not None and item.geometry_ref not in self.geometry_refs:
            raise ValueError(f"unknown geometry reference: {item.geometry_ref}")
        if set(item.material_ids) - set(self.materials):
            raise ValueError(f"unknown element material references: {sorted(set(item.material_ids) - set(self.materials))}")
        self._insert(self.elements, item, "element")
        self._touch()

    def replace_element(self, item: BIMElement) -> None:
        if item.id not in self.elements:
            raise KeyError(f"unknown BIM element: {item.id}")
        if item.type_id not in self.types:
            raise KeyError(f"unknown element type: {item.type_id}")
        if item.spatial_container_id is not None and item.spatial_container_id not in self.spatial:
            raise KeyError(f"unknown spatial container: {item.spatial_container_id}")
        if set(item.source_refs) - self.source_refs:
            raise ValueError("replacement element references unknown sources")
        if item.geometry_ref is not None and item.geometry_ref not in self.geometry_refs:
            raise ValueError("replacement element references unknown geometry")
        if set(item.material_ids) - set(self.materials):
            raise ValueError("replacement element references unknown materials")
        self.elements[item.id] = item
        self._touch()

    def set_element_property(self, element_id: str, property_set_id: str, property_name: str, value: Any) -> None:
        element = self.elements.get(element_id)
        if element is None:
            raise KeyError(f"unknown BIM element: {element_id}")
        _required_id(property_set_id, "property set id")
        _required_id(property_name, "property name")
        updated_sets = {key: dict(values) for key, values in element.property_sets.items()}
        updated_sets.setdefault(property_set_id, {})[property_name] = value
        self.elements[element_id] = replace(element, property_sets=updated_sets)
        self._touch()

    def set_element_spatial_container(self, element_id: str, spatial_container_id: str | None) -> None:
        element = self.elements.get(element_id)
        if element is None:
            raise KeyError(f"unknown BIM element: {element_id}")
        if spatial_container_id is not None and spatial_container_id not in self.spatial:
            raise KeyError(f"unknown spatial container: {spatial_container_id}")
        self.elements[element_id] = replace(element, spatial_container_id=spatial_container_id)
        self._touch()

    def add_material(self, item: MaterialDefinition):
        unknown_sources = set(item.source_refs) - self.source_refs
        if unknown_sources:
            raise ValueError(f"unknown material source references: {sorted(unknown_sources)}")
        self._insert(self.materials, item, "material")
        self._touch()

    def assign_material(self, assignment: MaterialAssignment):
        if assignment.element_id not in self.elements or assignment.material_id not in self.materials:
            raise KeyError("material assignment requires an existing element and material")
        if assignment not in self.material_assignments:
            self.material_assignments.append(assignment)
            self._touch()
        else:
            raise ValueError("duplicate material assignment")

    def add_port(self, item: Port):
        if item.owner_element_id not in self.elements:
            raise KeyError(f"unknown port owner element: {item.owner_element_id}")
        if item.position is not None and item.position.frame_id not in self.reference_frame_ids:
            raise ValueError(f"port position references an unknown frame: {item.position.frame_id}")
        self._insert(self.ports, item, "port")
        self._touch()

    def connect_ports(self, item: PortConnection):
        if item.first_port_id not in self.ports or item.second_port_id not in self.ports:
            raise KeyError("port connection endpoint does not exist")
        self._insert(self.connections, item, "port connection")
        self._touch()

    def add_system(self, item: SystemDefinition):
        if set(item.element_ids) - set(self.elements):
            raise KeyError("system references an unknown element")
        if set(item.port_ids) - set(self.ports):
            raise KeyError("system references an unknown port")
        self._insert(self.systems, item, "system")
        self._touch()

    def add_relationship(self, item: BIMRelationship):
        if item.source_id not in self.elements or item.target_id not in self.elements:
            raise KeyError("BIM relationship endpoint does not exist")
        unknown_evidence = set(item.evidence_refs) - self.source_refs
        if unknown_evidence:
            raise ValueError(f"BIM relationship references unknown evidence: {sorted(unknown_evidence)}")
        if item in self.relationships:
            raise ValueError("duplicate BIM relationship")
        self.relationships.append(item)
        self._touch()

    def _validate_property_value(self, element: BIMElement, prop: PropertyDefinition, value: Any,
                                 errors: list[dict[str, str]]):
        subject = f"{element.id}:{prop.name}"
        valid = True
        if prop.value_kind == "text":
            valid = isinstance(value, str)
        elif prop.value_kind == "number":
            valid = _finite_number(value)
        elif prop.value_kind == "integer":
            valid = isinstance(value, int) and not isinstance(value, bool)
        elif prop.value_kind == "boolean":
            valid = isinstance(value, bool)
        elif prop.value_kind == "enum":
            valid = isinstance(value, str) and value in prop.allowed_values
        elif prop.value_kind == "quantity":
            valid = isinstance(value, QuantityValue)
            if valid:
                try:
                    registered = self.unit_registry.get(value.unit)
                    actual = value.registry.get(value.unit)
                    valid = (registered.dimension == actual.dimension and
                             abs(registered.to_si - actual.to_si) <= max(1e-15, abs(registered.to_si) * 1e-12))
                except ValueError:
                    valid = False
            if valid:
                expected = prop.dimension
                if prop.unit is not None:
                    try:
                        expected = self.unit_registry.get(prop.unit).dimension
                    except ValueError:
                        valid = False
                valid = valid and (expected is None or value.dimension == expected)
        elif prop.value_kind == "reference":
            valid = isinstance(value, str)
            if valid and prop.reference_kind == "element":
                valid = value in self.elements
            elif valid and prop.reference_kind == "type":
                valid = value in self.types
            elif valid and prop.reference_kind == "material":
                valid = value in self.materials
            elif valid and prop.reference_kind == "system":
                valid = value in self.systems
            elif valid and prop.reference_kind == "spatial":
                valid = value in self.spatial
        if valid and prop.minimum is not None:
            numeric = value.si_value if isinstance(value, QuantityValue) else value
            valid = _finite_number(numeric) and float(numeric) >= prop.minimum
        if valid and prop.maximum is not None:
            numeric = value.si_value if isinstance(value, QuantityValue) else value
            valid = _finite_number(numeric) and float(numeric) <= prop.maximum
        if not valid:
            errors.append({"code": "PROPERTY_VALUE_INVALID", "subject": subject,
                           "message": f"Property '{prop.name}' does not satisfy its declared {prop.value_kind} contract."})

    @staticmethod
    def _cycle_nodes(adjacency: Mapping[str, list[str]]) -> set[str]:
        color: dict[str, int] = {}
        cyclic: set[str] = set()
        for start in sorted(adjacency):
            if color.get(start, 0):
                continue
            color[start] = 1
            stack: list[tuple[str, Any]] = [(start, iter(adjacency.get(start, ())))]
            while stack:
                node, children = stack[-1]
                try:
                    child = next(children)
                except StopIteration:
                    color[node] = 2
                    stack.pop()
                    continue
                state = color.get(child, 0)
                if state == 1:
                    cyclic.add(child)
                    cyclic.add(node)
                elif state == 0:
                    color[child] = 1
                    stack.append((child, iter(adjacency.get(child, ()))))
        return cyclic

    def validate(self) -> dict[str, Any]:
        errors: list[dict[str, str]] = []

        def check_quantity(value: Any, subject: str) -> None:
            if isinstance(value, QuantityValue):
                try:
                    expected = self.unit_registry.get(value.unit)
                    actual = value.registry.get(value.unit)
                    if (expected.dimension != actual.dimension or
                            abs(expected.to_si - actual.to_si) > max(1e-15, abs(expected.to_si) * 1e-12)):
                        raise ValueError("unit definition conflict")
                except ValueError:
                    errors.append({"code": "QUANTITY_UNIT_UNREGISTERED_OR_CONFLICTING", "subject": subject,
                                   "message": f"unit {value.unit!r} is not identically registered in this BIM model"})
            elif isinstance(value, Mapping):
                for key, nested in value.items():
                    check_quantity(nested, f"{subject}:{key}")
            elif isinstance(value, (list, tuple)):
                for index, nested in enumerate(value):
                    check_quantity(nested, f"{subject}:{index}")
        for spatial_item in self.spatial.values():
            check_quantity(spatial_item.elevation, f"spatial:{spatial_item.id}:elevation")
        for material in self.materials.values():
            check_quantity(material.properties, f"material:{material.id}")
        for element in self.elements.values():
            check_quantity(element.property_sets, f"element:{element.id}:property_sets")
        for assignment in self.material_assignments:
            check_quantity(assignment.thickness, f"material_assignment:{assignment.element_id}:{assignment.material_id}")
        for port in self.ports.values():
            check_quantity(port.nominal_size, f"port:{port.id}:nominal_size")
        # Property-set contracts and type references.
        for definition in self.property_sets.values():
            for prop in definition.properties:
                if prop.value_kind == "quantity" and prop.unit is not None:
                    try:
                        registered_dimension = self.unit_registry.get(prop.unit).dimension
                        if prop.dimension is not None and prop.dimension != registered_dimension:
                            errors.append({"code": "PROPERTY_DEFINITION_DIMENSION_MISMATCH",
                                           "subject": f"{definition.id}:{prop.name}",
                                           "message": f"declared dimension does not match unit {prop.unit}"})
                    except ValueError:
                        errors.append({"code": "PROPERTY_DEFINITION_UNIT_UNKNOWN",
                                       "subject": f"{definition.id}:{prop.name}",
                                       "message": prop.unit})
        for type_def in self.types.values():
            for set_id in type_def.property_set_ids:
                if set_id not in self.property_sets:
                    errors.append({"code": "TYPE_PROPERTY_SET_MISSING", "subject": type_def.id, "message": set_id})
        for element in self.elements.values():
            type_def = self.types.get(element.type_id)
            if type_def is None:
                errors.append({"code": "ELEMENT_TYPE_MISSING", "subject": element.id, "message": element.type_id})
                continue
            if element.spatial_container_id and element.spatial_container_id not in self.spatial:
                errors.append({"code": "ELEMENT_SPATIAL_CONTAINER_MISSING", "subject": element.id,
                               "message": element.spatial_container_id})
            missing_materials = set(element.material_ids) - set(self.materials)
            if missing_materials:
                errors.append({"code": "ELEMENT_MATERIAL_MISSING", "subject": element.id,
                               "message": ",".join(sorted(missing_materials))})
            for material_id in sorted(set(element.material_ids) & set(self.materials)):
                material = self.materials[material_id]
                if type_def.allowed_material_categories and material.category not in type_def.allowed_material_categories:
                    errors.append({"code": "MATERIAL_CATEGORY_NOT_ALLOWED", "subject": element.id,
                                   "message": material.category})
            missing_sources = set(element.source_refs) - self.source_refs
            if missing_sources:
                errors.append({"code": "ELEMENT_SOURCE_MISSING", "subject": element.id,
                               "message": ",".join(sorted(missing_sources))})
            if element.geometry_ref and element.geometry_ref not in self.geometry_refs:
                errors.append({"code": "ELEMENT_GEOMETRY_MISSING", "subject": element.id, "message": element.geometry_ref})
            expected_sets = set(type_def.property_set_ids)
            for set_id in sorted(set(element.property_sets) - expected_sets):
                errors.append({"code": "PROPERTY_SET_NOT_ALLOWED", "subject": element.id, "message": set_id})
            for set_id in expected_sets:
                definition = self.property_sets.get(set_id)
                if definition is None:
                    continue
                values = element.property_sets.get(set_id, {})
                if not isinstance(values, Mapping):
                    errors.append({"code": "PROPERTY_SET_INVALID", "subject": element.id, "message": set_id})
                    continue
                definitions = {p.name: p for p in definition.properties}
                for property_name, prop in definitions.items():
                    if prop.required and property_name not in values:
                        errors.append({"code": "PROPERTY_REQUIRED_MISSING", "subject": element.id,
                                       "message": f"{set_id}.{property_name}"})
                for property_name, value in values.items():
                    prop = definitions.get(property_name)
                    if prop is None:
                        errors.append({"code": "PROPERTY_UNDEFINED", "subject": element.id,
                                       "message": f"{set_id}.{property_name}"})
                    else:
                        self._validate_property_value(element, prop, value, errors)
        # Spatial decomposition hierarchy.
        parent_kind = {
            SpatialKind.BUILDING: {SpatialKind.SITE},
            SpatialKind.STOREY: {SpatialKind.BUILDING},
            SpatialKind.SPACE: {SpatialKind.STOREY},
            SpatialKind.ZONE: {SpatialKind.SITE, SpatialKind.BUILDING, SpatialKind.STOREY, SpatialKind.SPACE, SpatialKind.ZONE},
            SpatialKind.SITE: set(),
        }
        adjacency: dict[str, list[str]] = {}
        for item in self.spatial.values():
            if item.parent_id is None:
                if item.kind not in {SpatialKind.SITE, SpatialKind.ZONE}:
                    errors.append({"code": "SPATIAL_PARENT_REQUIRED", "subject": item.id, "message": item.kind.value})
                continue
            parent = self.spatial.get(item.parent_id)
            if parent is None:
                errors.append({"code": "SPATIAL_PARENT_MISSING", "subject": item.id, "message": item.parent_id})
            elif parent.kind not in parent_kind[item.kind]:
                errors.append({"code": "SPATIAL_PARENT_KIND_INVALID", "subject": item.id,
                               "message": f"{item.kind.value} cannot be contained by {parent.kind.value}"})
            adjacency.setdefault(item.parent_id, []).append(item.id)
        for node in sorted(self._cycle_nodes(adjacency)):
            errors.append({"code": "SPATIAL_CONTAINMENT_CYCLE", "subject": node, "message": "spatial hierarchy contains a cycle"})
        # Material assignment integrity and volume fractions.
        by_element: dict[str, list[MaterialAssignment]] = {}
        for assignment in self.material_assignments:
            by_element.setdefault(assignment.element_id, []).append(assignment)
            if assignment.element_id not in self.elements:
                errors.append({"code": "MATERIAL_ELEMENT_MISSING", "subject": assignment.element_id, "message": assignment.material_id})
                continue
            material = self.materials.get(assignment.material_id)
            if material is None:
                errors.append({"code": "MATERIAL_MISSING", "subject": assignment.element_id, "message": assignment.material_id})
                continue
            type_def = self.types.get(self.elements[assignment.element_id].type_id)
            if type_def and type_def.allowed_material_categories and material.category not in type_def.allowed_material_categories:
                errors.append({"code": "MATERIAL_CATEGORY_NOT_ALLOWED", "subject": assignment.element_id,
                               "message": material.category})
        for element_id, assignments in by_element.items():
            fractions = [a.volume_fraction for a in assignments if a.volume_fraction is not None]
            if fractions and sum(fractions) > 1.0 + 1e-9:
                errors.append({"code": "MATERIAL_FRACTIONS_EXCEED_ONE", "subject": element_id,
                               "message": f"sum={sum(fractions):.12g}"})
            layered = [a.layer_index for a in assignments if a.layer_index is not None]
            if len(layered) != len(set(layered)):
                errors.append({"code": "MATERIAL_LAYER_INDEX_DUPLICATE", "subject": element_id,
                               "message": "layer indices must be unique per element"})
            if layered and sorted(layered) != list(range(len(layered))):
                errors.append({"code": "MATERIAL_LAYER_INDEX_GAP", "subject": element_id,
                               "message": "layer indices must be contiguous from zero"})
        # Ports, connector topology and direction compatibility.
        connection_counts: dict[str, int] = {}
        connection_pairs: set[frozenset[str]] = set()
        for connection in self.connections.values():
            first = self.ports.get(connection.first_port_id)
            second = self.ports.get(connection.second_port_id)
            if first is None or second is None:
                errors.append({"code": "PORT_CONNECTION_ENDPOINT_MISSING", "subject": connection.id, "message": "port endpoint missing"})
                continue
            pair = frozenset((first.id, second.id))
            if pair in connection_pairs:
                errors.append({"code": "DUPLICATE_PORT_CONNECTION", "subject": connection.id,
                               "message": "ports are already connected"})
            connection_pairs.add(pair)
            if first.owner_element_id == second.owner_element_id:
                errors.append({"code": "PORT_SELF_ELEMENT_CONNECTION", "subject": connection.id,
                               "message": "ports on the same element cannot form an external connection"})
            if first.domain != second.domain:
                errors.append({"code": "PORT_DOMAIN_MISMATCH", "subject": connection.id,
                               "message": f"{first.domain.value} != {second.domain.value}"})
            if first.connector != second.connector:
                errors.append({"code": "PORT_CONNECTOR_MISMATCH", "subject": connection.id,
                               "message": f"{first.connector} != {second.connector}"})
            if first.nominal_size is not None and second.nominal_size is not None:
                size_a, size_b = first.nominal_size.si_value, second.nominal_size.si_value
                tolerance = max(1e-12, max(abs(size_a), abs(size_b)) * 1e-9)
                if abs(size_a - size_b) > tolerance:
                    errors.append({"code": "PORT_NOMINAL_SIZE_MISMATCH", "subject": connection.id,
                                   "message": f"{size_a:.12g} m != {size_b:.12g} m"})
            compatible = (first.direction == PortDirection.BIDIRECTIONAL or
                          second.direction == PortDirection.BIDIRECTIONAL or
                          first.direction != second.direction)
            if not compatible:
                errors.append({"code": "PORT_DIRECTION_MISMATCH", "subject": connection.id,
                               "message": f"{first.direction.value} -> {second.direction.value}"})
            for port in (first, second):
                connection_counts[port.id] = connection_counts.get(port.id, 0) + 1
        for port_id, count in connection_counts.items():
            if count > self.ports[port_id].max_connections:
                errors.append({"code": "PORT_CONNECTION_LIMIT_EXCEEDED", "subject": port_id,
                               "message": f"{count}>{self.ports[port_id].max_connections}"})
        # System membership must be domain-consistent and owner-consistent.
        for system in self.systems.values():
            for element_id in system.element_ids:
                if element_id not in self.elements:
                    errors.append({"code": "SYSTEM_ELEMENT_MISSING", "subject": system.id, "message": element_id})
            for port_id in system.port_ids:
                port = self.ports.get(port_id)
                if port is None:
                    errors.append({"code": "SYSTEM_PORT_MISSING", "subject": system.id, "message": port_id})
                else:
                    if port.domain != system.domain:
                        errors.append({"code": "SYSTEM_PORT_DOMAIN_MISMATCH", "subject": system.id, "message": port_id})
                    if port.owner_element_id not in system.element_ids:
                        errors.append({"code": "SYSTEM_PORT_OWNER_NOT_MEMBER", "subject": system.id, "message": port_id})
        # Typed element relationships; aggregation must remain acyclic.
        seen_relations: set[BIMRelationship] = set()
        aggregation: dict[str, list[str]] = {}
        containment_parent_count: dict[str, int] = {}
        for rel in self.relationships:
            if rel in seen_relations:
                errors.append({"code": "DUPLICATE_RELATIONSHIP", "subject": rel.source_id, "message": rel.relation})
            seen_relations.add(rel)
            if rel.source_id not in self.elements or rel.target_id not in self.elements:
                errors.append({"code": "RELATIONSHIP_ENDPOINT_MISSING", "subject": rel.source_id, "message": rel.target_id})
            missing_evidence = set(rel.evidence_refs) - self.source_refs
            if missing_evidence:
                errors.append({"code": "RELATIONSHIP_EVIDENCE_MISSING", "subject": rel.source_id,
                               "message": ",".join(sorted(missing_evidence))})
            if rel.relation in {"aggregates", "hosts"}:
                aggregation.setdefault(rel.source_id, []).append(rel.target_id)
                containment_parent_count[rel.target_id] = containment_parent_count.get(rel.target_id, 0) + 1
        for child_id, parent_count in containment_parent_count.items():
            if parent_count > 1:
                errors.append({"code": "MULTIPLE_BIM_CONTAINMENT_PARENTS", "subject": child_id,
                               "message": f"parent_count={parent_count}"})
        for node in sorted(self._cycle_nodes(aggregation)):
            errors.append({"code": "AGGREGATION_CYCLE", "subject": node, "message": "element aggregation contains a cycle"})
        return {"valid": not errors, "project_id": self.project_id, "revision": self.revision,
                "counts": {"types": len(self.types), "property_set_definitions": len(self.property_sets),
                           "spatial_containers": len(self.spatial), "elements": len(self.elements),
                           "materials": len(self.materials), "material_assignments": len(self.material_assignments),
                           "ports": len(self.ports), "connections": len(self.connections),
                           "systems": len(self.systems), "relationships": len(self.relationships)},
                "errors": errors}

    def canonical_dict(self) -> dict[str, Any]:
        def quantity(value: QuantityValue | None):
            if value is None:
                return None
            return {"value": value.value, "unit": value.unit,
                    "dimension": list(value.dimension.as_tuple())}
        def spatial_point(value: SpatialPoint | None):
            return None if value is None else {"x": value.x, "y": value.y, "z": value.z, "frame_id": value.frame_id}
        def property_value(value: Any):
            if isinstance(value, QuantityValue):
                return {"$type": "quantity", **quantity(value)}
            if isinstance(value, Enum):
                return value.value
            if isinstance(value, Mapping):
                return {str(k): property_value(v) for k, v in sorted(value.items(), key=lambda p: str(p[0]))}
            if isinstance(value, (list, tuple)):
                return [property_value(v) for v in value]
            if value is None or isinstance(value, (str, int, float, bool)):
                if isinstance(value, float) and not isfinite(value):
                    raise ValueError("non-finite values cannot be serialized")
                return value
            raise TypeError(f"unsupported canonical BIM value: {type(value).__name__}")
        return {
            "schema": self.schema, "project_id": self.project_id, "units": self.units,
            "horizontal_crs": self.horizontal_crs, "vertical_datum": self.vertical_datum,
            "revision": self.revision,
            "reference_frame_ids": sorted(self.reference_frame_ids),
            "unit_definitions": [{"symbol": u.symbol, "dimension": list(u.dimension.as_tuple()), "to_si": u.to_si}
                for u in sorted({v.symbol.casefold(): v for v in self.unit_registry._units.values()}.values(), key=lambda x: x.symbol.casefold())],
            "property_sets": [{"id": d.id, "name": d.name,
                "properties": [{"name": p.name, "value_kind": p.value_kind, "required": p.required,
                    "unit": p.unit, "dimension": list(p.dimension.as_tuple()) if p.dimension else None,
                    "minimum": p.minimum, "maximum": p.maximum, "allowed_values": list(p.allowed_values),
                    "reference_kind": p.reference_kind} for p in d.properties]}
                for d in sorted(self.property_sets.values(), key=lambda x: x.id)],
            "types": [{"id": t.id, "name": t.name, "ifc_class": t.ifc_class, "discipline": t.discipline,
                "predefined_type": t.predefined_type, "property_set_ids": list(t.property_set_ids),
                "allowed_material_categories": list(t.allowed_material_categories)}
                for t in sorted(self.types.values(), key=lambda x: x.id)],
            "spatial": [{"id": s.id, "name": s.name, "kind": s.kind.value, "parent_id": s.parent_id,
                "elevation": quantity(s.elevation), "external_ids": dict(sorted(s.external_ids.items()))}
                for s in sorted(self.spatial.values(), key=lambda x: x.id)],
            "elements": [{"id": e.id, "type_id": e.type_id, "name": e.name,
                "spatial_container_id": e.spatial_container_id,
                "property_sets": property_value(e.property_sets), "material_ids": list(e.material_ids),
                "source_refs": list(e.source_refs), "geometry_ref": e.geometry_ref,
                "external_ids": dict(sorted(e.external_ids.items()))}
                for e in sorted(self.elements.values(), key=lambda x: x.id)],
            "materials": [{"id": m.id, "name": m.name, "category": m.category,
                "properties": property_value(m.properties), "source_refs": list(m.source_refs)}
                for m in sorted(self.materials.values(), key=lambda x: x.id)],
            "material_assignments": [{"element_id": a.element_id, "material_id": a.material_id,
                "role": a.role, "thickness": quantity(a.thickness), "volume_fraction": a.volume_fraction,
                "layer_index": a.layer_index}
                for a in sorted(self.material_assignments, key=lambda x: (x.element_id, x.layer_index if x.layer_index is not None else -1, x.material_id, x.role))],
            "ports": [{"id": p.id, "owner_element_id": p.owner_element_id, "domain": p.domain.value,
                "direction": p.direction.value, "connector": p.connector,
                "nominal_size": quantity(p.nominal_size), "position": spatial_point(p.position),
                "max_connections": p.max_connections} for p in sorted(self.ports.values(), key=lambda x: x.id)],
            "connections": [{"id": c.id, "first_port_id": c.first_port_id, "second_port_id": c.second_port_id}
                for c in sorted(self.connections.values(), key=lambda x: x.id)],
            "systems": [{"id": s.id, "name": s.name, "domain": s.domain.value,
                "element_ids": list(s.element_ids), "port_ids": list(s.port_ids),
                "external_ids": dict(sorted(s.external_ids.items()))}
                for s in sorted(self.systems.values(), key=lambda x: x.id)],
            "relationships": [{"source_id": r.source_id, "relation": r.relation, "target_id": r.target_id,
                "evidence_refs": list(r.evidence_refs)} for r in sorted(self.relationships,
                key=lambda x: (x.source_id, x.relation, x.target_id, x.evidence_refs))],
            "source_refs": sorted(self.source_refs), "geometry_refs": sorted(self.geometry_refs),
        }

    def digest(self) -> str:
        return canonical_digest(self.canonical_dict())

    @classmethod
    def from_canonical_dict(cls, data: Mapping[str, Any], *, unit_registry: UnitRegistry | None = None,
                            require_valid: bool = True) -> "BIMModel":
        if data.get("schema") != cls.schema:
            raise ValueError(f"unsupported BIM schema: {data.get('schema')!r}")
        if unit_registry is None and data.get("unit_definitions"):
            definitions = [UnitDefinition(u["symbol"], Dimension(*u["dimension"]), u["to_si"])
                           for u in data["unit_definitions"]]
            unit_registry = UnitRegistry(definitions)
        model = cls(data["project_id"], units=data["units"], horizontal_crs=data["horizontal_crs"],
                    vertical_datum=data["vertical_datum"], unit_registry=unit_registry)
        def dim(value):
            return None if value is None else Dimension(*value)
        def q(value):
            if value is None:
                return None
            result = model.unit_registry.quantity(value["value"], value["unit"])
            if list(result.dimension.as_tuple()) != list(value["dimension"]):
                raise ValueError("serialized quantity dimension does not match registered unit")
            return result
        def pv(value):
            if isinstance(value, Mapping) and value.get("$type") == "quantity":
                return q(value)
            if isinstance(value, Mapping):
                return {k: pv(v) for k, v in value.items()}
            if isinstance(value, list):
                return [pv(v) for v in value]
            return value
        model.source_refs = set(data.get("source_refs", ()))
        model.geometry_refs = set(data.get("geometry_refs", ()))
        model.reference_frame_ids = set(data.get("reference_frame_ids", ()))
        for item in data.get("property_sets", ()):
            props = tuple(PropertyDefinition(p["name"], p["value_kind"], p["required"], p.get("unit"),
                dim(p.get("dimension")), p.get("minimum"), p.get("maximum"), tuple(p.get("allowed_values", ())),
                p.get("reference_kind")) for p in item["properties"])
            model.property_sets[item["id"]] = PropertySetDefinition(item["id"], item["name"], props)
        for item in data.get("types", ()):
            model.types[item["id"]] = ElementTypeDefinition(item["id"], item["name"], item["ifc_class"],
                item["discipline"], item.get("predefined_type", "NOTDEFINED"),
                tuple(item.get("property_set_ids", ())), tuple(item.get("allowed_material_categories", ())))
        for item in data.get("spatial", ()):
            model.spatial[item["id"]] = SpatialContainer(item["id"], item["name"], SpatialKind(item["kind"]),
                item.get("parent_id"), q(item.get("elevation")), item.get("external_ids", {}))
        for item in data.get("materials", ()):
            model.materials[item["id"]] = MaterialDefinition(item["id"], item["name"], item["category"],
                pv(item.get("properties", {})), tuple(item.get("source_refs", ())))
        for item in data.get("elements", ()):
            model.elements[item["id"]] = BIMElement(item["id"], item["type_id"], item["name"],
                item.get("spatial_container_id"), pv(item.get("property_sets", {})), tuple(item.get("material_ids", ())),
                tuple(item.get("source_refs", ())), item.get("geometry_ref"), item.get("external_ids", {}))
        for item in data.get("material_assignments", ()):
            model.material_assignments.append(MaterialAssignment(item["element_id"], item["material_id"],
                item.get("role", "primary"), q(item.get("thickness")), item.get("volume_fraction"), item.get("layer_index")))
        for item in data.get("ports", ()):
            pos = item.get("position")
            position = None if pos is None else SpatialPoint(pos["x"], pos["y"], pos["z"], pos["frame_id"])
            model.ports[item["id"]] = Port(item["id"], item["owner_element_id"], PortDomain(item["domain"]),
                PortDirection(item["direction"]), item["connector"], q(item.get("nominal_size")), position,
                item.get("max_connections", 1))
        for item in data.get("connections", ()):
            model.connections[item["id"]] = PortConnection(item["id"], item["first_port_id"], item["second_port_id"])
        for item in data.get("systems", ()):
            model.systems[item["id"]] = SystemDefinition(item["id"], item["name"], PortDomain(item["domain"]),
                tuple(item.get("element_ids", ())), tuple(item.get("port_ids", ())), item.get("external_ids", {}))
        for item in data.get("relationships", ()):
            model.relationships.append(BIMRelationship(item["source_id"], item["relation"], item["target_id"],
                tuple(item.get("evidence_refs", ()))))
        model.revision = int(data.get("revision", 0))
        if require_valid:
            report = model.validate()
            if not report["valid"]:
                raise ValueError(f"invalid BIM snapshot: {report['errors']}")
        return model


class BIMProjectRepository:
    """Persist canonical BIM models through the platform's transactional ProjectStore.

    The repository uses ProjectStore's optimistic revisions and append-only hash
    chain. Its revision is the persisted commit revision, distinct from BIMModel's
    in-memory mutation counter.
    """

    def __init__(self, project_store):
        from .store import ProjectStore
        if not isinstance(project_store, ProjectStore):
            raise TypeError("project_store must be a ProjectStore instance")
        self.store = project_store

    @staticmethod
    def _require_valid(model: BIMModel) -> None:
        if not isinstance(model, BIMModel):
            raise TypeError("model must be a BIMModel")
        report = model.validate()
        if not report["valid"]:
            raise ValueError(f"cannot persist an invalid BIM model: {report['errors']}")

    def create(self, model: BIMModel, name: str) -> int:
        _required_id(name, "project name")
        self._require_valid(model)
        self.store.create_project(model.project_id, name, model.canonical_dict())
        return 0

    def commit(self, model: BIMModel, *, expected_revision: int, event_id: str,
               actor_id: str, reason: str, subject_ids: Iterable[str] | None = None,
               event_type: str = "bim_model_update", before: Any = None,
               after: Any = None, evidence_refs: Iterable[str] = ()) -> int:
        self._require_valid(model)
        subjects = (model.project_id,) if subject_ids is None else tuple(subject_ids)
        if not subjects:
            raise ValueError("at least one subject id is required")
        known_subjects = (set(model.property_sets) | set(model.types) | set(model.spatial) | set(model.elements) |
                          set(model.materials) | set(model.ports) | set(model.connections) | set(model.systems) |
                          {model.project_id})
        unknown_subjects = set(subjects) - known_subjects
        if unknown_subjects:
            raise ValueError(f"unknown BIM event subjects: {sorted(unknown_subjects)}")
        refs = tuple(evidence_refs)
        unknown_refs = set(refs) - model.source_refs
        if unknown_refs:
            raise ValueError(f"unknown BIM event evidence references: {sorted(unknown_refs)}")
        current = self.store.load_snapshot(model.project_id)
        if current["revision"] != expected_revision:
            from .store import RevisionConflict
            raise RevisionConflict(f"expected revision {expected_revision}, current is {current['revision']}")
        new_digest = model.digest()
        before_payload = {"snapshot_digest": current["snapshot_digest"], "details": before}
        after_payload = {"snapshot_digest": new_digest, "details": after}
        return self.store.commit(
            project_id=model.project_id,
            expected_revision=expected_revision,
            event_id=event_id,
            event_type=event_type,
            actor_id=actor_id,
            reason=reason,
            subject_ids=subjects,
            snapshot=model.canonical_dict(),
            before=before_payload,
            after=after_payload,
            evidence_refs=refs,
        )

    def load(self, project_id: str) -> tuple[BIMModel, int]:
        if not self.store.verify_chain(project_id):
            raise ValueError("BIM project event hash chain failed verification")
        stored = self.store.load_snapshot(project_id)
        model = BIMModel.from_canonical_dict(stored["snapshot"])
        if model.project_id != project_id:
            raise ValueError("stored BIM project identity mismatch")
        return model, stored["revision"]

    def verify_chain(self, project_id: str) -> bool:
        if not self.store.verify_chain(project_id):
            return False
        stored = self.store.load_snapshot(project_id)
        events = self.store.events(project_id)
        if not events:
            return stored["revision"] == 0
        import json
        after = events[-1].get("after_json")
        if not after:
            return False
        payload = json.loads(after)
        return (isinstance(payload, Mapping) and
                payload.get("snapshot_digest") == stored["snapshot_digest"])

    def events(self, project_id: str) -> list[dict[str, Any]]:
        return self.store.events(project_id)
