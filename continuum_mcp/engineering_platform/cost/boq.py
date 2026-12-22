"""Bill of quantities: stable item codes, priced lines and project totals."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any

from ..core.contracts import canonical_digest
from .pricing import MarkupPolicy, PricedItem, RateBook, price_group
from .resources import ResourceLibrary
from .takeoff import TakeoffResult

__all__ = ["CATEGORY_CODES", "BOQItem", "BOQ", "build_boq", "BOQ_COLUMNS"]

CATEGORY_CODES: dict[str, str] = {
    "earthworks": "31.20",
    "concrete": "03.30",
    "formwork": "03.10",
    "reinforcement": "03.20",
    "masonry": "04.20",
    "insulation": "07.20",
    "openings": "08.10",
}

BOQ_COLUMNS = ("code", "description_en", "description_ar", "unit", "quantity", "unit_rate", "amount",
               "currency", "category", "element_count", "rate_basis", "rate_source", "resource_ids",
               "supplier_ids", "notes")


@dataclass(frozen=True)
class BOQItem:
    code: str
    item_key: str
    category: str
    description_en: str
    description_ar: str
    unit: str
    quantity: float
    element_count: int
    element_ids: tuple[str, ...]
    rule_ids: tuple[str, ...]
    formulas: tuple[str, ...]
    unit_rate: float | None
    amount: float | None
    currency: str
    rate_basis: str | None
    rate_source: str
    resource_ids: tuple[str, ...] = ()
    supplier_ids: tuple[str, ...] = ()
    note: str = ""

    @property
    def priced(self) -> bool:
        return self.unit_rate is not None and self.amount is not None

    def row(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "description_en": self.description_en,
            "description_ar": self.description_ar,
            "unit": self.unit,
            "quantity": round(self.quantity, 4),
            "unit_rate": round(self.unit_rate, 2) if self.unit_rate is not None else "",
            "amount": round(self.amount, 2) if self.amount is not None else "",
            "currency": self.currency,
            "category": self.category,
            "element_count": self.element_count,
            "rate_basis": self.rate_basis or "unpriced",
            "rate_source": self.rate_source,
            "resource_ids": ", ".join(self.resource_ids),
            "supplier_ids": ", ".join(self.supplier_ids),
            "notes": self.note,
        }

    def as_dict(self) -> dict[str, Any]:
        payload = self.row()
        payload.update({"item_key": self.item_key, "element_ids": list(self.element_ids),
                        "rule_ids": list(self.rule_ids), "formulas": list(self.formulas)})
        return payload


@dataclass(frozen=True)
class BOQ:
    project_id: str
    project_name: str
    model_digest: str
    currency: str
    as_of: date
    items: tuple[BOQItem, ...]
    subtotal: float
    overhead_amount: float
    profit_amount: float
    contingency_amount: float
    total: float
    markup: MarkupPolicy
    findings: tuple[dict[str, Any], ...]
    generated_at: str
    digest: str

    @property
    def priced_items(self) -> tuple[BOQItem, ...]:
        return tuple(item for item in self.items if item.priced)

    @property
    def unpriced_items(self) -> tuple[BOQItem, ...]:
        return tuple(item for item in self.items if not item.priced)

    def totals_by_category(self) -> dict[str, float]:
        totals: dict[str, float] = {}
        for item in self.items:
            if item.amount is not None:
                totals[item.category] = round(totals.get(item.category, 0.0) + item.amount, 2)
        return dict(sorted(totals.items()))

    def as_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id, "project_name": self.project_name,
            "model_digest": self.model_digest, "currency": self.currency, "as_of": self.as_of.isoformat(),
            "items": [item.as_dict() for item in self.items],
            "subtotal": round(self.subtotal, 2), "overhead_amount": round(self.overhead_amount, 2),
            "profit_amount": round(self.profit_amount, 2), "contingency_amount": round(self.contingency_amount, 2),
            "total": round(self.total, 2), "markup": vars(self.markup),
            "priced_items": len(self.priced_items), "unpriced_items": len(self.unpriced_items),
            "totals_by_category": self.totals_by_category(),
            "findings": [dict(f) for f in self.findings], "generated_at": self.generated_at,
            "digest": self.digest,
        }


def build_boq(takeoff: TakeoffResult, *, library: ResourceLibrary, rate_book: RateBook, as_of: date,
              currency: str, markup: MarkupPolicy | None = None, project_name: str = "",
              rate_overhead_pct: float = 0.0, rate_profit_pct: float = 0.0) -> BOQ:
    """Turn measured quantities into a priced BOQ.

    ``rate_overhead_pct`` and ``rate_profit_pct`` belong to the rate build-up.
    Leave them at zero and use ``markup`` so overhead and profit are applied
    once, at BOQ level; if both are used a finding records the double markup.
    """
    markup = markup or MarkupPolicy()
    findings: list[dict[str, Any]] = []
    priced: list[PricedItem] = []
    ordered = sorted(takeoff.item_totals.items(),
                     key=lambda kv: (CATEGORY_CODES.get(kv[1]["category"], "99"), kv[1]["unit"], kv[0]))
    counters: dict[str, int] = {}
    items: list[BOQItem] = []
    for item_key, bucket in ordered:
        category = bucket["category"]
        prefix = CATEGORY_CODES.get(category)
        if prefix is None:
            findings.append({"code": "UNMAPPED_BOQ_CATEGORY", "item_key": item_key, "category": category})
            continue
        counters[category] = counters.get(category, 0) + 1
        code = f"{prefix}.{counters[category]:03d}"
        price = price_group(item_key=item_key, category=category, unit=bucket["unit"],
                            quantity=bucket["quantity"], library=library, rate_book=rate_book,
                            as_of=as_of, currency=currency,
                            overhead_pct=rate_overhead_pct, profit_pct=rate_profit_pct)
        priced.append(price)
        if not price.priced:
            findings.append({"code": "BOQ_ITEM_UNPRICED", "item_key": item_key, "code_ref": code,
                             "unit": bucket["unit"], "quantity": bucket["quantity"], "reason": price.note})
        if price.markup_in_rate and not markup.is_zero:
            findings.append({"code": "DOUBLE_MARKUP_RISK", "item_key": item_key, "code_ref": code,
                             "reason": "Rate build-up already includes overhead/profit and BOQ markup is also applied."})
        formulas = sorted({q.formula for q in takeoff.quantities if q.item_key == item_key})
        items.append(BOQItem(
            code=code, item_key=item_key, category=category,
            description_en=bucket["description_en"], description_ar=bucket["description_ar"],
            unit=bucket["unit"], quantity=bucket["quantity"], element_count=bucket["element_count"],
            element_ids=tuple(bucket["element_ids"]), rule_ids=tuple(sorted(bucket["rule_ids"])),
            formulas=tuple(formulas), unit_rate=price.unit_rate, amount=price.amount, currency=currency,
            rate_basis=price.rate_basis, rate_source=price.rate_source,
            resource_ids=price.resource_ids, supplier_ids=price.supplier_ids, note=price.note))
    subtotal = round(sum(item.amount for item in items if item.amount is not None), 2)
    overhead = round(subtotal * markup.overhead_pct, 2)
    profit = round((subtotal + overhead) * markup.profit_pct, 2)
    contingency = round((subtotal + overhead + profit) * markup.contingency_pct, 2)
    total = round(subtotal + overhead + profit + contingency, 2)
    generated_at = datetime.now(timezone.utc).isoformat()
    payload = {"project_id": takeoff.project_id, "model_digest": takeoff.model_digest,
               "currency": currency, "as_of": as_of.isoformat(),
               "items": [item.as_dict() for item in items], "subtotal": subtotal,
               "markup": vars(markup), "total": total}
    return BOQ(project_id=takeoff.project_id, project_name=project_name or takeoff.project_id,
               model_digest=takeoff.model_digest, currency=currency, as_of=as_of, items=tuple(items),
               subtotal=subtotal, overhead_amount=overhead, profit_amount=profit,
               contingency_amount=contingency, total=total, markup=markup,
               findings=tuple(findings), generated_at=generated_at,
               digest=canonical_digest(payload))
