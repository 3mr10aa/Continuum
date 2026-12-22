"""CPM scheduling, calendars and 4D element sequencing."""
from __future__ import annotations

from datetime import date

import pytest

from continuum_mcp.engineering_platform.cost import (
    Activity, Dependency, FourDLink, ProjectCalendar, ScheduleError, build_four_d, build_model_view, build_boq,
    derive_activities_from_boq, export_four_d, export_schedule, run_cpm, run_takeoff)
from continuum_mcp.engineering_platform.cost.schedule import EGYPT_SUN_THU, MON_FRI


def _network():
    return [
        Activity("A", "Excavate", duration_days=3),
        Activity("B", "Footings", duration_days=2, dependencies=(Dependency("A", "FS"),)),
        Activity("C", "Columns", duration_days=4, dependencies=(Dependency("A", "SS", 1),)),
        Activity("D", "Beams", duration_days=2, dependencies=(Dependency("B", "FF", 1),)),
        Activity("E", "Cure", duration_days=1, dependencies=(Dependency("C", "SF", 1),)),
    ]


def test_cpm_forward_and_backward_pass():
    result = run_cpm(_network(), project_start=date(2027, 1, 4), calendar=MON_FRI)
    by_id = {activity.id: activity for activity in result.activities}
    assert (by_id["A"].early_start, by_id["A"].early_finish) == (0, 3)
    assert (by_id["B"].early_start, by_id["B"].early_finish) == (3, 5)
    assert (by_id["C"].early_start, by_id["C"].early_finish) == (1, 5)
    assert (by_id["D"].early_start, by_id["D"].early_finish) == (4, 6)
    assert (by_id["E"].early_start, by_id["E"].early_finish) == (1, 2)
    assert (by_id["A"].late_start, by_id["A"].late_finish) == (0, 3)
    assert (by_id["B"].late_start, by_id["B"].late_finish) == (3, 5)
    assert (by_id["C"].late_start, by_id["C"].late_finish) == (2, 6)
    assert (by_id["D"].late_start, by_id["D"].late_finish) == (4, 6)
    assert (by_id["E"].late_start, by_id["E"].late_finish) == (5, 6)
    assert {aid: a.total_float for aid, a in by_id.items()} == {"A": 0, "B": 0, "C": 1, "D": 0, "E": 4}
    assert {aid: a.free_float for aid, a in by_id.items()} == {"A": 0, "B": 0, "C": 0, "D": 0, "E": 4}
    assert result.critical_path == ("A", "B", "D")
    assert result.project_duration_working_days == 6


def test_cpm_calendar_dates_skip_weekends():
    result = run_cpm(_network(), project_start=date(2027, 1, 4), calendar=MON_FRI)  # Monday
    by_id = {activity.id: activity for activity in result.activities}
    assert by_id["A"].early_start_date == date(2027, 1, 4)
    assert by_id["A"].early_finish_date == date(2027, 1, 6)
    assert by_id["B"].early_start_date == date(2027, 1, 7)
    assert by_id["B"].early_finish_date == date(2027, 1, 8)
    assert by_id["D"].early_start_date == date(2027, 1, 8)
    assert by_id["D"].early_finish_date == date(2027, 1, 11)  # weekend skipped
    assert result.project_finish == date(2027, 1, 11)


def test_cpm_egypt_calendar_uses_sunday_to_thursday():
    result = run_cpm(_network(), project_start=date(2027, 1, 3), calendar=EGYPT_SUN_THU)  # Sunday
    by_id = {activity.id: activity for activity in result.activities}
    assert by_id["A"].early_start_date == date(2027, 1, 3)
    assert by_id["A"].early_finish_date == date(2027, 1, 5)
    assert by_id["B"].early_start_date == date(2027, 1, 6)
    assert by_id["D"].early_finish_date == date(2027, 1, 10)  # Friday+Saturday skipped


