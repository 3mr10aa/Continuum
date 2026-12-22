"""Stable, dependency-free contracts for Continuum's engineering domain engines."""
from __future__ import annotations
from dataclasses import dataclass, field, is_dataclass, asdict
from enum import Enum
from typing import Any, Mapping, Protocol, Sequence
from pathlib import Path
import hashlib, json, math

class Confidence(str, Enum):
    OBSERVED='observed'; DERIVED='derived'; INFERRED='inferred'; ASSUMED='assumed'; APPROVED='approved'

class Acceptance(str, Enum):
    REJECTED='rejected'; REVIEW_REQUIRED='review_required'; STRUCTURE_VALID='structure_valid'; GEOMETRY_CHECKS_PASSED='geometry_checks_passed'

class Discipline(str, Enum):
    ARCHITECTURE='architecture'; STRUCTURE='structure'; MECHANICAL='mechanical'; ELECTRICAL='electrical'; PLUMBING='plumbing'; FIRE='fire'; CIVIL='civil'; GEOTECHNICAL='geotechnical'; CONSTRUCTION='construction'; OPERATIONS='operations'

@dataclass(frozen=True)
class UnitContext:
    length: str
    angle: str = 'rad'
    area: str | None = None
    volume: str | None = None
    source: str = 'declared'
    to_mm: float | None = None
    area_to_mm2: float | None = None
    volume_to_mm3: float | None = None
    mass_unit: str | None = None
    force_unit: str | None = None
    def __post_init__(self):
        if not self.length.strip(): raise ValueError('length unit is required')
        if self.to_mm is not None and (not math.isfinite(self.to_mm) or self.to_mm <= 0):
            raise ValueError('to_mm must be finite and positive')
        if self.to_mm is None and self.source != 'unknown':
            raise ValueError('Unknown conversion must be explicitly marked source=unknown')
        if self.area_to_mm2 is not None and (not math.isfinite(self.area_to_mm2) or self.area_to_mm2 <= 0):
            raise ValueError('area_to_mm2 must be finite and positive')
        if self.volume_to_mm3 is not None and (not math.isfinite(self.volume_to_mm3) or self.volume_to_mm3 <= 0):
            raise ValueError('volume_to_mm3 must be finite and positive')

    @classmethod
    def declared(cls, unit: str, source: str = 'declared'):
        from .units import length_factor_to_mm
        factor=length_factor_to_mm(unit)
        return cls(unit, source=source, to_mm=factor, area_to_mm2=factor**2, volume_to_mm3=factor**3)

    def require_length_factor(self) -> float:
        if self.to_mm is None: raise ValueError('length unit is unresolved')
        return self.to_mm

    def length_to_mm(self, value: float) -> float:
        if not math.isfinite(value): raise ValueError('length must be finite')
        return value*self.require_length_factor()

    def area_to_mm2_value(self, value: float) -> float:
        if not math.isfinite(value): raise ValueError('area must be finite')
        factor=self.area_to_mm2 if self.area_to_mm2 is not None else self.require_length_factor()**2
        return value*factor

    def volume_to_mm3_value(self, value: float) -> float:
        if not math.isfinite(value): raise ValueError('volume must be finite')
        factor=self.volume_to_mm3 if self.volume_to_mm3 is not None else self.require_length_factor()**3
        return value*factor

@dataclass(frozen=True)
class Evidence:
    source_id: str
    source_type: str
    source_handle: str | None = None
    confidence: Confidence = Confidence.OBSERVED
    method: str = 'direct_read'
    notes: str = ''
    source_digest: str | None = None
    locator: str | None = None
    transform_chain: tuple[str, ...] = ()
    raw_value: Any = None
    def __post_init__(self):
        if not self.source_id or not self.source_type or not self.method:
            raise ValueError('evidence requires source id, source type and extraction method')
        if self.source_digest is not None and (len(self.source_digest)!=64 or any(c not in '0123456789abcdefABCDEF' for c in self.source_digest)):
            raise ValueError('evidence source_digest must be a SHA-256 hex digest')

@dataclass(frozen=True)
class Point3:
    x: float; y: float; z: float = 0.0

@dataclass(frozen=True)
class Geometry:
    kind: str
    points: tuple[Point3, ...] = ()
    closed: bool = False
    raw: Mapping[str, Any] = field(default_factory=dict)
    def __post_init__(self):
        if not self.kind: raise ValueError('geometry kind is required')
        for point in self.points:
            if not all(math.isfinite(v) for v in (point.x,point.y,point.z)):
                raise ValueError('geometry coordinates must be finite')

@dataclass
class EngineeringElement:
    id: str
    discipline: Discipline
    kind: str
    geometry: Geometry | None
    properties: dict[str, Any] = field(default_factory=dict)
    evidence: list[Evidence] = field(default_factory=list)
    confidence: Confidence = Confidence.OBSERVED
    approved_by: str | None = None
    def __post_init__(self):
        if not isinstance(self.id,str) or not self.id.strip(): raise ValueError('Element id cannot be empty')
        if not self.kind: raise ValueError('Element kind cannot be empty')
        if self.confidence == Confidence.APPROVED and not self.approved_by:
            raise ValueError('Approved elements require approved_by')

@dataclass
class Finding:
    code: str; severity: str; message: str; element_ids: tuple[str,...] = (); details: dict[str,Any] = field(default_factory=dict)
    def __post_init__(self):
        if not self.code or not self.message: raise ValueError('finding code and message are required')
        if self.severity.lower() not in {'error','warning','review','info'}: raise ValueError('invalid finding severity')

@dataclass
class EngineResult:
    engine: str; version: str; elements: list[EngineeringElement] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list); metrics: dict[str,Any] = field(default_factory=dict)
    acceptance: Acceptance = Acceptance.REVIEW_REQUIRED
    performed_checks: tuple[str, ...] = ()
    declared_scope: str = 'model_quality_assurance'

@dataclass(frozen=True)
class EngineContext:
    project_id: str
    units: UnitContext
    options: Mapping[str,Any] = field(default_factory=dict)
    reference_frame_id: str | None = None

class EngineeringEngine(Protocol):
    name: str
    version: str
    disciplines: Sequence[Discipline]
    def run(self, elements: Sequence[EngineeringElement], context: EngineContext) -> EngineResult: ...

def _canonical_value(value: Any):
    if is_dataclass(value): return _canonical_value(asdict(value))
    if isinstance(value, Enum): return value.value
    if isinstance(value, Path): return str(value)
    if isinstance(value, Mapping): return {str(k):_canonical_value(v) for k,v in sorted(value.items(),key=lambda item:str(item[0]))}
    if isinstance(value,(list,tuple)): return [_canonical_value(v) for v in value]
    if isinstance(value,(set,frozenset)):
        converted=[_canonical_value(v) for v in value]
        return sorted(converted,key=lambda v:json.dumps(v,sort_keys=True,ensure_ascii=False,default=str))
    if isinstance(value,float) and not math.isfinite(value): raise ValueError('non-finite numbers cannot be canonically hashed')
    if value is None or isinstance(value,(str,int,float,bool)): return value
    return str(value)


def stable_id(namespace: str, *parts: str) -> str:
    if not namespace: raise ValueError('stable ID namespace is required')
    raw=json.dumps(_canonical_value((namespace,*parts)),separators=(',',':'),ensure_ascii=False).encode('utf-8')
    return f'{namespace}:{hashlib.sha256(raw).hexdigest()[:24]}'


def canonical_digest(data: Any) -> str:
    raw=json.dumps(_canonical_value(data), sort_keys=True, separators=(',',':'), ensure_ascii=False, allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()
