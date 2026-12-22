"""4D construction sequencing: link schedule activities to model elements.

Every model element that is built gets one installation window taken from the
activity that installs it. Elements with no activity and activities that
reference unknown elements are reported, never silently dropped.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable, Mapping, Sequence

from ..core.contracts import canonical_digest
from .schedule import ScheduleResult

__all__ = ["FourDLink", "ElementWindow", "FourDFinding", "FourDModel", "build_four_d", "FOUR_D_COLUMNS"]

FOUR_D_COLUMNS = ("sequence", "element_id", "activity_id", "activity_name", "start", "finish", "duration_days",
                  "storey", "element_class")


@dataclass(frozen=True)
class FourDLink:
    activity_id: str
    element_ids: tuple[str, ...]
    note: str = ""

    def __post_init__(self):
        if not self.activity_id.strip():
            raise ValueError("4D link requires an activity id")
        if not self.element_ids:
            raise ValueError(f"4D link for {self.activity_id} has no elements")


@dataclass(frozen=True)
class ElementWindow:
    element_id: str
    activity_id: str
    activity_name: str
    start: date
    finish: date
    sequence: int
    storey: str | None = None
    element_class: str | None = None

    def row(self) -> dict[str, Any]:
        return {"sequence": self.sequence, "element_id": self.element_id, "activity_id": self.activity_id,
                "activity_name": self.activity_name, "start": self.start.isoformat(),
                "finish": self.finish.isoformat(),
                "duration_days": (self.finish - self.start).days + 1,
                "storey": self.storey or "", "element_class": self.element_class or ""}

    def as_dict(self) -> dict[str, Any]:
        return self.row()


@dataclass(frozen=True)
class FourDFinding:
    code: str
    subject: str
    message: str

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "subject": self.subject, "message": self.message}


@dataclass(frozen=True)
class FourDModel:
    project_start: date
    project_finish: date
    windows: tuple[ElementWindow, ...]
    activities_without_elements: tuple[str, ...]
    unassigned_elements: tuple[str, ...]
    findings: tuple[FourDFinding, ...]
    digest: str

    def state_at(self, day: date) -> tuple[str, ...]:
        """Elements whose installation window contains ``day`` (inclusive)."""
        return tuple(w.element_id for w in self.windows if w.start <= day <= w.finish)

    def installed_by(self, day: date) -> tuple[str, ...]:
        """Elements finished on or before ``day``."""
        return tuple(w.element_id for w in self.windows if w.finish <= day)

    def timeline(self) -> list[dict[str, Any]]:
        return [window.as_dict() for window in self.windows]

    def as_dict(self) -> dict[str, Any]:
        return {
            "project_start": self.project_start.isoformat(), "project_finish": self.project_finish.isoformat(),
            "element_count": len(self.windows),
            "windows": self.timeline(),
            "activities_without_elements": list(self.activities_without_elements),
            "unassigned_elements": list(self.unassigned_elements),
            "findings": [f.as_dict() for f in self.findings],
            "digest": self.digest,
        }


def build_four_d(schedule: ScheduleResult, links: Sequence[FourDLink], *,
                 known_element_ids: Iterable[str] = (), element_metadata: Mapping[str, Mapping[str, Any]] | None = None,
                 require_all_elements: bool = True) -> FourDModel:
    """Attach elements to activities and produce the 4D sequence.

    ``known_element_ids`` is the model's element set. When it is empty the links
    are taken as the universe, which is useful for a partial scope but cannot
    detect elements that no activity builds.
    """
    element_metadata = element_metadata or {}
    by_activity = {activity.id: activity for activity in schedule.activities}
    findings: list[FourDFinding] = []
    assigned: dict[str, str] = {}
    windows: list[ElementWindow] = []
    activities_with_elements: set[str] = set()
    known = set(known_element_ids)
    for link in links:
        activity = by_activity.get(link.activity_id)
        if activity is None:
            findings.append(FourDFinding("FOUR_D_UNKNOWN_ACTIVITY", link.activity_id,
                                         "4D link references an activity that is not in the schedule."))
            continue
        for element_id in link.element_ids:
            if known and element_id not in known:
                findings.append(FourDFinding("FOUR_D_UNKNOWN_ELEMENT", element_id,
                                             f"4D link for {link.activity_id} references an element outside the model."))
                continue
            if element_id in assigned:
                findings.append(FourDFinding("FOUR_D_ELEMENT_DOUBLE_ASSIGNED", element_id,
                                             f"Element is already installed by {assigned[element_id]}."))
                continue
            assigned[element_id] = link.activity_id
            activities_with_elements.add(link.activity_id)
            metadata = element_metadata.get(element_id, {})
            windows.append(ElementWindow(
                element_id=element_id, activity_id=activity.id, activity_name=activity.name,
                start=activity.early_start_date, finish=activity.early_finish_date, sequence=0,
                storey=metadata.get("storey"), element_class=metadata.get("ifc_class")))
    windows.sort(key=lambda w: (w.start, w.activity_id, w.element_id))
    sequenced = tuple(
        ElementWindow(w.element_id, w.activity_id, w.activity_name, w.start, w.finish, index + 1,
                      w.storey, w.element_class)
        for index, w in enumerate(windows))
    without_elements = tuple(a.id for a in schedule.activities if a.id not in activities_with_elements)
    for activity_id in without_elements:
        findings.append(FourDFinding("FOUR_D_ACTIVITY_WITHOUT_ELEMENTS", activity_id,
                                     "Activity installs no model element (allowed for site and procurement work)."))
    unassigned = tuple(sorted(known - set(assigned))) if known else ()
    if require_all_elements:
        for element_id in unassigned:
            findings.append(FourDFinding("FOUR_D_ELEMENT_UNASSIGNED", element_id,
                                         "Model element is not installed by any activity."))
    payload = {"project_start": schedule.project_start.isoformat(),
               "windows": [w.as_dict() for w in sequenced],
               "unassigned": list(unassigned)}
    return FourDModel(project_start=schedule.project_start, project_finish=schedule.project_finish,
                      windows=sequenced, activities_without_elements=without_elements,
                      unassigned_elements=unassigned, findings=tuple(findings),
                      digest=canonical_digest(payload))