def test_holidays_are_excluded_from_working_days():
    calendar = ProjectCalendar("eg", (5, 6, 0, 1, 2, 3), holidays=frozenset({date(2027, 1, 4)}))
    result = run_cpm([Activity("A", "Work", duration_days=3)], project_start=date(2027, 1, 3), calendar=calendar)
    activity = result.activities[0]
    assert activity.early_start_date == date(2027, 1, 3)
    assert activity.early_finish_date == date(2027, 1, 6)  # Jan 4 holiday skipped


def test_duration_is_derived_from_quantity_and_output():
    activity = Activity("A", "Slab concrete", quantity=64.0, unit="m3", output_per_day=32.0)
    assert activity.effective_duration == 2
    result = run_cpm([activity], project_start=date(2027, 1, 3), calendar=EGYPT_SUN_THU)
    assert result.activities[0].duration_days == 2
    assert result.activities[0].early_finish_date == date(2027, 1, 4)


def test_activity_without_duration_or_quantity_is_rejected():
    with pytest.raises(ScheduleError, match="duration"):
        Activity("A", "Unknown", duration_days=None)


def test_cycle_is_detected():
    activities = [
        Activity("A", "A", duration_days=1, dependencies=(Dependency("B"),)),
        Activity("B", "B", duration_days=1, dependencies=(Dependency("A"),)),
    ]
    with pytest.raises(ScheduleError, match="cycle"):
        run_cpm(activities, project_start=date(2027, 1, 3))


def test_missing_predecessor_is_rejected():
    with pytest.raises(ScheduleError, match="missing predecessor"):
        run_cpm([Activity("A", "A", duration_days=1, dependencies=(Dependency("Z"),))],
                project_start=date(2027, 1, 3))


def test_negative_lag_is_rejected():
    with pytest.raises(ScheduleError):
        Dependency("A", "FS", -1)


def test_activities_from_boq_resolve_item_key_dependencies(demo_model, demo_library, demo_rate_book,
                                                          demo_takeoff_options, demo_excavation,
                                                          demo_rebar_schedule, demo_dependencies, demo_calendar):
    takeoff = run_takeoff(build_model_view(demo_model), excavation_zones=demo_excavation,
                          rebar_schedules=demo_rebar_schedule, options=demo_takeoff_options)
    boq = build_boq(takeoff, library=demo_library, rate_book=demo_rate_book, as_of=date(2026, 12, 20),
                    currency="EGP")
    activities = derive_activities_from_boq(boq, library=demo_library, calendar=demo_calendar,
                                            dependencies=demo_dependencies,
                                            element_ids_by_item={item.item_key: item.element_ids for item in boq.items})
    by_item = {activity.item_keys[0]: activity for activity in activities}
    footing = by_item["CONC|footing|C30"]
    excavation = by_item["EXCAV|sandy"]
    assert footing.dependencies[0].predecessor_id == excavation.id
    result = run_cpm(activities, project_start=date(2027, 1, 3), calendar=demo_calendar)
    ordered = [a.id for a in result.activities]
    assert ordered.index(excavation.id) < ordered.index(footing.id)
    assert result.project_finish > result.project_start


