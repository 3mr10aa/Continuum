"""Critical path scheduling on a real project calendar.

Supports finish-to-start, start-to-start, finish-to-finish and start-to-finish
dependencies with working-day lags, forward and backward passes, total and free
float, the critical path, and calendar dates for every activity.

Durations are whole working days. A duration can be given directly or derived
from quantity and a daily output rate; deriving it requires both numbers, so a
duration is never invented.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Iterable, Mapping, Sequence

from ..core.contracts import canonical_digest

__all__ = [
    "ProjectCalendar",
    "EGYPT_SUN_THU",
    "MON_FRI",
    "Dependency",
    "DEPENDENCY_TYPES",
    "Activity",
    "ScheduleActivity",
    "ScheduleResult",
    "ScheduleError",
    "run_cpm",
    "derive_activities_from_boq",
]

DEPENDENCY_TYPES = ("FS", "SS", "FF", "SF")


class ScheduleError(ValueError):
    """The schedule cannot be computed from the supplied activities."""


@dataclass(frozen=True)
class ProjectCalendar:
    id: str = "mon-fri"
    working_weekdays: tuple[int, ...] = (0, 1, 2, 3, 4)
    holidays: frozenset[date] = frozenset()
    hours_per_day: float = 8.0

    def __post_init__(self):
        if not self.id.strip():
            raise ScheduleError("calendar requires an id")
        if not self.working_weekdays:
            raise ScheduleError("calendar requires at least one working weekday")
        if any(day < 0 or day > 6 for day in self.working_weekdays):
            raise ScheduleError("working weekdays must be 0-6 (Monday is 0)")
        if len(set(self.working_weekdays)) != len(self.working_weekdays):
            raise ScheduleError("working weekdays must be unique")
        if not math.isfinite(self.hours_per_day) or self.hours_per_day <= 0:
            raise ScheduleError("calendar hours per day must be positive")

    def is_working_day(self, day: date) -> bool:
        return day.weekday() in self.working_weekdays and day not in self.holidays

    def next_working_day(self, day: date) -> date:
        current = day
        guard = 0
        while not self.is_working_day(current):
            current += timedelta(days=1)
            guard += 1
            if guard > 3660:
                raise ScheduleError("calendar has no working day within ten years")
        return current

    def add_workdays(self, start: date, count: int) -> date:
        """Return the working day ``count`` working days after ``start`` (start counts as day 0)."""
        if count < 0:
            raise ScheduleError("working-day offset cannot be negative")
        current = self.next_working_day(start)
        remaining = count
        while remaining:
            current += timedelta(days=1)
            if self.is_working_day(current):
                remaining -= 1
        return current


MON_FRI = ProjectCalendar("mon-fri", (0, 1, 2, 3, 4))
EGYPT_SUN_THU = ProjectCalendar("egypt-sun-thu", (6, 0, 1, 2, 3))  # Sunday to Thursday


@dataclass(frozen=True)
class Dependency:
    predecessor_id: str
    type: str = "FS"
    lag_days: int = 0

    def __post_init__(self):
        if not self.predecessor_id.strip():
            raise ScheduleError("dependency requires a predecessor id")
        if self.type not in DEPENDENCY_TYPES:
            raise ScheduleError(f"unsupported dependency type: {self.type}")
        if not isinstance(self.lag_days, int) or self.lag_days < 0:
            raise ScheduleError("dependency lag must be a non-negative whole number of working days")


@dataclass(frozen=True)
class Activity:
    id: str
    name: str
    duration_days: int | None = None
    quantity: float | None = None
    unit: str = ""
    output_per_day: float | None = None
    dependencies: tuple[Dependency, ...] = ()
    element_ids: tuple[str, ...] = ()
    item_keys: tuple[str, ...] = ()
    trade: str = ""
    notes: str = ""

    def __post_init__(self):
        if not self.id.strip() or not self.name.strip():
            raise ScheduleError("activity requires an id and a name")
        if self.duration_days is not None and (self.duration_days < 0 or not isinstance(self.duration_days, int)):
            raise ScheduleError("activity duration must be a non-negative whole number of working days")
        if self.duration_days is None:
            if self.quantity is None or self.output_per_day is None:
                raise ScheduleError(
                    f"activity {self.id}: a duration needs either duration_days or quantity and output_per_day")
            if self.quantity < 0 or self.output_per_day <= 0:
                raise ScheduleError(f"activity {self.id}: quantity must be non-negative and output per day positive")
        if self.output_per_day is not None and self.quantity is not None and self.output_per_day <= 0:
            raise ScheduleError("output per day must be positive")

    @property
    def effective_duration(self) -> int:
        if self.duration_days is not None:
            return int(self.duration_days)
        return int(math.ceil(self.quantity / self.output_per_day))


@dataclass(frozen=True)
class ScheduleActivity:
    id: str
    name: str
    duration_days: int
    early_start: int
    early_finish: int
    late_start: int
    late_finish: int
    total_float: int
    free_float: int
    critical: bool
    early_start_date: date
    early_finish_date: date
    late_start_date: date
    late_finish_date: date
    predecessors: tuple[str, ...]
    successors: tuple[str, ...]
    quantity: float | None
    unit: str
    element_ids: tuple[str, ...]
    item_keys: tuple[str, ...]
    trade: str
    notes: str

    def row(self) -> dict[str, Any]:
        return {
            "activity_id": self.id, "name": self.name, "duration_days": self.duration_days,
            "early_start": self.early_start_date.isoformat(), "early_finish": self.early_finish_date.isoformat(),
            "late_start": self.late_start_date.isoformat(), "late_finish": self.late_finish_date.isoformat(),
            "total_float_days": self.total_float, "free_float_days": self.free_float,
            "critical": "yes" if self.critical else "no",
            "predecessors": ", ".join(self.predecessors), "successors": ", ".join(self.successors),
            "quantity": round(self.quantity, 4) if self.quantity is not None else "",
            "unit": self.unit, "trade": self.trade,
            "element_count": len(self.element_ids), "item_keys": ", ".join(self.item_keys),
            "notes": self.notes,
        }

    def as_dict(self) -> dict[str, Any]:
        payload = self.row()
        payload.update({"element_ids": list(self.element_ids),
                        "early_start_slot": self.early_start, "early_finish_slot": self.early_finish,
                        "late_start_slot": self.late_start, "late_finish_slot": self.late_finish})
        return payload


@dataclass(frozen=True)
class ScheduleResult:
    project_start: date
    calendar: ProjectCalendar
    activities: tuple[ScheduleActivity, ...]
    critical_path: tuple[str, ...]
    project_finish: date
    project_duration_working_days: int
    digest: str

    def activity(self, activity_id: str) -> ScheduleActivity:
        for activity in self.activities:
            if activity.id == activity_id:
                return activity
        raise KeyError(activity_id)

    def as_dict(self) -> dict[str, Any]:
        return {
            "project_start": self.project_start.isoformat(), "project_finish": self.project_finish.isoformat(),
            "project_duration_working_days": self.project_duration_working_days,
            "calendar": {"id": self.calendar.id, "working_weekdays": list(self.calendar.working_weekdays),
                         "holidays": sorted(d.isoformat() for d in self.calendar.holidays),
                         "hours_per_day": self.calendar.hours_per_day},
            "critical_path": list(self.critical_path),
            "activities": [a.as_dict() for a in self.activities],
            "digest": self.digest,
        }


def _topological_order(activities: Mapping[str, Activity], successors: Mapping[str, list[str]]) -> list[str]:
    indegree = {aid: len(a.dependencies) for aid, a in activities.items()}
    ready = sorted(aid for aid, value in indegree.items() if value == 0)
    order: list[str] = []
    while ready:
        node = ready.pop(0)
        order.append(node)
        for child in sorted(successors.get(node, ())):
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)
                ready.sort()
    if len(order) != len(activities):
        cyclic = sorted(set(activities) - set(order))
        raise ScheduleError(f"schedule contains a dependency cycle among: {', '.join(cyclic)}")
    return order


def run_cpm(activities: Sequence[Activity], *, project_start: date,
            calendar: ProjectCalendar | None = None) -> ScheduleResult:
    """Compute the precedence network, floats and calendar dates."""
    calendar = calendar or MON_FRI
    if not isinstance(project_start, date):
        raise ScheduleError("project start must be a date")
    items = list(activities)
    if not items:
        raise ScheduleError("a schedule needs at least one activity")
    by_id = {activity.id: activity for activity in items}
    if len(by_id) != len(items):
        raise ScheduleError("activity ids must be unique")
    successors: dict[str, list[str]] = {aid: [] for aid in by_id}
    predecessor_links: dict[str, list[Dependency]] = {}
    for activity in items:
        seen: set[str] = set()
        for dependency in activity.dependencies:
            if dependency.predecessor_id not in by_id:
                raise ScheduleError(f"{activity.id}: missing predecessor {dependency.predecessor_id}")
            if dependency.predecessor_id == activity.id:
                raise ScheduleError(f"{activity.id}: an activity cannot depend on itself")
            key = (dependency.predecessor_id, dependency.type)
            if key in seen:
                raise ScheduleError(f"{activity.id}: duplicate dependency on {dependency.predecessor_id} ({dependency.type})")
            seen.add(key)
            successors[dependency.predecessor_id].append(activity.id)
        predecessor_links[activity.id] = list(activity.dependencies)
    order = _topological_order(by_id, successors)

    duration = {aid: by_id[aid].effective_duration for aid in by_id}
    early_start: dict[str, int] = {}
    early_finish: dict[str, int] = {}
    for aid in order:
        start = 0
        for dependency in predecessor_links[aid]:
            pred = dependency.predecessor_id
            lag = dependency.lag_days
            if dependency.type == "FS":
                candidate = early_finish[pred] + lag
            elif dependency.type == "SS":
                candidate = early_start[pred] + lag
            elif dependency.type == "FF":
                candidate = early_finish[pred] + lag - duration[aid]
            else:  # SF
                candidate = early_start[pred] + lag - duration[aid]
            start = max(start, candidate)
        early_start[aid] = max(0, start)
        early_finish[aid] = early_start[aid] + duration[aid]

    project_slots = max(early_finish.values())
    late_start: dict[str, int] = {}
    late_finish: dict[str, int] = {}
    for aid in reversed(order):
        finish_bound = project_slots
        for successor_id in successors[aid]:
            successor = by_id[successor_id]
            for dependency in successor.dependencies:
                if dependency.predecessor_id != aid:
                    continue
                lag = dependency.lag_days
                if dependency.type == "FS":
                    bound = late_start[successor_id] - lag
                elif dependency.type == "SS":
                    bound = late_start[successor_id] - lag + duration[aid]
                elif dependency.type == "FF":
                    bound = late_finish[successor_id] - lag
                else:  # SF
                    bound = late_finish[successor_id] - lag + duration[aid]
                finish_bound = min(finish_bound, bound)
        late_finish[aid] = finish_bound
        late_start[aid] = finish_bound - duration[aid]

    total_float = {aid: late_start[aid] - early_start[aid] for aid in by_id}
    free_float: dict[str, int] = {}
    for aid in by_id:
        if not successors[aid]:
            free_float[aid] = project_slots - early_finish[aid]
            continue
        best: int | None = None
        for successor_id in successors[aid]:
            for dependency in by_id[successor_id].dependencies:
                if dependency.predecessor_id != aid:
                    continue
                lag = dependency.lag_days
                if dependency.type == "FS":
                    candidate = early_start[successor_id] - lag - early_finish[aid]
                elif dependency.type == "SS":
                    candidate = early_start[successor_id] - lag - early_start[aid]
                elif dependency.type == "FF":
                    candidate = early_finish[successor_id] - lag - early_finish[aid]
                else:
                    candidate = early_finish[successor_id] - lag - early_start[aid]
                best = candidate if best is None else min(best, candidate)
        free_float[aid] = max(0, best if best is not None else project_slots - early_finish[aid])

    zero = calendar.next_working_day(project_start)

    def start_date(slot: int) -> date:
        return calendar.add_workdays(zero, slot)

    def finish_date(slot_exclusive: int, days: int) -> date:
        if days <= 0:
            return start_date(slot_exclusive)
        return calendar.add_workdays(zero, slot_exclusive - 1)

    scheduled: list[ScheduleActivity] = []
    for aid in order:
        activity = by_id[aid]
        days = duration[aid]
        scheduled.append(ScheduleActivity(
            id=aid, name=activity.name, duration_days=days,
            early_start=early_start[aid], early_finish=early_finish[aid],
            late_start=late_start[aid], late_finish=late_finish[aid],
            total_float=total_float[aid], free_float=free_float[aid],
            critical=total_float[aid] == 0,
            early_start_date=start_date(early_start[aid]),
            early_finish_date=finish_date(early_finish[aid], days),
            late_start_date=start_date(late_start[aid]),
            late_finish_date=finish_date(late_finish[aid], days),
            predecessors=tuple(d.predecessor_id for d in activity.dependencies),
            successors=tuple(sorted(set(successors[aid]))),
            quantity=activity.quantity, unit=activity.unit,
            element_ids=tuple(activity.element_ids), item_keys=tuple(activity.item_keys),
            trade=activity.trade, notes=activity.notes))
    critical = tuple(a.id for a in scheduled if a.critical)
    payload = {"project_start": project_start.isoformat(), "calendar": calendar.id,
               "activities": [a.as_dict() for a in scheduled]}
    return ScheduleResult(project_start=project_start, calendar=calendar, activities=tuple(scheduled),
                          critical_path=critical, project_finish=finish_date(project_slots, 1),
                          project_duration_working_days=project_slots,
                          digest=canonical_digest(payload))


def derive_activities_from_boq(boq: Any, *, library: Any, calendar: ProjectCalendar,
                               dependencies: Mapping[str, tuple[Dependency, ...]] | None = None,
                               activity_ids: Mapping[str, str] | None = None,
                               element_ids_by_item: Mapping[str, Iterable[str]] | None = None,
                               trades: Mapping[str, str] | None = None) -> list[Activity]:
    """One activity per priced BOQ item, duration from its production rate.

    The caller supplies dependencies; this function does not invent a trade
    sequence. Items without a production rate raise, because their duration
    cannot be stated.
    """
    dependencies = dependencies or {}
    activity_ids = activity_ids or {}
    element_ids_by_item = element_ids_by_item or {}
    trades = trades or {}
    activity_id_map = {item.item_key: activity_ids.get(item.item_key, f"ACT-{item.code.replace('.', '')}")
                       for item in boq.items}

    def resolve(reference: str) -> str:
        return activity_id_map.get(reference, reference)

    activities: list[Activity] = []
    for item in boq.items:
        if item.quantity <= 0:
            continue
        productivity = library.productivity_for(item.item_key, item.category)
        if productivity is None:
            raise ScheduleError(f"no production rate for BOQ item {item.code} ({item.item_key}); duration unknown")
        if productivity.unit != item.unit:
            raise ScheduleError(f"production rate unit {productivity.unit} does not match {item.unit} for {item.code}")
        activity_id = activity_id_map[item.item_key]
        resolved_dependencies = tuple(Dependency(resolve(d.predecessor_id), d.type, d.lag_days)
                                      for d in dependencies.get(item.item_key, ()))
        daily_output = productivity.output_per_hour * calendar.hours_per_day
        activities.append(Activity(
            id=activity_id, name=f"{item.code} {item.description_en}",
            quantity=item.quantity, unit=item.unit, output_per_day=daily_output,
            dependencies=resolved_dependencies,
            element_ids=tuple(element_ids_by_item.get(item.item_key, ())),
            item_keys=(item.item_key,), trade=trades.get(item.item_key, item.category)))
    return activities
