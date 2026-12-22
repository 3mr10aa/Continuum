"""End-to-end cost, schedule and 4D run over one unified model revision."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from ..core.contracts import canonical_digest
from .boq import BOQ, build_boq
from .export import export_boq, export_four_d, export_schedule, export_takeoff_detail, write_csv
from .fourd import FourDLink, FourDModel, build_four_d
from .model_source import GeometryMeasures, ModelView, build_model_view
from .pricing import MarkupPolicy, RateBook
from .resources import ResourceLibrary
from .schedule import (Activity, Dependency, ProjectCalendar, ScheduleResult, derive_activities_from_boq,
                       run_cpm)
from .takeoff import ExcavationZone, RebarScheduleEntry, TakeoffOptions, TakeoffResult, run_takeoff

__all__ = ["CostRunReport", "run_cost_and_4d"]


@dataclass
class CostRunReport:
    model: ModelView
    takeoff: TakeoffResult
    boq: BOQ
    schedule: ScheduleResult | None
    four_d: FourDModel | None
    files: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        payload = {
            "project_id": self.model.project_id,
            "model": self.model.to_dict(),
            "takeoff": {"quantity_count": len(self.takeoff.quantities),
                        "item_count": len(self.takeoff.item_totals),
                        "finding_count": len(self.takeoff.findings),
                        "coverage": dict(self.takeoff.coverage)},
            "boq": {"items": len(self.boq.items), "priced": len(self.boq.priced_items),
                    "unpriced": len(self.boq.unpriced_items), "subtotal": round(self.boq.subtotal, 2),
                    "total": round(self.boq.total, 2), "currency": self.boq.currency,
                    "digest": self.boq.digest, "findings": [dict(f) for f in self.boq.findings]},
            "schedule": None if self.schedule is None else {
                "activities": len(self.schedule.activities),
                "project_start": self.schedule.project_start.isoformat(),
                "project_finish": self.schedule.project_finish.isoformat(),
                "duration_working_days": self.schedule.project_duration_working_days,
                "critical_path": list(self.schedule.critical_path),
                "digest": self.schedule.digest},
            "four_d": None if self.four_d is None else {
                "elements_sequenced": len(self.four_d.windows),
                "unassigned": len(self.four_d.unassigned_elements),
                "findings": len(self.four_d.findings),
                "digest": self.four_d.digest},
            "files": dict(self.files),
            "notes": list(self.notes),
        }
        payload["digest"] = canonical_digest(payload)
        return payload


def run_cost_and_4d(*, model: Any, library: ResourceLibrary, rate_book: RateBook, currency: str,
                    as_of: date, project_start: date, calendar: ProjectCalendar | None = None,
                    excavation_zones: Sequence[ExcavationZone] = (),
                    rebar_schedules: Mapping[str, Sequence[RebarScheduleEntry]] | None = None,
                    takeoff_options: TakeoffOptions | None = None, markup: MarkupPolicy | None = None,
                    project_name: str = "", dependencies: Mapping[str, Sequence[Dependency]] | None = None,
                    fourd_links: Sequence[FourDLink] = (), output_dir: str | Path | None = None,
                    activity_ids: Mapping[str, str] | None = None,
                    fourd_scope: Iterable[str] | None = None,
                    geometry_measures: Mapping[str, GeometryMeasures] | None = None,
                    element_metadata: Mapping[str, Mapping[str, Any]] | None = None) -> CostRunReport:
    view = build_model_view(model, geometry_measures=geometry_measures)
    takeoff = run_takeoff(view, excavation_zones=excavation_zones, rebar_schedules=rebar_schedules,
                          options=takeoff_options)
    boq = build_boq(takeoff, library=library, rate_book=rate_book, as_of=as_of, currency=currency,
                    markup=markup, project_name=project_name)
    notes: list[str] = []
    schedule: ScheduleResult | None = None
    four_d: FourDModel | None = None
    if any(library.productivity_for(item.item_key, item.category) for item in boq.items):
        element_ids_by_item = {item.item_key: item.element_ids for item in boq.items}
        activities: list[Activity] = derive_activities_from_boq(
            boq, library=library, calendar=calendar or ProjectCalendar(),
            dependencies=dependencies, element_ids_by_item=element_ids_by_item,
            activity_ids=activity_ids or {})
        schedule = run_cpm(activities, project_start=project_start, calendar=calendar)
        if fourd_links:
            metadata = element_metadata or {
                element.element_id: {"storey": element.storey_name, "ifc_class": element.ifc_class}
                for element in view.elements.values()}
            scope = set(fourd_scope) if fourd_scope is not None else set(view.elements)
            unknown_scope = scope - set(view.elements)
            if unknown_scope:
                raise KeyError(f"4D scope contains elements outside the model: {sorted(unknown_scope)}")
            four_d = build_four_d(schedule, fourd_links, known_element_ids=scope, element_metadata=metadata)
        else:
            notes.append("4D sequence not built: no activity-to-element links were supplied.")
    else:
        notes.append("Schedule not built: no production rate matches any BOQ item, so no duration can be stated.")

    files: dict[str, str] = {}
    if output_dir:
        directory = Path(output_dir)
        directory.mkdir(parents=True, exist_ok=True)
        detail = export_takeoff_detail(takeoff)
        files.update(export_boq(boq, csv_path=directory / "boq.csv", xlsx_path=directory / "boq.xlsx",
                                detail_sheets=[detail]))
        write_csv(directory / "takeoff.csv", detail[1], detail[2])
        files["takeoff_csv"] = str(directory / "takeoff.csv")
        files["takeoff_detail_xlsx"] = files.get("xlsx", "")
        if schedule is not None:
            files.update(export_schedule(schedule, csv_path=directory / "schedule.csv",
                                         xlsx_path=directory / "schedule.xlsx"))
        if four_d is not None:
            files.update(export_four_d(four_d, csv_path=directory / "fourd.csv",
                                       xlsx_path=directory / "fourd.xlsx"))
            (directory / "fourd.json").write_text(json.dumps(four_d.as_dict(), ensure_ascii=False, indent=2),
                                                 encoding="utf-8")
            files["fourd_json"] = str(directory / "fourd.json")
        report = CostRunReport(view, takeoff, boq, schedule, four_d, files, notes)
        (directory / "summary.json").write_text(json.dumps(report.summary(), ensure_ascii=False, indent=2),
                                                encoding="utf-8")
        files["summary_json"] = str(directory / "summary.json")
        return report
    return CostRunReport(view, takeoff, boq, schedule, four_d, files, notes)