def test_4d_windows_and_state(demo_model, demo_library, demo_rate_book, demo_takeoff_options, demo_excavation,
                              demo_rebar_schedule, demo_dependencies, demo_calendar):
    takeoff = run_takeoff(build_model_view(demo_model), excavation_zones=demo_excavation,
                          rebar_schedules=demo_rebar_schedule, options=demo_takeoff_options)
    boq = build_boq(takeoff, library=demo_library, rate_book=demo_rate_book, as_of=date(2026, 12, 20),
                    currency="EGP")
    activities = derive_activities_from_boq(boq, library=demo_library, calendar=demo_calendar,
                                            dependencies=demo_dependencies,
                                            element_ids_by_item={item.item_key: item.element_ids for item in boq.items})
    schedule = run_cpm(activities, project_start=date(2027, 1, 3), calendar=demo_calendar)
    by_item = {activity.item_keys[0]: activity for activity in activities}
    links = [
        FourDLink(by_item["CONC|footing|C30"].id, ("FOOT-1",)),
        FourDLink(by_item["CONC|column|C30"].id, ("COL-1",)),
        FourDLink(by_item["CONC|beam|C30"].id, ("BEAM-1",)),
        FourDLink(by_item["CONC|slab|C30"].id, ("SLAB-1",)),
    ]
    four_d = build_four_d(schedule, links, known_element_ids={"FOOT-1", "COL-1", "BEAM-1", "SLAB-1", "WALL-1"},
                          element_metadata={"SLAB-1": {"storey": "Level 1", "ifc_class": "IfcSlab"}})
    assert [window.element_id for window in four_d.windows] == ["FOOT-1", "COL-1", "BEAM-1", "SLAB-1"]
    assert [window.sequence for window in four_d.windows] == [1, 2, 3, 4]
    assert four_d.unassigned_elements == ("WALL-1",)
    assert any(f.code == "FOUR_D_ELEMENT_UNASSIGNED" for f in four_d.findings)
    slab_window = four_d.windows[-1]
    assert slab_window.start <= slab_window.finish
    assert four_d.windows[0].start < four_d.windows[-1].start
    assert "SLAB-1" in four_d.state_at(slab_window.start)
    assert "SLAB-1" not in four_d.installed_by(four_d.windows[0].start)


def test_4d_reports_unknown_activity_unknown_element_and_double_assignment(demo_model, demo_library,
                                                                          demo_rate_book, demo_takeoff_options,
                                                                          demo_excavation, demo_rebar_schedule,
                                                                          demo_calendar):
    schedule = run_cpm([Activity("A", "Pour", duration_days=2), Activity("B", "Cure", duration_days=1)],
                       project_start=date(2027, 1, 3), calendar=demo_calendar)
    links = [
        FourDLink("A", ("E1",)),
        FourDLink("A", ("E1",)),
        FourDLink("A", ("E9",)),
        FourDLink("ZZ", ("E2",)),
    ]
    four_d = build_four_d(schedule, links, known_element_ids={"E1", "E2", "E3"})
    codes = {finding.code for finding in four_d.findings}
    assert {"FOUR_D_ELEMENT_DOUBLE_ASSIGNED", "FOUR_D_UNKNOWN_ELEMENT", "FOUR_D_UNKNOWN_ACTIVITY",
            "FOUR_D_ELEMENT_UNASSIGNED", "FOUR_D_ACTIVITY_WITHOUT_ELEMENTS"} <= codes
    assert [window.element_id for window in four_d.windows] == ["E1"]


def test_schedule_and_4d_exports(demo_model, demo_library, demo_rate_book, demo_takeoff_options, demo_excavation,
                                 demo_rebar_schedule, demo_dependencies, demo_calendar, tmp_path):
    takeoff = run_takeoff(build_model_view(demo_model), excavation_zones=demo_excavation,
                          rebar_schedules=demo_rebar_schedule, options=demo_takeoff_options)
    boq = build_boq(takeoff, library=demo_library, rate_book=demo_rate_book, as_of=date(2026, 12, 20), currency="EGP")
    activities = derive_activities_from_boq(boq, library=demo_library, calendar=demo_calendar,
                                            dependencies=demo_dependencies)
    schedule = run_cpm(activities, project_start=date(2027, 1, 3), calendar=demo_calendar)
    four_d = build_four_d(schedule, [FourDLink(activities[0].id, ("FOOT-1",))], known_element_ids={"FOOT-1"})
    files = export_schedule(schedule, csv_path=tmp_path / "s.csv", xlsx_path=tmp_path / "s.xlsx")
    files.update(export_four_d(four_d, csv_path=tmp_path / "f.csv", xlsx_path=tmp_path / "f.xlsx"))
    assert set(files) == {"csv", "xlsx"}
    assert (tmp_path / "s.csv").read_text(encoding="utf-8-sig").startswith("activity_id")
    assert (tmp_path / "f.csv").read_text(encoding="utf-8-sig").startswith("sequence")
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.load_workbook(tmp_path / "s.xlsx")
    assert workbook.sheetnames == ["Schedule", "Summary"]
    assert workbook["Summary"].cell(row=4, column=2).value == schedule.project_duration_working_days
