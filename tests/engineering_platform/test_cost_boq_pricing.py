"""BOQ assembly, resource build-ups, market rates and file export."""
from __future__ import annotations

import csv
import zipfile
from datetime import date

import pytest

from continuum_mcp.engineering_platform.cost import (
    BOQ, MarketRate, MarkupPolicy, Productivity, RateBook, Resource, ResourceLibrary, Supplier, build_boq,
    build_model_view, build_up_rate, price_group, run_takeoff, write_csv)
from continuum_mcp.engineering_platform.cost.boq import BOQ_COLUMNS
from continuum_mcp.engineering_platform.cost.export import XlsxWorkbook, export_boq, export_takeoff_detail
from continuum_mcp.engineering_platform.cost.resources import CrewLine, RateError


def _takeoff(demo_model, demo_takeoff_options, demo_excavation, demo_rebar_schedule):
    return run_takeoff(build_model_view(demo_model), excavation_zones=demo_excavation,
                       rebar_schedules=demo_rebar_schedule, options=demo_takeoff_options)


def _boq(demo_model, demo_library, demo_rate_book, demo_takeoff_options, demo_excavation, demo_rebar_schedule,
         markup=None, rate_book=None):
    takeoff = _takeoff(demo_model, demo_takeoff_options, demo_excavation, demo_rebar_schedule)
    return build_boq(takeoff, library=demo_library, rate_book=rate_book or demo_rate_book,
                     as_of=date(2026, 12, 20), currency="EGP", markup=markup or MarkupPolicy(),
                     project_name="Demo building")


def test_boq_codes_are_unique_and_ordered(demo_model, demo_library, demo_rate_book, demo_takeoff_options,
                                          demo_excavation, demo_rebar_schedule):
    boq = _boq(demo_model, demo_library, demo_rate_book, demo_takeoff_options, demo_excavation, demo_rebar_schedule)
    codes = [item.code for item in boq.items]
    assert len(codes) == len(set(codes))
    assert codes == sorted(codes)
    assert all(code.count(".") == 2 for code in codes)
    assert boq.unpriced_items == ()


def test_boq_amounts_are_quantity_times_rate(demo_model, demo_library, demo_rate_book, demo_takeoff_options,
                                             demo_excavation, demo_rebar_schedule):
    boq = _boq(demo_model, demo_library, demo_rate_book, demo_takeoff_options, demo_excavation, demo_rebar_schedule)
    for item in boq.items:
        assert item.amount == pytest.approx(round(item.quantity * item.unit_rate, 2))
    assert boq.subtotal == pytest.approx(round(sum(item.amount for item in boq.items), 2))


def test_build_up_rate_matches_hand_calculation(demo_library):
    productivity = demo_library.productivity_for("CONC|slab|C30", "concrete")
    build_up = build_up_rate(productivity, demo_library, as_of=date(2026, 12, 20), currency="EGP")
    # Crew 4 x 60 = 240/hr; pump 350/hr; output 12 m3/hr; concrete 1.02 x 1450 = 1479/m3
    assert build_up.labour_cost == pytest.approx(240 / 12)
    assert build_up.equipment_cost == pytest.approx(350 / 12)
    assert build_up.material_cost == pytest.approx(1479.0)
    assert build_up.unit_rate == pytest.approx(20 + 350 / 12 + 1479.0)
    assert "SUP-1" in build_up.supplier_ids
    assert len(build_up.digest) == 64


def test_item_specific_productivity_wins_over_category(demo_model, demo_library, demo_rate_book,
                                                       demo_takeoff_options, demo_excavation, demo_rebar_schedule):
    boq = _boq(demo_model, demo_library, demo_rate_book, demo_takeoff_options, demo_excavation, demo_rebar_schedule)
    slab = next(item for item in boq.items if item.item_key == "CONC|slab|C30")
    beam = next(item for item in boq.items if item.item_key == "CONC|beam|C30")
    assert slab.unit_rate == pytest.approx(20 + 350 / 12 + 1479.0)
    assert beam.unit_rate == pytest.approx(240 / 8 + 350 / 8 + 1479.0)


