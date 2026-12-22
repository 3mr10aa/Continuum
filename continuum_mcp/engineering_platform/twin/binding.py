"""Bind telemetry series to BIM elements and check the mapping is complete."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from .store import SeriesInfo, TimeSeriesStore

__all__ = ["BindingIssue", "AssetBinder"]


@dataclass(frozen=True)
class BindingIssue:
    code: str
    subject: str
    message: str

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "subject": self.subject, "message": self.message}


class AssetBinder:
    """Keeps series-to-element bindings honest against a known element set."""

    def __init__(self, store: TimeSeriesStore, element_ids: Iterable[str] | None = None):
        self.store = store
        self.element_ids = set(element_ids) if element_ids is not None else None

    @classmethod
    def for_model(cls, store: TimeSeriesStore, model: Any) -> "AssetBinder":
        """Build a binder from any object exposing ``elements`` (BIMModel, ModelView or a mapping)."""
        elements = getattr(model, "elements", model)
        try:
            element_ids = set(elements)
        except TypeError:
            raise TypeError("model must expose an element mapping") from None
        return cls(store, element_ids)

    def bind(self, series_id: str, element_id: str) -> SeriesInfo:
        if not element_id.strip():
            raise ValueError("element id is required")
        if self.element_ids is not None and element_id not in self.element_ids:
            raise KeyError(f"unknown BIM element: {element_id}")
        self.store.bind_element(series_id, element_id)
        info = self.store.series(series_id)
        if info is None:
            raise KeyError(f"unknown series: {series_id}")
        return info

    def element_series(self, element_id: str) -> list[SeriesInfo]:
        return [info for info in self.store.list_series() if info.element_id == element_id]

    def validate(self) -> list[BindingIssue]:
        issues: list[BindingIssue] = []
        series = self.store.list_series()
        seen: dict[tuple[str, str], str] = {}
        for info in series:
            if info.element_id is None:
                issues.append(BindingIssue("SERIES_UNBOUND", info.series_id,
                                           "Series is not bound to any BIM element."))
                continue
            if self.element_ids is not None and info.element_id not in self.element_ids:
                issues.append(BindingIssue("SERIES_BOUND_TO_UNKNOWN_ELEMENT", info.series_id,
                                           f"Series points at element {info.element_id!r}, which is not in the model."))
            key = (info.element_id, info.metric)
            if key in seen:
                issues.append(BindingIssue("DUPLICATE_METRIC_FOR_ELEMENT", info.series_id,
                                           f"Element {info.element_id!r} already has metric {info.metric!r} "
                                           f"from {seen[key]!r}."))
            else:
                seen[key] = info.series_id
        return issues

    def coverage(self) -> dict[str, Any]:
        series = self.store.list_series()
        bound = {info.element_id for info in series if info.element_id}
        payload = {"series": len(series), "bound_series": sum(1 for info in series if info.element_id),
                   "bound_elements": len(bound)}
        if self.element_ids is not None:
            payload["model_elements"] = len(self.element_ids)
            payload["elements_without_series"] = sorted(self.element_ids - bound)
        payload["issues"] = [issue.as_dict() for issue in self.validate()]
        return payload
