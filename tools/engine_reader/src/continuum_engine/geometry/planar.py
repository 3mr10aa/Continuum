from __future__ import annotations

from collections import Counter
from typing import Any

from shapely import LineString, Polygon

from ..models import PlanDocument


def summarize_plan(doc: PlanDocument) -> dict[str, Any]:
    by_kind = Counter(e.kind.value for e in doc.entities)
    by_layer = Counter((e.source.layer or "<none>") for e in doc.entities)
    return {"source_file": doc.source_file, "format": doc.source_format,
            "source_unit": doc.source_unit.value, "entity_count": len(doc.entities),
            "entities_by_kind": dict(by_kind), "entities_by_layer": dict(by_layer),
            "warnings": doc.warnings}


def check_polygon(points: list[list[float]]) -> dict[str, Any]:
    poly = Polygon(points)
    return {"valid": bool(poly.is_valid), "area_mm2": float(poly.area),
            "reason": None if poly.is_valid else "self-intersection or malformed ring"}


def line_length_mm(points: list[list[float]]) -> float:
    return float(LineString(points).length)
