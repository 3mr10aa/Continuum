"""Resources, crews, production rates and rate build-up for priced BOQ items.

A rate is never a number typed into the BOQ. It is either a market rate with a
source and a validity window, or a build-up from explicit resources: crew hours
per unit of work, equipment hours per unit, and material consumption per unit.
Both routes keep the evidence that produced them.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Iterable, Mapping

from ..core.contracts import canonical_digest

__all__ = [
    "Supplier",
    "Resource",
    "CrewLine",
    "Productivity",
    "ResourceLibrary",
    "RateBuildUp",
    "RateError",
    "build_up_rate",
]

RESOURCE_KINDS = ("labour", "equipment", "material", "subcontract")


class RateError(ValueError):
    """A rate cannot be established from the supplied evidence."""


@dataclass(frozen=True)
class Supplier:
    id: str
    name_en: str
    name_ar: str = ""
    contact: str = ""
    source_ref: str = ""

    def __post_init__(self):
        if not self.id.strip() or not self.name_en.strip():
            raise RateError("supplier requires an id and a name")


@dataclass(frozen=True)
class Resource:
    id: str
    kind: str
    name_en: str
    unit: str
    unit_cost: float
    currency: str
    source_ref: str
    valid_from: date
    name_ar: str = ""
    supplier_id: str | None = None
    valid_to: date | None = None

    def __post_init__(self):
        if not self.id.strip() or not self.name_en.strip():
            raise RateError("resource requires an id and a name")
        if self.kind not in RESOURCE_KINDS:
            raise RateError(f"unsupported resource kind: {self.kind}")
        if not self.unit.strip():
            raise RateError("resource requires a unit")
        if not math.isfinite(self.unit_cost) or self.unit_cost < 0:
            raise RateError("resource unit cost must be finite and non-negative")
        if not self.currency.strip():
            raise RateError("resource requires a currency")
        if not self.source_ref.strip():
            raise RateError("resource cost requires a source reference")
        if self.valid_to is not None and self.valid_to < self.valid_from:
            raise RateError("resource validity window is inverted")
        if self.kind == "material" and not self.supplier_id:
            raise RateError("material resources must be linked to a supplier")

    def valid_on(self, day: date) -> bool:
        return self.valid_from <= day and (self.valid_to is None or day <= self.valid_to)


@dataclass(frozen=True)
class CrewLine:
    resource_id: str
    count: float

    def __post_init__(self):
        if self.count <= 0 or not math.isfinite(self.count):
            raise RateError("crew line count must be positive and finite")


@dataclass(frozen=True)
class Productivity:
    """How much work one crew completes per hour, with its resource build-up."""

    key: str
    match: str
    unit: str
    output_per_hour: float
    crew: tuple[CrewLine, ...] = ()
    equipment: tuple[CrewLine, ...] = ()
    material_consumption: Mapping[str, float] = field(default_factory=dict)
    notes: str = ""

    def __post_init__(self):
        if not self.key.strip():
            raise RateError("productivity requires a key")
        if self.match not in ("item_key", "category"):
            raise RateError("productivity match must be 'item_key' or 'category'")
        if not self.unit.strip():
            raise RateError("productivity requires a unit")
        if not math.isfinite(self.output_per_hour) or self.output_per_hour <= 0:
            raise RateError("productivity output per hour must be positive and finite")
        for quantity in self.material_consumption.values():
            if not math.isfinite(quantity) or quantity < 0:
                raise RateError("material consumption must be finite and non-negative")


@dataclass(frozen=True)
class RateBuildUp:
    unit_rate: float
    currency: str
    labour_cost: float
    equipment_cost: float
    material_cost: float
    direct_cost: float
    overhead: float
    profit: float
    output_per_hour: float
    resource_ids: tuple[str, ...]
    supplier_ids: tuple[str, ...]
    detail: tuple[dict[str, Any], ...]
    digest: str


class ResourceLibrary:
    """Suppliers, priced resources and production rates, with explicit validation."""

    def __init__(self):
        self.suppliers: dict[str, Supplier] = {}
        self.resources: dict[str, Resource] = {}
        self.productivities: list[Productivity] = []

    def add_supplier(self, supplier: Supplier) -> None:
        if supplier.id in self.suppliers:
            raise RateError(f"duplicate supplier id: {supplier.id}")
        self.suppliers[supplier.id] = supplier

    def add_resource(self, resource: Resource) -> None:
        if resource.id in self.resources:
            raise RateError(f"duplicate resource id: {resource.id}")
        if resource.supplier_id is not None and resource.supplier_id not in self.suppliers:
            raise RateError(f"resource {resource.id} references unknown supplier {resource.supplier_id}")
        self.resources[resource.id] = resource

    def add_productivity(self, productivity: Productivity) -> None:
        for line in productivity.crew:
            resource = self._require(productivity, line.resource_id, "labour")
            if resource.unit != "hr":
                raise RateError(f"crew resource {resource.id} must be priced per hour")
        for line in productivity.equipment:
            resource = self._require(productivity, line.resource_id, "equipment")
            if resource.unit != "hr":
                raise RateError(f"equipment resource {resource.id} must be priced per hour")
        for resource_id in productivity.material_consumption:
            self._require(productivity, resource_id, "material")
        keys = [(p.match, p.key) for p in self.productivities]
        if (productivity.match, productivity.key) in keys:
            raise RateError(f"duplicate productivity for {productivity.match}={productivity.key}")
        self.productivities.append(productivity)

    def _require(self, productivity: Productivity, resource_id: str, kind: str) -> Resource:
        resource = self.resources.get(resource_id)
        if resource is None:
            raise RateError(f"productivity {productivity.key} references unknown resource {resource_id}")
        if resource.kind != kind:
            raise RateError(f"productivity {productivity.key} uses {resource_id} as {kind} but it is {resource.kind}")
        return resource

    def productivity_for(self, item_key: str, category: str) -> Productivity | None:
        for productivity in self.productivities:
            if productivity.match == "item_key" and productivity.key == item_key:
                return productivity
        for productivity in self.productivities:
            if productivity.match == "category" and productivity.key == category:
                return productivity
        return None

    def resource(self, resource_id: str) -> Resource:
        try:
            return self.resources[resource_id]
        except KeyError:
            raise RateError(f"unknown resource: {resource_id}") from None

    def supplier_of(self, resource: Resource) -> Supplier | None:
        return self.suppliers.get(resource.supplier_id) if resource.supplier_id else None


def _hourly(lines: Iterable[CrewLine], library: ResourceLibrary, as_of: date, currency: str) -> tuple[float, list[dict[str, Any]], list[str], list[str]]:
    total = 0.0
    detail: list[dict[str, Any]] = []
    resource_ids: list[str] = []
    supplier_ids: list[str] = []
    for line in lines:
        resource = library.resource(line.resource_id)
        if resource.currency != currency:
            raise RateError(f"resource {resource.id} is priced in {resource.currency}, not {currency}")
        if not resource.valid_on(as_of):
            raise RateError(f"resource {resource.id} cost is not valid on {as_of.isoformat()}")
        cost = line.count * resource.unit_cost
        total += cost
        detail.append({"resource_id": resource.id, "name": resource.name_en, "count": line.count,
                       "unit": resource.unit, "unit_cost": resource.unit_cost, "cost_per_hour": cost,
                       "source_ref": resource.source_ref})
        resource_ids.append(resource.id)
        if resource.supplier_id:
            supplier_ids.append(resource.supplier_id)
    return total, detail, resource_ids, supplier_ids


def build_up_rate(productivity: Productivity, library: ResourceLibrary, *, as_of: date, currency: str,
                  overhead_pct: float = 0.0, profit_pct: float = 0.0) -> RateBuildUp:
    """Build a unit rate from crew, equipment and material evidence."""
    if overhead_pct < 0 or profit_pct < 0:
        raise RateError("overhead and profit percentages cannot be negative")
    labour_hourly, labour_detail, labour_ids, labour_suppliers = _hourly(productivity.crew, library, as_of, currency)
    equipment_hourly, equipment_detail, equipment_ids, equipment_suppliers = _hourly(
        productivity.equipment, library, as_of, currency)
    material_cost = 0.0
    material_detail: list[dict[str, Any]] = []
    material_ids: list[str] = []
    material_suppliers: list[str] = []
    for resource_id, quantity in productivity.material_consumption.items():
        resource = library.resource(resource_id)
        if resource.currency != currency:
            raise RateError(f"resource {resource.id} is priced in {resource.currency}, not {currency}")
        if not resource.valid_on(as_of):
            raise RateError(f"resource {resource.id} cost is not valid on {as_of.isoformat()}")
        cost = quantity * resource.unit_cost
        material_cost += cost
        material_detail.append({"resource_id": resource.id, "name": resource.name_en, "quantity": quantity,
                                "unit": resource.unit, "unit_cost": resource.unit_cost, "cost_per_unit": cost,
                                "source_ref": resource.source_ref, "supplier_id": resource.supplier_id})
        material_ids.append(resource.id)
        if resource.supplier_id:
            material_suppliers.append(resource.supplier_id)
    labour_cost = labour_hourly / productivity.output_per_hour
    equipment_cost = equipment_hourly / productivity.output_per_hour
    direct = labour_cost + equipment_cost + material_cost
    overhead = direct * overhead_pct
    profit = (direct + overhead) * profit_pct
    unit_rate = direct + overhead + profit
    detail = tuple(labour_detail + equipment_detail + material_detail)
    resource_ids = tuple(sorted(set(labour_ids + equipment_ids + material_ids)))
    supplier_ids = tuple(sorted(set(labour_suppliers + equipment_suppliers + material_suppliers)))
    payload = {"key": productivity.key, "match": productivity.match, "unit": productivity.unit,
               "output_per_hour": productivity.output_per_hour, "currency": currency,
               "labour": labour_cost, "equipment": equipment_cost, "material": material_cost,
               "overhead_pct": overhead_pct, "profit_pct": profit_pct, "unit_rate": unit_rate,
               "resources": resource_ids, "as_of": as_of.isoformat()}
    return RateBuildUp(unit_rate=unit_rate, currency=currency, labour_cost=labour_cost,
                       equipment_cost=equipment_cost, material_cost=material_cost, direct_cost=direct,
                       overhead=overhead, profit=profit, output_per_hour=productivity.output_per_hour,
                       resource_ids=resource_ids, supplier_ids=supplier_ids, detail=detail,
                       digest=canonical_digest(payload))