def test_market_rate_is_used_when_valid(demo_model, demo_library, demo_rate_book, demo_takeoff_options,
                                        demo_excavation, demo_rebar_schedule):
    boq = _boq(demo_model, demo_library, demo_rate_book, demo_takeoff_options, demo_excavation, demo_rebar_schedule)
    beam_formwork = next(item for item in boq.items if item.item_key == "FORM|beam")
    assert beam_formwork.rate_basis == "market"
    assert beam_formwork.unit_rate == pytest.approx(95.0)
    assert beam_formwork.rate_source == "market-rate-survey-2026-12"


def test_expired_market_rate_falls_back_to_build_up(demo_model, demo_library, demo_takeoff_options,
                                                    demo_excavation, demo_rebar_schedule):
    expired = RateBook((MarketRate("FORM|beam", "m2", 95.0, "EGP", "old-survey", date(2026, 1, 1),
                                   valid_to=date(2026, 3, 1)),))
    boq = _boq(demo_model, demo_library, expired, demo_takeoff_options, demo_excavation, demo_rebar_schedule,
               rate_book=expired)
    beam_formwork = next(item for item in boq.items if item.item_key == "FORM|beam")
    assert beam_formwork.rate_basis == "build_up"
    assert beam_formwork.unit_rate != pytest.approx(95.0)


def test_markup_is_applied_once_and_matches_the_policy(demo_model, demo_library, demo_rate_book,
                                                      demo_takeoff_options, demo_excavation, demo_rebar_schedule):
    markup = MarkupPolicy(overhead_pct=0.08, profit_pct=0.05, contingency_pct=0.03)
    boq = _boq(demo_model, demo_library, demo_rate_book, demo_takeoff_options, demo_excavation, demo_rebar_schedule,
               markup=markup)
    overhead = round(boq.subtotal * 0.08, 2)
    profit = round((boq.subtotal + overhead) * 0.05, 2)
    contingency = round((boq.subtotal + overhead + profit) * 0.03, 2)
    assert boq.overhead_amount == pytest.approx(overhead)
    assert boq.profit_amount == pytest.approx(profit)
    assert boq.contingency_amount == pytest.approx(contingency)
    assert boq.total == pytest.approx(round(boq.subtotal + overhead + profit + contingency, 2))
    assert boq.findings == ()


def test_unpriced_item_is_reported_and_excluded_from_totals(demo_model, demo_rate_book, demo_takeoff_options,
                                                           demo_excavation, demo_rebar_schedule):
    library = ResourceLibrary()
    library.add_supplier(Supplier("S1", "Supplier", source_ref="q"))
    library.add_resource(Resource("R1", "material", "Concrete", "m3", 100, "EGP", "q", date(2026, 1, 1), supplier_id="S1"))
    library.add_productivity(Productivity("concrete", "category", "m3", 5.0, material_consumption={"R1": 1.0}))
    takeoff = _takeoff(demo_model, demo_takeoff_options, demo_excavation, demo_rebar_schedule)
    boq = build_boq(takeoff, library=library, rate_book=RateBook(), as_of=date(2026, 12, 20), currency="EGP")
    assert boq.unpriced_items
    assert all(item.amount is None for item in boq.unpriced_items)
    assert any(finding["code"] == "BOQ_ITEM_UNPRICED" for finding in boq.findings)
    assert boq.subtotal == pytest.approx(round(sum(i.amount for i in boq.priced_items), 2))


def test_double_markup_is_flagged(demo_model, demo_library, demo_takeoff_options, demo_excavation,
                                  demo_rebar_schedule):
    takeoff = _takeoff(demo_model, demo_takeoff_options, demo_excavation, demo_rebar_schedule)
    boq = build_boq(takeoff, library=demo_library, rate_book=RateBook(), as_of=date(2026, 12, 20),
                    currency="EGP", markup=MarkupPolicy(overhead_pct=0.1), rate_overhead_pct=0.1)
    assert any(finding["code"] == "DOUBLE_MARKUP_RISK" for finding in boq.findings)


