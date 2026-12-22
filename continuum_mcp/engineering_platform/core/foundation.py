"""Integrated foundation layer: dimensional quantities, spatial transform registry,
validated geometry records, and an auditable project aggregate.

This module is intentionally dependency-free. It does not infer units, coordinate
systems, engineering meaning, or approvals. Unresolved facts remain unresolved.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, is_dataclass
from math import isfinite, pi, sqrt
from typing import Any, Iterable, Mapping

from .contracts import (UnitContext, EngineeringElement, Confidence, Discipline, Evidence, Geometry, Point3, canonical_digest)
from .coordinates import ReferenceFrame, CoordinateTransform
from .project import ProjectModel, Site, Building, ProjectLevel
from .project_graph import ProjectGraph
from .provenance import SourceArtifact, DerivationRecord, ApprovalRecord, Fact
from .geometry_kernel import Vec3, mesh_topology


@dataclass(frozen=True, order=True)
class Dimension:
    """SI base-dimension exponents: mass, length, time, current, temperature."""
    mass: int = 0
    length: int = 0
    time: int = 0
    current: int = 0
    temperature: int = 0
    angle: int = 0

    def __mul__(self, other: "Dimension") -> "Dimension":
        return Dimension(*(a + b for a, b in zip(self.as_tuple(), other.as_tuple())))

    def __truediv__(self, other: "Dimension") -> "Dimension":
        return Dimension(*(a - b for a, b in zip(self.as_tuple(), other.as_tuple())))

    def __pow__(self, power: int) -> "Dimension":
        if not isinstance(power, int):
            raise TypeError("dimension power must be an integer")
        return Dimension(*(a * power for a in self.as_tuple()))

    def as_tuple(self) -> tuple[int, int, int, int, int, int]:
        return (self.mass, self.length, self.time, self.current, self.temperature, self.angle)


@dataclass(frozen=True)
class UnitDefinition:
    symbol: str
    dimension: Dimension
    to_si: float

    def __post_init__(self):
        if not self.symbol or not isfinite(self.to_si) or self.to_si <= 0:
            raise ValueError("unit definition requires a symbol and positive finite SI factor")


class UnitRegistry:
    """Small explicit engineering unit registry; no parsing or guessing of unit text."""
    def __init__(self, definitions: Iterable[UnitDefinition] | None = None):
        self._units: dict[str, UnitDefinition] = {}
        for definition in definitions or self._builtins():
            self.register(definition)

    @staticmethod
    def _builtins() -> tuple[UnitDefinition, ...]:
        M = Dimension(1, 0, 0, 0, 0)
        L = Dimension(0, 1, 0, 0, 0)
        T = Dimension(0, 0, 1, 0, 0)
        I = Dimension(0, 0, 0, 1, 0)
        K = Dimension(0, 0, 0, 0, 1)
        ANG = Dimension(0, 0, 0, 0, 0, 1)
        F = M * L / (T ** 2)
        P = F / (L ** 2)
        E = F * L
        W = E / T
        V = W / I
        R = V / I
        return (
            UnitDefinition("1", Dimension(), 1.0),
            UnitDefinition("m", L, 1.0), UnitDefinition("meter", L, 1.0), UnitDefinition("metre", L, 1.0),
            UnitDefinition("mm", L, 1e-3), UnitDefinition("millimeter", L, 1e-3), UnitDefinition("millimetre", L, 1e-3),
            UnitDefinition("cm", L, 1e-2), UnitDefinition("centimeter", L, 1e-2), UnitDefinition("centimetre", L, 1e-2),
            UnitDefinition("km", L, 1e3), UnitDefinition("ft", L, 0.3048), UnitDefinition("feet", L, 0.3048),
            UnitDefinition("us_survey_ft", L, 1200.0 / 3937.0),
            UnitDefinition("in", L, 0.0254), UnitDefinition("inch", L, 0.0254),
            UnitDefinition("m2", L ** 2, 1.0), UnitDefinition("mm2", L ** 2, 1e-6),
            UnitDefinition("ft2", L ** 2, 0.09290304),
            UnitDefinition("m3", L ** 3, 1.0), UnitDefinition("mm3", L ** 3, 1e-9),
            UnitDefinition("ft3", L ** 3, 0.028316846592),
            UnitDefinition("kg", M, 1.0), UnitDefinition("g", M, 1e-3),
            UnitDefinition("tonne", M, 1e3),
            UnitDefinition("s", T, 1.0), UnitDefinition("min", T, 60.0),
            UnitDefinition("h", T, 3600.0),
            UnitDefinition("A", I, 1.0), UnitDefinition("mA", I, 1e-3),
            UnitDefinition("K", K, 1.0),
            UnitDefinition("N", F, 1.0), UnitDefinition("kN", F, 1e3),
            UnitDefinition("Pa", P, 1.0), UnitDefinition("kPa", P, 1e3),
            UnitDefinition("MPa", P, 1e6), UnitDefinition("GPa", P, 1e9),
            UnitDefinition("J", E, 1.0), UnitDefinition("kJ", E, 1e3),
            UnitDefinition("W", W, 1.0), UnitDefinition("kW", W, 1e3),
            UnitDefinition("V", V, 1.0), UnitDefinition("kV", V, 1e3),
            UnitDefinition("ohm", R, 1.0),
            UnitDefinition("rad", ANG, 1.0),
            UnitDefinition("deg", ANG, pi / 180.0),
            UnitDefinition("kg/m3", M / (L ** 3), 1.0),
            UnitDefinition("kN/m3", F / (L ** 3), 1e3),
            UnitDefinition("N/mm2", P, 1e6),
            UnitDefinition("kg/m2", M / (L ** 2), 1.0),
        )

    def register(self, definition: UnitDefinition, *, replace: bool = False) -> None:
        key = definition.symbol.casefold()
        if key in self._units and not replace:
            raise ValueError(f"unit already registered: {definition.symbol}")
        self._units[key] = definition

    def get(self, symbol: str) -> UnitDefinition:
        try:
            return self._units[symbol.strip().casefold()]
        except (AttributeError, KeyError):
            raise ValueError(f"unknown unit: {symbol!r}") from None

    def quantity(self, value: float, unit: str) -> "QuantityValue":
        return QuantityValue(value, unit, self)


@dataclass(frozen=True)
class QuantityValue:
    value: float
    unit: str
    registry: UnitRegistry = field(compare=False, repr=False)

    def __post_init__(self):
        if not isfinite(self.value):
            raise ValueError("quantity must be finite")
        self.registry.get(self.unit)

    @property
    def dimension(self) -> Dimension:
        return self.registry.get(self.unit).dimension

    @property
    def si_value(self) -> float:
        return self.value * self.registry.get(self.unit).to_si

    def to(self, target_unit: str) -> "QuantityValue":
        target = self.registry.get(target_unit)
        if target.dimension != self.dimension:
            raise ValueError(f"dimension mismatch: {self.unit} cannot convert to {target_unit}")
        return QuantityValue(self.si_value / target.to_si, target.symbol, self.registry)

    def _compatible(self, other: "QuantityValue") -> None:
        if not isinstance(other, QuantityValue) or self.dimension != other.dimension:
            raise ValueError("quantity dimensions do not match")

    def __add__(self, other: "QuantityValue") -> "QuantityValue":
        self._compatible(other)
        return QuantityValue(self.value + other.si_value / self.registry.get(self.unit).to_si, self.unit, self.registry)

    def __sub__(self, other: "QuantityValue") -> "QuantityValue":
        self._compatible(other)
        return QuantityValue(self.value - other.si_value / self.registry.get(self.unit).to_si, self.unit, self.registry)

    def __mul__(self, other: float | "QuantityValue") -> "QuantityValue":
        if isinstance(other, QuantityValue):
            return self._composite(self.dimension * other.dimension, self.si_value * other.si_value)
        if not isfinite(float(other)):
            raise ValueError("scalar multiplier must be finite")
        return QuantityValue(self.value * float(other), self.unit, self.registry)

    __rmul__ = __mul__

    def __truediv__(self, other: float | "QuantityValue") -> "QuantityValue":
        if isinstance(other, QuantityValue):
            if other.si_value == 0:
                raise ZeroDivisionError("quantity division by zero")
            return self._composite(self.dimension / other.dimension, self.si_value / other.si_value)
        if not isfinite(float(other)) or float(other) == 0:
            raise ValueError("scalar divisor must be finite and non-zero")
        return QuantityValue(self.value / float(other), self.unit, self.registry)

    def __pow__(self, power: int) -> "QuantityValue":
        if not isinstance(power, int):
            raise TypeError("quantity power must be an integer")
        return self._composite(self.dimension ** power, self.si_value ** power)

    def _with_dimension(self, dimension: Dimension, si_value: float) -> "QuantityValue":
        return self._composite(dimension, si_value)

    def _composite(self, dimension: Dimension, si_value: float) -> "QuantityValue":
        # Composite results are expressed in coherent SI units; an explicit symbol is
        # attached to the result so that its dimensional identity is never lost.
        symbol = _dimension_symbol(dimension)
        if symbol.casefold() not in self.registry._units:
            self.registry.register(UnitDefinition(symbol, dimension, 1.0))
        return QuantityValue(si_value, symbol, self.registry)


def _dimension_symbol(d: Dimension) -> str:
    names = ("kg", "m", "s", "A", "K", "rad")
    terms = [f"{name}^{power}" if power != 1 else name
             for name, power in zip(names, d.as_tuple()) if power]
    return "1" if not terms else "*".join(terms)


@dataclass(frozen=True)
class SpatialPoint:
    x: float
    y: float
    z: float
    frame_id: str

    def __post_init__(self):
        if not self.frame_id or not all(isfinite(v) for v in (self.x, self.y, self.z)):
            raise ValueError("spatial point requires a frame and finite XYZ coordinates")


class SpatialReferenceRegistry:
    """Reference frames plus an ambiguity-aware transform graph.

    A shortest transform path must be unique. The registry refuses to pick one of
    several equally short paths because that would hide a geodetic decision.
    """
    def __init__(self):
        self.frames: dict[str, ReferenceFrame] = {}
        self.transforms: dict[str, CoordinateTransform] = {}

    def add_frame(self, frame: ReferenceFrame) -> None:
        if frame.id in self.frames and self.frames[frame.id] != frame:
            raise ValueError(f"conflicting reference frame definition: {frame.id}")
        self.frames[frame.id] = frame

    def add_transform(self, transform: CoordinateTransform) -> None:
        if transform.id in self.transforms:
            raise ValueError(f"duplicate transform id: {transform.id}")
        if transform.source_frame_id not in self.frames or transform.target_frame_id not in self.frames:
            raise KeyError("transform endpoints must be registered reference frames")
        source = self.frames[transform.source_frame_id]
        target = self.frames[transform.target_frame_id]
        if source.linear_unit.casefold() != target.linear_unit.casefold():
            raise ValueError("transform crosses different linear units; register an explicit unit-normalizing operation first")
        self.transforms[transform.id] = transform

    def resolve(self, source_id: str, target_id: str) -> CoordinateTransform:
        if source_id not in self.frames or target_id not in self.frames:
            raise KeyError("unknown source or target reference frame")
        if source_id == target_id:
            return CoordinateTransform(f"identity:{source_id}", source_id, target_id,
                (1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1), "identity", "registry", 0.0)
        adjacency: dict[str, list[CoordinateTransform]] = {}
        for tx in self.transforms.values():
            adjacency.setdefault(tx.source_frame_id, []).append(tx)
            adjacency.setdefault(tx.target_frame_id, []).append(tx.inverse())
        frontier = [(source_id, [])]
        shortest: int | None = None
        candidates: list[list[CoordinateTransform]] = []
        seen_depth: dict[str, int] = {source_id: 0}
        while frontier:
            node, path = frontier.pop(0)
            if shortest is not None and len(path) >= shortest:
                continue
            for tx in sorted(adjacency.get(node, ()), key=lambda item: (item.target_frame_id, item.id)):
                nxt = tx.target_frame_id
                if any(step.source_frame_id == nxt for step in path):
                    continue
                new_path = path + [tx]
                if nxt == target_id:
                    shortest = len(new_path) if shortest is None else shortest
                    if len(new_path) == shortest:
                        candidates.append(new_path)
                    continue
                depth = len(new_path)
                if depth <= seen_depth.get(nxt, depth):
                    seen_depth[nxt] = depth
                    frontier.append((nxt, new_path))
        if not candidates:
            raise ValueError(f"no registered transform path from {source_id} to {target_id}")
        # Remove identical paths discovered through equivalent ordering only.
        unique = {tuple((t.id, t.source_frame_id, t.target_frame_id) for t in path): path for path in candidates}
        if len(unique) != 1:
            raise ValueError(f"ambiguous coordinate transform: {len(unique)} shortest paths")
        path = next(iter(unique.values()))
        result = path[0]
        for index, step in enumerate(path[1:], start=1):
            result = result.then(step, transform_id=f"path:{source_id}:{target_id}:{index}")
        return result

    def transform_point(self, point: SpatialPoint, target_frame_id: str) -> SpatialPoint:
        tx = self.resolve(point.frame_id, target_frame_id)
        x, y, z = tx.apply((point.x, point.y, point.z))
        return SpatialPoint(x, y, z, target_frame_id)


@dataclass(frozen=True)
class GeometryRecord:
    id: str
    kind: str
    vertices: tuple[Vec3, ...]
    unit: str
    frame_id: str
    closed: bool = False
    faces: tuple[tuple[int, int, int], ...] = ()

    def __post_init__(self):
        if not self.id or not self.kind or not self.unit or not self.frame_id:
            raise ValueError("geometry identity, kind, unit and frame are required")
        unit_definition = UnitRegistry().get(self.unit)
        if unit_definition.dimension != Dimension(length=1):
            raise ValueError("geometry coordinate unit must be a recognized length unit")
        if not self.vertices:
            raise ValueError("geometry requires vertices")
        supported = {"point", "polyline", "polygon", "mesh"}
        if self.kind not in supported:
            raise ValueError(f"unsupported geometry kind: {self.kind}")
        if self.kind == "point" and len(self.vertices) != 1:
            raise ValueError("point geometry must contain exactly one vertex")
        if self.kind == "polyline" and len(self.vertices) < 2:
            raise ValueError("polyline requires at least two vertices")
        if self.kind == "polygon" and (len(self.vertices) < 3 or not self.closed):
            raise ValueError("polygon requires at least three vertices and closed=True")
        if self.kind == "mesh" and not self.faces:
            raise ValueError("mesh requires triangular faces")

    def validate(self, tolerance: float = 1e-9, *, require_closed_mesh: bool = False) -> dict[str, Any]:
        if not isfinite(tolerance) or tolerance <= 0:
            raise ValueError("geometry tolerance must be finite and positive")
        issues: list[str] = []
        if self.kind in {"polyline", "polygon"}:
            pairs = list(zip(self.vertices, self.vertices[1:]))
            if self.kind == "polygon":
                pairs.append((self.vertices[-1], self.vertices[0]))
            for idx, (a, b) in enumerate(pairs):
                if a.distance(b) <= tolerance:
                    issues.append(f"ZERO_LENGTH_SEGMENT:{idx}")
        area = None
        if self.kind == "polygon":
            normal = None
            origin = self.vertices[0]
            for i in range(1, len(self.vertices) - 1):
                candidate = (self.vertices[i] - origin).cross(self.vertices[i + 1] - origin)
                if candidate.norm() > tolerance:
                    normal = candidate * (1.0 / candidate.norm())
                    break
            if normal is None:
                issues.append("DEGENERATE_POLYGON")
            else:
                if any(abs((p - origin).dot(normal)) > tolerance for p in self.vertices):
                    issues.append("NON_PLANAR_POLYGON")
                uvec = (self.vertices[1] - origin)
                if uvec.norm() > tolerance:
                    uvec = uvec * (1.0 / uvec.norm())
                    vvec = normal.cross(uvec)
                    coords = [((p-origin).dot(uvec), (p-origin).dot(vvec)) for p in self.vertices]
                    area2 = sum(coords[i][0]*coords[(i+1)%len(coords)][1] - coords[(i+1)%len(coords)][0]*coords[i][1]
                                for i in range(len(coords)))
                    area = abs(area2) / 2.0
                    if area <= tolerance*tolerance:
                        issues.append("ZERO_AREA_POLYGON")
                    n = len(coords)
                    def orient(a,b,c):
                        return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
                    scale = max(1.0, *(sqrt((coords[(i+1)%len(coords)][0]-coords[i][0])**2 +
                                             (coords[(i+1)%len(coords)][1]-coords[i][1])**2)
                                         for i in range(len(coords))))
                    area_tolerance = tolerance * scale
                    def on_segment(a,b,p):
                        return (min(a[0],b[0])-tolerance <= p[0] <= max(a[0],b[0])+tolerance and
                                min(a[1],b[1])-tolerance <= p[1] <= max(a[1],b[1])+tolerance)
                    def intersects(a,b,c,d):
                        o1,o2,o3,o4=orient(a,b,c),orient(a,b,d),orient(c,d,a),orient(c,d,b)
                        if (((o1>area_tolerance and o2 < -area_tolerance) or
                             (o1 < -area_tolerance and o2>area_tolerance)) and
                            ((o3>area_tolerance and o4 < -area_tolerance) or
                             (o3 < -area_tolerance and o4>area_tolerance))):
                            return True
                        return ((abs(o1)<=area_tolerance and on_segment(a,b,c)) or
                                (abs(o2)<=area_tolerance and on_segment(a,b,d)) or
                                (abs(o3)<=area_tolerance and on_segment(c,d,a)) or
                                (abs(o4)<=area_tolerance and on_segment(c,d,b)))
                    for i in range(n):
                        for j in range(i+1,n):
                            if j in {i, (i+1)%n} or i == (j+1)%n:
                                continue
                            if intersects(coords[i], coords[(i+1)%n], coords[j], coords[(j+1)%n]):
                                issues.append(f"SELF_INTERSECTION:{i}:{j}")
        geometry_length = 0.0
        if self.kind in {"polyline", "polygon"}:
            geometry_length = sum(a.distance(b) for a, b in zip(self.vertices, self.vertices[1:]))
            if self.kind == "polygon":
                geometry_length += self.vertices[-1].distance(self.vertices[0])
        mesh = None
        if self.kind == "mesh":
            mesh = mesh_topology(self.vertices, self.faces)
            used_vertices = {index for face in self.faces for index in face}
            if len(used_vertices) != len(self.vertices):
                issues.append("MESH_ORPHAN_VERTICES")
            face_keys = [tuple(sorted(face)) for face in self.faces]
            if len(set(face_keys)) != len(face_keys):
                issues.append("DUPLICATE_MESH_FACE")
            edge_directions: dict[tuple[int, int], list[int]] = {}
            for face in self.faces:
                for a, b in ((face[0], face[1]), (face[1], face[2]), (face[2], face[0])):
                    edge = tuple(sorted((a, b)))
                    edge_directions.setdefault(edge, []).append(1 if (a, b) == edge else -1)
            if require_closed_mesh and not mesh["closed_two_manifold"]:
                issues.append("OPEN_OR_NONMANIFOLD_MESH")
            if mesh["nonmanifold_edges"]:
                issues.append("NONMANIFOLD_MESH")
            if any(len(directions) == 2 and directions[0] == directions[1]
                   for directions in edge_directions.values()):
                issues.append("INCONSISTENT_FACE_ORIENTATION")
        return {"valid": not issues, "geometry_id": self.id, "kind": self.kind,
                "vertex_count": len(self.vertices), "face_count": len(self.faces),
                "length": geometry_length if self.kind in {"polyline", "polygon"} else None,
                "length_unit": self.unit if self.kind in {"polyline", "polygon"} else None,
                "area": area, "area_unit": f"{self.unit}2" if area is not None else None,
                "mesh_topology": mesh, "issues": issues,
                "unit": self.unit, "frame_id": self.frame_id}


class FoundationProject:
    """Auditable aggregate that binds hierarchy, spatial frames, graph and provenance."""
    def __init__(self, project_id: str, name: str, units: UnitContext):
        self.model = ProjectModel(project_id, name, units)
        self.spatial = SpatialReferenceRegistry()
        self.graph = ProjectGraph()
        self.sources: dict[str, SourceArtifact] = {}
        self.derivations: dict[str, DerivationRecord] = {}
        self.approvals: dict[str, ApprovalRecord] = {}
        self.facts: dict[str, Fact] = {}
        self.geometry_records: dict[str, GeometryRecord] = {}
        self.ground_models: dict[str, Any] = {}
        self.revision = 0

    def _touch(self) -> None:
        self.revision += 1

    @property
    def id(self) -> str:
        return self.model.id

    def add_site(self, site: Site) -> None:
        if site.id in self.model.sites:
            raise ValueError(f"duplicate site id: {site.id}")
        existing_frame = self.spatial.frames.get(site.reference_frame.id)
        if existing_frame is not None and existing_frame != site.reference_frame:
            raise ValueError(f"conflicting reference frame definition: {site.reference_frame.id}")
        self.model.add_site(site)
        self.spatial.add_frame(site.reference_frame)
        self._touch()

    def add_level(self, level: ProjectLevel) -> None:
        self.model.add_level(level)
        self._touch()

    def add_building(self, building: Building) -> None:
        self.model.add_building(building)
        self._touch()

    def add_reference_frame(self, frame: ReferenceFrame) -> None:
        self.spatial.add_frame(frame)
        self._touch()

    def add_transform(self, transform: CoordinateTransform) -> None:
        self.spatial.add_transform(transform)
        self._touch()

    def _has_subject(self, subject_id: str) -> bool:
        return (subject_id == self.id or subject_id in self.graph.elements or
                subject_id in self.model.sites or subject_id in self.model.buildings or
                subject_id in self.model.levels)

    def add_ground_model(self, ground_model: Any) -> None:
        if ground_model.id in self.ground_models:
            raise ValueError(f"duplicate ground model id: {ground_model.id}")
        site = self.model.sites.get(ground_model.site_id)
        if site is None:
            raise KeyError(f"ground model references unknown site: {ground_model.site_id}")
        frame = site.reference_frame
        if (ground_model.horizontal_crs != frame.horizontal_crs or
                ground_model.vertical_datum != frame.vertical_datum or
                ground_model.linear_unit.casefold() != frame.linear_unit.casefold()):
            raise ValueError("ground model spatial reference does not match its site's reference frame")
        self.ground_models[ground_model.id] = ground_model
        self._touch()

    def add_ground_surface(self, ground_model_id: str, surface: Any) -> None:
        model = self.ground_models[ground_model_id]
        model.add_surface(surface)
        self._touch()

    def add_borehole(self, ground_model_id: str, borehole: Any) -> None:
        model = self.ground_models[ground_model_id]
        model.add_borehole(borehole)
        self._touch()

    def add_source(self, source: SourceArtifact) -> None:
        if source.id in self.sources:
            raise ValueError(f"duplicate source id: {source.id}")
        self.sources[source.id] = source
        self._touch()

    def add_element(self, element: EngineeringElement) -> None:
        missing = {e.source_id for e in element.evidence} - set(self.sources)
        if missing:
            raise ValueError(f"element references unknown source artifacts: {sorted(missing)}")
        self.graph.add_element(element)
        self._touch()

    def relate(self, source_id: str, relation: str, target_id: str) -> None:
        self.graph.relate(source_id, relation, target_id)
        self._touch()

    def add_geometry_record(self, element_id: str, geometry: GeometryRecord) -> None:
        if element_id not in self.graph.elements:
            raise KeyError(f"geometry references unknown element: {element_id}")
        if element_id in self.geometry_records:
            raise ValueError(f"element already has a canonical geometry record: {element_id}")
        if any(existing.id == geometry.id for existing in self.geometry_records.values()):
            raise ValueError(f"duplicate geometry record id: {geometry.id}")
        frame = self.spatial.frames.get(geometry.frame_id)
        if frame is None:
            raise KeyError(f"geometry references unknown spatial frame: {geometry.frame_id}")
        if frame.linear_unit.casefold() != geometry.unit.casefold():
            raise ValueError("geometry unit does not match its reference frame linear unit")
        self.geometry_records[element_id] = geometry
        self._touch()

    def add_derivation(self, derivation: DerivationRecord) -> None:
        if derivation.id in self.derivations:
            raise ValueError(f"duplicate derivation id: {derivation.id}")
        if derivation.output_element_id not in self.graph.elements:
            raise KeyError(f"derivation output element is unknown: {derivation.output_element_id}")
        unknown = set(derivation.input_refs) - (set(self.sources) | set(self.facts))
        if unknown:
            raise ValueError(f"derivation inputs are unknown: {sorted(unknown)}")
        self.derivations[derivation.id] = derivation
        self._touch()

    def add_approval(self, approval: ApprovalRecord) -> None:
        if approval.id in self.approvals:
            raise ValueError(f"duplicate approval id: {approval.id}")
        if not self._has_subject(approval.subject_id):
            raise KeyError(f"approval subject is unknown: {approval.subject_id}")
        unknown = set(approval.evidence_refs) - (set(self.sources) | set(self.facts))
        if unknown:
            raise ValueError(f"approval evidence is unknown: {sorted(unknown)}")
        self.approvals[approval.id] = approval
        self._touch()

    def add_fact(self, fact: Fact) -> None:
        key = fact.digest
        if key in self.facts:
            raise ValueError("duplicate fact digest")
        if not self._has_subject(fact.subject_id):
            raise KeyError(f"fact subject is unknown: {fact.subject_id}")
        unknown_sources = set(fact.source_refs) - (set(self.sources) | set(self.facts))
        if unknown_sources:
            raise ValueError(f"fact source references are unknown: {sorted(unknown_sources)}")
        if fact.derivation_ref:
            derivation = self.derivations.get(fact.derivation_ref)
            if derivation is None or derivation.output_element_id != fact.subject_id:
                raise ValueError("fact derivation reference is missing or targets another element")
        if fact.approval_ref:
            approval = self.approvals.get(fact.approval_ref)
            if approval is None or approval.subject_id != fact.subject_id or approval.decision != "approved":
                raise ValueError("fact approval reference is missing, mismatched or not approved")
        if fact.confidence == "approved" and not fact.approval_ref:
            raise ValueError("approved fact must point to a valid approval record")
        self.facts[key] = fact
        self._touch()

    def validate(self) -> dict[str, Any]:
        issues: list[dict[str, str]] = []
        for issue in self.model.validate():
            issues.append({"code": issue.split(":", 1)[0], "message": issue})
        for finding in self.graph.validate():
            issues.append({"code": finding.code, "message": finding.message,
                           "elements": ",".join(finding.element_ids)})
        known_surfaces = {surface_id for model in self.ground_models.values() for surface_id in model.surfaces}
        for transform in self.spatial.transforms.values():
            if (transform.source_frame_id not in self.spatial.frames or
                    transform.target_frame_id not in self.spatial.frames):
                issues.append({"code": "COORDINATE_TRANSFORM_FRAME_MISSING", "message": transform.id})
        for element_id, geometry in self.geometry_records.items():
            if element_id not in self.graph.elements:
                issues.append({"code": "GEOMETRY_ELEMENT_MISSING", "message": element_id})
            frame = self.spatial.frames.get(geometry.frame_id)
            if frame is None:
                issues.append({"code": "GEOMETRY_FRAME_MISSING", "message": f"{element_id}:{geometry.frame_id}"})
            elif frame.linear_unit.casefold() != geometry.unit.casefold():
                issues.append({"code": "GEOMETRY_UNIT_FRAME_MISMATCH", "message": element_id})
            try:
                geometry_report = geometry.validate()
                if not geometry_report["valid"]:
                    issues.append({"code": "GEOMETRY_INVALID", "message": f"{element_id}:{','.join(geometry_report['issues'])}"})
            except (TypeError, ValueError) as exc:
                issues.append({"code": "GEOMETRY_VALIDATION_ERROR", "message": f"{element_id}:{exc}"})
        for site in self.model.sites.values():
            registered = self.spatial.frames.get(site.reference_frame.id)
            if registered != site.reference_frame:
                issues.append({"code": "SITE_REFERENCE_FRAME_MISSING", "message": site.id})
            for element_id in site.boundary_element_ids:
                if element_id not in self.graph.elements:
                    issues.append({"code": "SITE_BOUNDARY_ELEMENT_MISSING", "message": f"{site.id}:{element_id}"})
            for surface_id in site.terrain_surface_ids:
                if surface_id not in known_surfaces:
                    issues.append({"code": "SITE_TERRAIN_SURFACE_MISSING", "message": f"{site.id}:{surface_id}"})
        for model in self.ground_models.values():
            ground_report = model.validate()
            for issue in ground_report["issues"]:
                issues.append({"code": issue["code"], "message": f"{model.id}:{issue.get('subject', '')}"})
            ground_refs = set()
            for surface in model.surfaces.values():
                ground_refs.update(surface.source_refs)
                ground_refs.update(vertex.source_ref for vertex in surface.vertices)
            for borehole in model.boreholes.values():
                ground_refs.update(borehole.source_refs)
                for stratum in borehole.strata:
                    ground_refs.update(stratum.evidence_refs)
                for observation in borehole.groundwater:
                    ground_refs.update(observation.evidence_refs)
            missing_ground_refs = ground_refs - set(self.sources)
            if missing_ground_refs:
                issues.append({"code": "GROUND_EVIDENCE_SOURCE_MISSING",
                               "message": f"{model.id}:{','.join(sorted(missing_ground_refs))}"})
        for element in self.graph.elements.values():
            confidence = getattr(element.confidence, "value", element.confidence)
            if confidence == "observed" and not element.evidence:
                issues.append({"code": "ELEMENT_OBSERVED_WITHOUT_SOURCE", "message": element.id})
            evidence_sources = {e.source_id for e in element.evidence}
            missing = evidence_sources - set(self.sources)
            if missing:
                issues.append({"code": "ELEMENT_EVIDENCE_SOURCE_MISSING", "message": f"{element.id}:{','.join(sorted(missing))}"})
            if confidence == "derived" and not any(d.output_element_id == element.id for d in self.derivations.values()):
                issues.append({"code": "ELEMENT_DERIVATION_MISSING", "message": element.id})
            if confidence == "approved" and not any(a.subject_id == element.id and a.decision == "approved"
                                                       and a.approver_id == element.approved_by
                                                       for a in self.approvals.values()):
                issues.append({"code": "ELEMENT_APPROVAL_MISSING", "message": element.id})
        known_fact_refs = set(self.facts)
        valid_refs = set(self.sources) | known_fact_refs
        for derivation in self.derivations.values():
            missing = set(derivation.input_refs) - valid_refs
            if missing:
                issues.append({"code": "DERIVATION_INPUT_MISSING", "message": f"{derivation.id}:{','.join(sorted(missing))}"})
            if derivation.output_element_id not in self.graph.elements:
                issues.append({"code": "DERIVATION_OUTPUT_MISSING", "message": derivation.id})
        for approval in self.approvals.values():
            missing = set(approval.evidence_refs) - valid_refs
            if missing:
                issues.append({"code": "APPROVAL_EVIDENCE_MISSING", "message": f"{approval.id}:{','.join(sorted(missing))}"})
            if not self._has_subject(approval.subject_id):
                issues.append({"code": "APPROVAL_SUBJECT_MISSING", "message": approval.id})
        for key, fact in self.facts.items():
            missing = set(fact.source_refs) - valid_refs
            if missing:
                issues.append({"code": "FACT_SOURCE_MISSING", "message": f"{key}:{','.join(sorted(missing))}"})
            if fact.derivation_ref:
                derivation = self.derivations.get(fact.derivation_ref)
                if derivation is None or derivation.output_element_id != fact.subject_id:
                    issues.append({"code": "FACT_DERIVATION_INVALID", "message": key})
            if fact.approval_ref:
                approval = self.approvals.get(fact.approval_ref)
                if approval is None or approval.subject_id != fact.subject_id or approval.decision != "approved":
                    issues.append({"code": "FACT_APPROVAL_INVALID", "message": key})
            if fact.confidence == "approved" and not fact.approval_ref:
                issues.append({"code": "FACT_APPROVAL_MISSING", "message": key})
        return {"valid": not issues, "project_id": self.id, "revision": self.revision,
                "hierarchy_revision": self.model.revision,
                "site_count": len(self.model.sites), "building_count": len(self.model.buildings),
                "level_count": len(self.model.levels), "element_count": len(self.graph.elements),
                "relationship_count": len(self.graph.relations), "source_count": len(self.sources),
                "fact_count": len(self.facts), "geometry_count": len(self.geometry_records),
                "ground_model_count": len(self.ground_models), "issues": issues}

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": "continuum-foundation/1",
            "project": {"id": self.model.id, "name": self.model.name,
                        "units": self.model.units, "revision": self.revision,
                        "hierarchy_revision": self.model.revision},
            "sites": [self.model.sites[k] for k in sorted(self.model.sites)],
            "buildings": [self.model.buildings[k] for k in sorted(self.model.buildings)],
            "levels": [self.model.levels[k] for k in sorted(self.model.levels)],
            "elements": [self.graph.elements[k] for k in sorted(self.graph.elements)],
            "geometries": [{"element_id": k, "geometry": self.geometry_records[k]}
                           for k in sorted(self.geometry_records)],
            "relationships": sorted(self.graph.relations),
            "sources": [self.sources[k] for k in sorted(self.sources)],
            "derivations": [self.derivations[k] for k in sorted(self.derivations)],
            "approvals": [self.approvals[k] for k in sorted(self.approvals)],
            "facts": [self.facts[k] for k in sorted(self.facts)],
            "reference_frames": [self.spatial.frames[k] for k in sorted(self.spatial.frames)],
            "coordinate_transforms": [self.spatial.transforms[k] for k in sorted(self.spatial.transforms)],
            "ground_models": [self.ground_models[k] for k in sorted(self.ground_models)],
        }

    @classmethod
    def from_snapshot(cls, snapshot: Mapping[str, Any], *, require_valid: bool = True) -> "FoundationProject":
        """Rehydrate the typed project aggregate from a canonical JSON snapshot."""
        if not isinstance(snapshot, Mapping) or snapshot.get("schema") != "continuum-foundation/1":
            raise ValueError("unsupported or malformed foundation snapshot schema")

        def mapping(data):
            if is_dataclass(data):
                return asdict(data)
            return dict(data)

        def unit_context(data):
            return data if isinstance(data, UnitContext) else UnitContext(**mapping(data))

        def reference_frame(data):
            values = mapping(data)
            values["local_origin"] = tuple(values.get("local_origin", (0.0, 0.0, 0.0)))
            return ReferenceFrame(**values)

        project_data = dict(snapshot["project"])
        result = cls(project_data["id"], project_data["name"], unit_context(project_data["units"]))

        for item in snapshot.get("sites", ()):
            data = mapping(item)
            data["reference_frame"] = reference_frame(data["reference_frame"])
            data["boundary_element_ids"] = tuple(data.get("boundary_element_ids", ()))
            data["terrain_surface_ids"] = tuple(data.get("terrain_surface_ids", ()))
            result.add_site(Site(**data))
        for item in snapshot.get("levels", ()):
            data = mapping(item)
            data["units"] = unit_context(data["units"])
            result.add_level(ProjectLevel(**data))
        for item in snapshot.get("buildings", ()):
            data = mapping(item)
            data["level_ids"] = tuple(data.get("level_ids", ()))
            result.add_building(Building(**data))

        for item in snapshot.get("reference_frames", ()):
            result.add_reference_frame(reference_frame(item))
        for item in snapshot.get("coordinate_transforms", ()):
            data = mapping(item)
            data["matrix"] = tuple(data["matrix"])
            result.add_transform(CoordinateTransform(**data))

        for item in snapshot.get("sources", ()):
            result.add_source(SourceArtifact(**mapping(item)))

        for item in snapshot.get("elements", ()):
            data = mapping(item)
            data["discipline"] = Discipline(data["discipline"])
            data["confidence"] = Confidence(data.get("confidence", "observed"))
            data["evidence"] = [Evidence(**dict(evidence)) for evidence in data.get("evidence", ())]
            geometry = data.get("geometry")
            if geometry is not None:
                geometry = mapping(geometry)
                geometry["points"] = tuple(Point3(**dict(point)) for point in geometry.get("points", ()))
                data["geometry"] = Geometry(**geometry)
            result.add_element(EngineeringElement(**data))

        for item in snapshot.get("geometries", ()):
            data = mapping(item)
            geometry_data = mapping(data["geometry"])
            geometry_data["vertices"] = tuple(Vec3(**mapping(v)) for v in geometry_data.get("vertices", ()))
            geometry_data["faces"] = tuple(tuple(face) for face in geometry_data.get("faces", ()))
            result.add_geometry_record(data["element_id"], GeometryRecord(**geometry_data))

        for relation in snapshot.get("relationships", ()):
            result.relate(*relation)

        for item in snapshot.get("derivations", ()):
            data = mapping(item)
            data["input_refs"] = tuple(data.get("input_refs", ()))
            result.derivations[data["id"]] = DerivationRecord(**data)
        for item in snapshot.get("approvals", ()):
            data = mapping(item)
            data["evidence_refs"] = tuple(data.get("evidence_refs", ()))
            result.approvals[data["id"]] = ApprovalRecord(**data)
        for item in snapshot.get("facts", ()):
            data = mapping(item)
            data["source_refs"] = tuple(data.get("source_refs", ()))
            fact = Fact(**data)
            result.facts[fact.digest] = fact

        if snapshot.get("ground_models"):
            from ..ground_model import GroundModel
            from ..terrain import TerrainSurface, SurveyVertex
            from ..ground import GeotechnicalBorehole, SoilStratum, GroundwaterObservation
            for raw_model in snapshot["ground_models"]:
                model_data = mapping(raw_model)
                surfaces_data = model_data.pop("surfaces", {})
                boreholes_data = model_data.pop("boreholes", {})
                model = GroundModel(**model_data)
                result.add_ground_model(model)
                for raw_surface in surfaces_data.values():
                    data = mapping(raw_surface)
                    data["vertices"] = tuple(SurveyVertex(**mapping(v)) for v in data.get("vertices", ()))
                    data["triangles"] = tuple(tuple(t) for t in data.get("triangles", ()))
                    data["source_refs"] = tuple(data.get("source_refs", ()))
                    data["breaklines"] = tuple(tuple(e) for e in data.get("breaklines", ()))
                    result.add_ground_surface(model.id, TerrainSurface(**data))
                for raw_borehole in boreholes_data.values():
                    data = mapping(raw_borehole)
                    data["strata"] = tuple(SoilStratum(**mapping(s)) for s in data.get("strata", ()))
                    data["source_refs"] = tuple(data.get("source_refs", ()))
                    data["groundwater"] = tuple(GroundwaterObservation(**mapping(g)) for g in data.get("groundwater", ()))
                    result.add_borehole(model.id, GeotechnicalBorehole(**data))

        # Preserve persisted sequence values instead of the number of replayed API calls.
        result.model.revision = int(project_data.get("hierarchy_revision", result.model.revision))
        result.revision = int(project_data.get("revision", result.revision))
        report = result.validate()
        if require_valid and not report["valid"]:
            raise ValueError("foundation snapshot failed validation: " + "; ".join(
                f"{item['code']}={item['message']}" for item in report["issues"]))
        return result

    def digest(self) -> str:
        return canonical_digest(self.snapshot())
