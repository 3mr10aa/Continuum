"""Working-day CPM scheduling with an explicit project calendar."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import date, timedelta
from math import isfinite


@dataclass(frozen=True)
class WorkCalendar:
    working_weekdays: tuple[int, ...] = (0,1,2,3,4)
    holidays: frozenset[date] = frozenset()
    calendar_id: str = "default-week"

    def __post_init__(self):
        if not self.calendar_id or not self.working_weekdays or any(d<0 or d>6 for d in self.working_weekdays):
            raise ValueError("calendar requires an ID and valid working weekdays")
        if len(set(self.working_weekdays))!=len(self.working_weekdays):
            raise ValueError("working weekdays must be unique")

    def is_working_day(self, day: date) -> bool:
        return day.weekday() in self.working_weekdays and day not in self.holidays

    def next_working_day(self, day: date) -> date:
        current=day
        while not self.is_working_day(current):
            current += timedelta(days=1)
        return current

    def add_workdays(self, start: date, count: int) -> date:
        if count < 0: raise ValueError("working-day count cannot be negative")
        current=self.next_working_day(start)
        remaining=count
        while remaining:
            current += timedelta(days=1)
            if self.is_working_day(current): remaining -= 1
        return current


@dataclass(frozen=True)
class CalendarScheduleResult:
    early_start: dict[str,date]
    early_finish: dict[str,date]
    late_start: dict[str,date]
    late_finish: dict[str,date]
    total_float_workdays: dict[str,int]
    critical_path: tuple[str,...]
    project_finish: date
    calendar_id: str


def cpm_on_calendar(activities, project_start: date, calendar: WorkCalendar) -> CalendarScheduleResult:
    """Run CPM in working-day slots; durations are integer working days.

    Finish dates are inclusive. A successor starts on the next working day after
    its predecessor finishes. Resource leveling and split activities are outside
    this deterministic precedence-only scheduler.
    """
    items=list(activities); by={a.id:a for a in items}
    if len(by)!=len(items): raise ValueError("activity IDs must be unique")
    if not isinstance(project_start,date): raise TypeError("project_start must be a date")
    for activity in items:
        if not isinstance(activity.duration,(int,float)) or not isfinite(activity.duration) or activity.duration<0 or int(activity.duration)!=activity.duration:
            raise ValueError("calendar CPM duration must be a non-negative integer number of working days")
        missing=set(activity.predecessors)-set(by)
        if missing: raise ValueError(f"{activity.id}: missing predecessors {sorted(missing)}")
    successors={k:[] for k in by}; indegree={k:len(a.predecessors) for k,a in by.items()}
    for activity in items:
        for pred in activity.predecessors: successors[pred].append(activity.id)
    ready=sorted(k for k,v in indegree.items() if v==0); order=[]
    while ready:
        node=ready.pop(0); order.append(node)
        for child in sorted(successors[node]):
            indegree[child]-=1
            if indegree[child]==0: ready.append(child); ready.sort()
    if len(order)!=len(items): raise ValueError("schedule contains a dependency cycle")
    es={}; ef={}
    for node in order:
        es[node]=max((ef[p] for p in by[node].predecessors),default=0)
        ef[node]=es[node]+int(by[node].duration)
    finish=max(ef.values(),default=0); lf={}; ls={}
    for node in reversed(order):
        lf[node]=min((ls[s] for s in successors[node]),default=finish)
        ls[node]=lf[node]-int(by[node].duration)
    float_days={node:ls[node]-es[node] for node in by}
    zero=calendar.next_working_day(project_start)
    def start_date(slot): return calendar.add_workdays(zero,slot)
    def finish_date(slot_exclusive,duration):
        if duration==0: return start_date(max(0,slot_exclusive))
        return calendar.add_workdays(zero,slot_exclusive-1)
    return CalendarScheduleResult(
        {k:start_date(es[k]) for k in by},
        {k:finish_date(ef[k],int(by[k].duration)) for k in by},
        {k:start_date(ls[k]) for k in by},
        {k:finish_date(lf[k],int(by[k].duration)) for k in by},
        float_days,tuple(k for k in order if float_days[k]==0),
        finish_date(finish, max((int(a.duration) for a in items),default=0)),calendar.calendar_id)