def test_resource_validity_window_is_enforced():
    library = ResourceLibrary()
    library.add_supplier(Supplier("S", "Supplier", source_ref="q"))
    library.add_resource(Resource("M", "material", "Concrete", "m3", 100, "EGP", "q", date(2026, 1, 1),
                                  supplier_id="S", valid_to=date(2026, 6, 30)))
    library.add_productivity(Productivity("concrete", "category", "m3", 5.0, material_consumption={"M": 1.0}))
    productivity = library.productivity_for("CONC|slab|C30", "concrete")
    with pytest.raises(RateError, match="not valid on"):
        build_up_rate(productivity, library, as_of=date(2026, 12, 20), currency="EGP")
    assert build_up_rate(productivity, library, as_of=date(2026, 3, 1), currency="EGP").unit_rate == pytest.approx(100.0)


def test_currency_mismatch_is_rejected(demo_library):
    library = ResourceLibrary()
    library.add_supplier(Supplier("S", "Supplier", source_ref="q"))
    library.add_resource(Resource("M", "material", "Concrete", "m3", 100, "USD", "q", date(2026, 1, 1), supplier_id="S"))
    library.add_productivity(Productivity("concrete", "category", "m3", 5.0, material_consumption={"M": 1.0}))
    priced = price_group(item_key="CONC|slab|C30", category="concrete", unit="m3", quantity=1.0, library=library,
                         rate_book=RateBook(), as_of=date(2026, 12, 20), currency="EGP")
    assert not priced.priced
    assert "EGP" in priced.note


def test_material_resource_requires_a_supplier():
    with pytest.raises(RateError, match="supplier"):
        Resource("M", "material", "Concrete", "m3", 100, "EGP", "q", date(2026, 1, 1))


def test_csv_and_xlsx_export_are_written(demo_model, demo_library, demo_rate_book, demo_takeoff_options,
                                         demo_excavation, demo_rebar_schedule, tmp_path):
    takeoff = _takeoff(demo_model, demo_takeoff_options, demo_excavation, demo_rebar_schedule)
    boq = build_boq(takeoff, library=demo_library, rate_book=demo_rate_book, as_of=date(2026, 12, 20),
                    currency="EGP", markup=MarkupPolicy(0.08, 0.05, 0.03))
    files = export_boq(boq, csv_path=tmp_path / "boq.csv", xlsx_path=tmp_path / "boq.xlsx",
                       detail_sheets=[export_takeoff_detail(takeoff)])
    with open(files["csv"], encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == list(BOQ_COLUMNS)
    assert len(rows) == len(boq.items) + 1
    assert rows[1][0] == boq.items[0].code
    with zipfile.ZipFile(files["xlsx"]) as archive:
        names = set(archive.namelist())
        assert {"[Content_Types].xml", "xl/workbook.xml", "xl/worksheets/sheet1.xml",
                "xl/worksheets/sheet2.xml", "xl/worksheets/sheet3.xml", "xl/styles.xml"} <= names
        sheet = archive.read("xl/worksheets/sheet1.xml").decode()
        assert boq.items[0].code in sheet
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.load_workbook(files["xlsx"])
    assert workbook.sheetnames == ["BOQ", "Totals", "Takeoff detail"]
    sheet = workbook["BOQ"]
    assert [cell.value for cell in sheet[1]] == list(BOQ_COLUMNS)
    assert sheet.cell(row=2, column=1).value == boq.items[0].code
    assert isinstance(sheet.cell(row=2, column=5).value, (int, float))
    assert workbook["Totals"].cell(row=6, column=2).value == "Total"


def test_xlsx_rejects_mismatched_rows(tmp_path):
    workbook = XlsxWorkbook()
    with pytest.raises(ValueError, match="cells"):
        workbook.add_sheet("S", ["a", "b"], [[1, 2, 3]])


def test_write_csv_keeps_arabic_text(tmp_path):
    path = write_csv(tmp_path / "ar.csv", ["الوصف", "value"], [["خرسانة C30", 1.5]])
    content = path.read_text(encoding="utf-8-sig")
    assert "خرسانة C30" in content
