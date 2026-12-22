"""Price BOQ groups from market rates or resource build-ups, never from thin air.

Each priced item records which route produced its rate, the source behind it and
the resources it consumes. A group with no usable rate stays unpriced and is
reported; it is never priced at zero.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from .resources import RateBuildUp, RateError, ResourceLibrary, build_up_rate

__all__ = ["MarketRate", "RateBook", "PricedItem", "MarkupPolicy", "price_group", "PricingError"]


class PricingError(ValueError):
    """Pricing cannot proceed with the supplied evidence."""


@dataclass(frozen=True)
class MarketRate:
    item_key: str
    unit: str
    rate: float
    currency: str
    source_ref: str
    valid_from: date
    valid_to: date | None = None

    def __post_init__(self):
        if not self.item_key.strip() or not self.unit.strip():
            raise PricingError("market rate requires an item key and a unit")
        if self.rate < 0:
            raise PricingError("market rate cannot be negative")
        if not self.source_ref.strip():
            raise PricingError("market rate requires a source reference")
        if self.valid_to is not None and self.valid_to < self.valid_from:
            raise PricingError("market rate validity window is inverted")

    def valid_on(self, day: date) -> bool:
        return self.valid_from <= day and (self.valid_to is None or day <= self.valid_to)


@dataclass(frozen=True)
class RateBook:
    rates: tuple[MarketRate, ...] = ()

    def valid_rate(self, item_key: str, unit: str, as_of: date, currency: str) -> MarketRate | None:
        matches = [r for r in self.rates
                   if r.item_key == item_key and r.unit == unit and r.currency == currency and r.valid_on(as_of)]
        if len(matches) > 1:
            raise PricingError(f"more than one valid market rate for {item_key} on {as_of.isoformat()}")
        return matches[0] if matches else None


@dataclass(frozen=True)
class MarkupPolicy:
    overhead_pct: float = 0.0
    profit_pct: float = 0.0
    contingency_pct: float = 0.0

    def __post_init__(self):
        for name in ("overhead_pct", "profit_pct", "contingency_pct"):
            value = getattr(self, name)
            if value < 0:
                raise PricingError(f"{name} cannot be negative")

    @property
    def is_zero(self) -> bool:
        return self.overhead_pct == 0 and self.profit_pct == 0 and self.contingency_pct == 0


@dataclass(frozen=True)
class PricedItem:
    item_key: str
    unit: str
    quantity: float
    unit_rate: float | None
    amount: float | None
    currency: str
    rate_basis: str | None
    rate_source: str
    resource_ids: tuple[str, ...] = ()
    supplier_ids: tuple[str, ...] = ()
    build_up: RateBuildUp | None = None
    markup_in_rate: bool = False
    note: str = ""

    @property
    def priced(self) -> bool:
        return self.unit_rate is not None and self.amount is not None


def price_group(*, item_key: str, category: str, unit: str, quantity: float, library: ResourceLibrary,
                rate_book: RateBook, as_of: date, currency: str,
                overhead_pct: float = 0.0, profit_pct: float = 0.0) -> PricedItem:
    """Price one BOQ group. Market rate first, then a resource build-up."""
    if quantity < 0:
        raise PricingError("quantity cannot be negative")
    market = rate_book.valid_rate(item_key, unit, as_of, currency)
    if market is not None:
        amount = round(quantity * market.rate, 2)
        return PricedItem(item_key=item_key, unit=unit, quantity=quantity, unit_rate=market.rate,
                          amount=amount, currency=currency, rate_basis="market",
                          rate_source=market.source_ref,
                          note=f"market rate valid {market.valid_from.isoformat()}"
                               + (f" to {market.valid_to.isoformat()}" if market.valid_to else ""))
    productivity = library.productivity_for(item_key, category)
    if productivity is None:
        return PricedItem(item_key=item_key, unit=unit, quantity=quantity, unit_rate=None, amount=None,
                          currency=currency, rate_basis=None, rate_source="",
                          note="no market rate and no production rate for this item")
    if productivity.unit != unit:
        return PricedItem(item_key=item_key, unit=unit, quantity=quantity, unit_rate=None, amount=None,
                          currency=currency, rate_basis=None, rate_source="",
                          note=f"production rate unit {productivity.unit} does not match BOQ unit {unit}")
    try:
        build_up = build_up_rate(productivity, library, as_of=as_of, currency=currency,
                                 overhead_pct=overhead_pct, profit_pct=profit_pct)
    except RateError as exc:
        return PricedItem(item_key=item_key, unit=unit, quantity=quantity, unit_rate=None, amount=None,
                          currency=currency, rate_basis=None, rate_source="", note=str(exc))
    amount = round(quantity * build_up.unit_rate, 2)
    return PricedItem(item_key=item_key, unit=unit, quantity=quantity, unit_rate=build_up.unit_rate,
                      amount=amount, currency=currency, rate_basis="build_up",
                      rate_source=f"resource build-up ({productivity.key}, {productivity.output_per_hour:g}/h)",
                      resource_ids=build_up.resource_ids, supplier_ids=build_up.supplier_ids,
                      build_up=build_up, markup_in_rate=(overhead_pct > 0 or profit_pct > 0))
