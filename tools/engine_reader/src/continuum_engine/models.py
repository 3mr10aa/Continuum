from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class Unit(str, Enum):
    MM = "mm"
    CM = "cm"
    M = "m"
    IN = "in"
    FT = "ft"
    PIXEL = "px"
    UNITLESS = "unitless"


UNIT_TO_MM: dict[Unit, float] = {
    Unit.MM: 1.0, Unit.CM: 10.0, Unit.M: 1000.0,
    Unit.IN: 25.4, Unit.FT: 304.8,
}


class Certainty(str, Enum):
    OBSERVED = "observed"
    DERIVED = "derived"
    INFERRED = "inferred"
    ASSUMED = "assumed"
    APPROVED = "approved"


class AcceptanceStatus(str, Enum):
    REJECTED = "REJECTED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    STRUCTURE_VALID = "STRUCTURE_VALID"
    GEOMETRY_CHECKS_PASSED = "GEOMETRY_CHECKS_PASSED"


class EntityKind(str, Enum):
    LINE = "line"
    POLYLINE = "polyline"
    CIRCLE = "circle"
    ARC = "arc"
    ELLIPSE = "ellipse"
    SPLINE = "spline"
    POINT = "point"
    TEXT = "text"
    DIMENSION = "dimension"
    SOLID = "solid"
    HATCH = "hatch"
    UNKNOWN = "unknown"


class ElementKind(str, Enum):
    WALL = "wall"
    FLOOR = "floor"
    STAGE = "stage"
    STAIR = "stair"
    RETRACTABLE_SEATING = "retractable_seating"
    COURT = "court"
    WALL_BARS = "wall_bars"
    DOOR = "door"
    WINDOW = "window"
    EQUIPMENT = "equipment"
    UNKNOWN = "unknown"


@dataclass(slots=True)
class DecisionRecord:
    action: str
    certainty: Certainty
    reason: str
    before: dict[str, Any] = field(default_factory=dict)
    after: dict[str, Any] = field(default_factory=dict)
    decision_id: str | None = None
    approved_by: str | None = None
    approval_note: str | None = None

    def __post_init__(self) -> None:
        if self.certainty == Certainty.APPROVED:
            if not (self.approved_by and self.approval_note and self.decision_id):
                raise ValueError(
                    "لا يمكن تعيين approved دون اعتماد بشري صريح: decision_id وapproved_by وapproval_note."
                )


@dataclass(slots=True)
class SourceRef:
    file: str
    entity_id: str | None = None
    layer: str | None = None
    page: int | None = None
    pixel_bbox: list[float] | None = None
    original_entity_type: str | None = None
    block_path: list[str] = field(default_factory=list)
    transform_chain: list[dict[str, Any]] = field(default_factory=list)
    raw_dxf: dict[str, Any] = field(default_factory=dict)
    layout: str | None = None


@dataclass(slots=True)
class PlanEntity:
    kind: EntityKind
    source: SourceRef
    points: list[list[float]] = field(default_factory=list)
    center: list[float] | None = None
    radius: float | None = None
    start_angle_deg: float | None = None
    end_angle_deg: float | None = None
    text: str | None = None
    certainty: Certainty = Certainty.OBSERVED
    approval_id: str | None = None
    approved_by: str | None = None
    approval_note: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.certainty == Certainty.APPROVED and not (
            self.approval_id and self.approved_by and self.approval_note
        ):
            raise ValueError(
                "لا يمكن تعيين PlanEntity على approved دون approval_id وapproved_by وapproval_note."
            )


@dataclass(slots=True)
class PlanDocument:
    source_file: str
    source_format: str
    source_unit: Unit
    normalized_unit: Unit = Unit.MM
    entities: list[PlanEntity] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    decisions: list[DecisionRecord] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class QAIssue:
    code: str
    severity: str
    message: str
    element_id: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    recommendation: str | None = None


@dataclass(slots=True)
class QAReport:
    status: str
    issues: list[QAIssue] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    limitations: list[str] = field(default_factory=list)
    acceptance_basis: list[str] = field(default_factory=list)

    @property
    def error_count(self) -> int:
        return sum(i.severity == "error" for i in self.issues)

    @property
    def warning_count(self) -> int:
        return sum(i.severity == "warning" for i in self.issues)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "metrics": self.metrics,
            "issues": [asdict(i) for i in self.issues],
            "limitations": self.limitations,
            "acceptance_basis": self.acceptance_basis,
        }


def source_name(path: str | Path) -> str:
    return Path(path).name
