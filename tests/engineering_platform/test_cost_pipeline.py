"""End-to-end cost, schedule and 4D run with real files on disk."""
from __future__ import annotations

import json
from datetime import date

import pytest

from continuum_mcp.engineering_platform.cost import (
    FourDLink, MarkupPolicy, build_model_view, run_cost_and_4d, run_takeoff)


def _run(demo_model, demo_library, demo_rate_book, demo_takeoff_options, demo_excavation, demo_rebar_schedule,
         demo_calendar, demo_dependencies, output_dir=None, fourd_links=()):
    return run_cost_and_4d(
        model=demo_model, library=demo_library, rate_book=demo_rate_book, currency="EGP",
        as_of=date(2026, 12, 20), project_start=date(2027, 1, 3), calendar=demo_calendar,
        excavation_zones=demo_excavation, rebar_schedules=demo_rebar_schedule,
        takeoff_options=demo_takeoff_options, markup=MarkupPolicy(0.08, 0.05, 0.03),
        project_name="Demo building", dependencies=demo_dependencies, fourd_links=fourd_links,
        output_dir=output_dir)


def test_pipeline_produces_every_file(demo_model, demo_library, demo_rate_book, demo_takeoff_options,
                                      demo_excavation, demo_rebar_schedule, demo_calendar, demo_dependencies,
                                      tmp_path):
    report = _run(demo_model, demo_library, demo_rate_book, demo_takeoff_options, demo_excavation,
                  demo_rebar_schedule, demo_calendar, demo_dependencies, output_dir=tmp_path)
    assert report.schedule is not None
    assert report.boq.total > report.boq.subtotal > 0
    for name in ("boq.csv", "boq.xlsx", "takeoff.csv", "schedule.csv", "schedule.xlsx", "summary.json"):
        assert (tmp_path / name).is_file(), name
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary["project_id"] == "PRJ-001"
    assert summary["boq"]["unpriced"] == 0
    assert summary["schedule"]["activities"] > 0
    assert summary["takeoff"]["finding_count"] == 0
    assert len(summary["digest"]) == 64
    assert "4D sequence not built" in " ".join(summary["notes"])


def test_pipeline_builds_four_d_when_links_are_supplied(demo_model, demo_library, demo_rate_book,
                                                        demo_takeoff_options, demo_excavation,
                                                        demo_rebar_schedule, demo_calendar, demo_dependencies,
                                                        tmp_path):
    view = build_model_view(demo_model)
    takeoff = run_takeoff(view, excavation_zones=demo_excavation, rebar_schedules=demo_rebar_schedule,
                          options=demo_takeoff_options)
    assert takeoff.item_totals
    # activity ids follow the BOQ code: ACT-<code without dots>
    links = (FourDLink("ACT-0330003", ("FOOT-1",)), FourDLink("ACT-0330002", ("COL-1",)))
    report = _run(demo_model, demo_library, demo_rate_book, demo_takeoff_options, demo_excavation,
                  demo_rebar_schedule, demo_calendar, demo_dependencies, output_dir=tmp_path, fourd_links=links)
    assert report.four_d is not None
    assert [window.element_id for window in report.four_d.windows] == ["FOOT-1", "COL-1"]
    assert report.four_d.unassigned_elements
    for name in ("fourd.csv", "fourd.xlsx", "fourd.json"):
        assert (tmp_path / name).is_file(), name
    payload = json.loads((tmp_path / "fourd.json").read_text(encoding="utf-8"))
    assert payload["element_count"] == 2
    assert payload["windows"][0]["element_id"] == "FOOT-1"


def test_pipeline_reports_missing_production_rates_instead_of_inventing_durations(
        demo_model, demo_rate_book, demo_takeoff_options, demo_excavation, demo_rebar_schedule, demo_calendar,
        tmp_path):
    from continuum_mcp.engineering_platform.cost import ResourceLibrary

    report = _run(demo_model, ResourceLibrary(), demo_rate_book, demo_takeoff_options, demo_excavation,
                  demo_rebar_schedule, demo_calendar, {}, output_dir=tmp_path)
    assert report.schedule is None
    assert report.boq.unpriced_items
    assert any("no production rate" in note for note in report.notes)
    assert (tmp_path / "boq.csv").is_file()
    assert not (tmp_path / "schedule.csv").exists()


def test_pipeline_summary_is_json_serialisable(demo_model, demo_library, demo_rate_book, demo_takeoff_options,
                                               demo_excavation, demo_rebar_schedule, demo_calendar,
                                               demo_dependencies):
    report = _run(demo_model, demo_library, demo_rate_book, demo_takeoff_options, demo_excavation,
                  demo_rebar_schedule, demo_calendar, demo_dependencies)
    text = json.dumps(report.summary(), ensure_ascii=False)
    assert "PRJ-001" in text
    assert report.files == {}


def test_four_d_scope_limits_the_element_universe(demo_model, demo_library, demo_rate_book, demo_takeoff_options,
                                                  demo_excavation, demo_rebar_schedule, demo_calendar,
                                                  demo_dependencies, tmp_path):
    links = (FourDLink("ACT-0330003", ("FOOT-1",)),)
    report = run_cost_and_4d(
        model=demo_model, library=demo_library, rate_book=demo_rate_book, currency="EGP",
        as_of=date(2026, 12, 20), project_start=date(2027, 1, 3), calendar=demo_calendar,
        excavation_zones=demo_excavation, rebar_schedules=demo_rebar_schedule,
        takeoff_options=demo_takeoff_options, dependencies=demo_dependencies, fourd_links=links,
        fourd_scope=["FOOT-1"], output_dir=tmp_path)
    assert report.four_d is not None
    assert report.four_d.unassigned_elements == ()
    with pytest.raises(KeyError, match="outside the model"):
        run_cost_and_4d(
            model=demo_model, library=demo_library, rate_book=demo_rate_book, currency="EGP",
            as_of=date(2026, 12, 20), project_start=date(2027, 1, 3), calendar=demo_calendar,
            excavation_zones=demo_excavation, rebar_schedules=demo_rebar_schedule,
            takeoff_options=demo_takeoff_options, dependencies=demo_dependencies, fourd_links=links,
            fourd_scope=["NOT-IN-MODEL"])
