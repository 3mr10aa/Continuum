"""CSV and XLSX writers for BOQ, take-off detail, schedule and 4D output.

The XLSX writer is implemented here with the standard library only (zipfile and
XML), so the package needs no spreadsheet dependency. The files it writes are
ordinary Office Open XML workbooks: a header row in bold, frozen header, sized
columns and real numeric cells.
"""
from __future__ import annotations

import csv
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence
from xml.sax.saxutils import escape

__all__ = ["write_csv", "XlsxWorkbook", "export_boq", "export_takeoff_detail", "export_schedule",
           "export_four_d", "TAKEOFF_DETAIL_COLUMNS", "SCHEDULE_COLUMNS"]

TAKEOFF_DETAIL_COLUMNS = ("item_key", "category", "rule_id", "element_id", "element_class", "storey",
                          "unit", "value", "formula", "evidence")

SCHEDULE_COLUMNS = ("activity_id", "name", "duration_days", "early_start", "early_finish", "late_start",
                    "late_finish", "total_float_days", "free_float_days", "critical", "predecessors",
                    "successors", "quantity", "unit", "trade", "element_count", "item_keys", "notes")

_INVALID_SHEET_CHARS = set('[]:*?/\\')


def write_csv(path: str | Path, headers: Sequence[str], rows: Iterable[Sequence[Any]]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(list(headers))
        for row in rows:
            writer.writerow(["" if value is None else value for value in row])
    return target


def _column_letter(index: int) -> str:
    letters = ""
    current = index
    while current > 0:
        current, remainder = divmod(current - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


@dataclass
class _Sheet:
    name: str
    headers: Sequence[str]
    rows: Sequence[Sequence[Any]]
    widths: Sequence[float] | None
    decimal_columns: frozenset[int]


class XlsxWorkbook:
    """Minimal, dependency-free Office Open XML workbook writer."""

    def __init__(self, creator: str = "Continuum"):
        self.creator = creator
        self.sheets: list[_Sheet] = []

    def add_sheet(self, name: str, headers: Sequence[str], rows: Iterable[Sequence[Any]], *,
                  widths: Sequence[float] | None = None, decimal_columns: Iterable[int] = ()) -> None:
        cleaned = "".join(ch for ch in name if ch not in _INVALID_SHEET_CHARS)[:31] or "Sheet"
        if any(sheet.name == cleaned for sheet in self.sheets):
            raise ValueError(f"duplicate sheet name: {cleaned}")
        materialised = [list(row) for row in rows]
        for row in materialised:
            if len(row) != len(headers):
                raise ValueError(f"sheet {cleaned}: row has {len(row)} cells but {len(headers)} headers")
        self.sheets.append(_Sheet(cleaned, list(headers), materialised, widths, frozenset(decimal_columns)))

    @staticmethod
    def _cell(reference: str, value: Any, style: int, decimal: bool) -> str:
        if value is None or value == "":
            return f'<c r="{reference}" s="{style}"/>'
        if isinstance(value, bool):
            return f'<c r="{reference}" t="b" s="{style}"><v>{1 if value else 0}</v></c>'
        if isinstance(value, (int, float)):
            style = 2 if decimal else style
            return f'<c r="{reference}" s="{style}"><v>{value}</v></c>'
        text = escape(str(value))
        return f'<c r="{reference}" t="inlineStr" s="{style}"><is><t xml:space="preserve">{text}</t></is></c>'

    def _sheet_xml(self, sheet: _Sheet) -> str:
        columns = ""
        if sheet.widths:
            parts = []
            for index, width in enumerate(sheet.widths, start=1):
                parts.append(f'<col min="{index}" max="{index}" width="{width}" customWidth="1"/>')
            columns = "<cols>" + "".join(parts) + "</cols>"
        rows_xml = []
        header_cells = "".join(
            self._cell(f"{_column_letter(i)}{1}", header, 1, False) for i, header in enumerate(sheet.headers, start=1))
        rows_xml.append(f'<row r="1">{header_cells}</row>')
        for row_index, row in enumerate(sheet.rows, start=2):
            cells = "".join(
                self._cell(f"{_column_letter(col)}{row_index}", value, 0, (col - 1) in sheet.decimal_columns)
                for col, value in enumerate(row, start=1))
            rows_xml.append(f'<row r="{row_index}">{cells}</row>')
        dimension = f'A1:{_column_letter(len(sheet.headers))}{len(sheet.rows) + 1}'
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<dimension ref="{dimension}"/>'
            '<sheetViews><sheetView workbookViewId="0">'
            '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
            '</sheetView></sheetViews>'
            '<sheetFormatPr defaultRowHeight="15"/>'
            f"{columns}<sheetData>{''.join(rows_xml)}</sheetData></worksheet>")

    def save(self, path: str | Path) -> Path:
        if not self.sheets:
            raise ValueError("workbook has no sheets")
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        content_types = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/styles.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            + "".join(
                f'<Override PartName="/xl/worksheets/sheet{index}.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                for index in range(1, len(self.sheets) + 1))
            + '<Override PartName="/docProps/core.xml" '
            'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
            '<Override PartName="/docProps/app.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
            '</Types>')
        root_rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="xl/workbook.xml"/>'
            '<Relationship Id="rId2" '
            'Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" '
            'Target="docProps/core.xml"/>'
            '<Relationship Id="rId3" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" '
            'Target="docProps/app.xml"/>'
            '</Relationships>')
        workbook = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
            + "".join(
                f'<sheet name="{escape(sheet.name)}" sheetId="{index}" r:id="rId{index}"/>'
                for index, sheet in enumerate(self.sheets, start=1))
            + '</sheets></workbook>')
        workbook_rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(
                f'<Relationship Id="rId{index}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                f'Target="worksheets/sheet{index}.xml"/>'
                for index in range(1, len(self.sheets) + 1))
            + f'<Relationship Id="rId{len(self.sheets) + 1}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
            'Target="styles.xml"/></Relationships>')
        styles = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<numFmts count="1"><numFmt numFmtId="164" formatCode="#,##0.00"/></numFmts>'
            '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
            '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="3"><fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="gray125"/></fill>'
            '<fill><patternFill patternType="solid"><fgColor rgb="FFE8EEF7"/><bgColor indexed="64"/></patternFill></fill>'
            '</fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="3">'
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
            '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
            '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
            '</cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
            '</styleSheet>')
        core = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/">'
            f'<dc:creator>{escape(self.creator)}</dc:creator>'
            f'<cp:lastModifiedBy>{escape(self.creator)}</cp:lastModifiedBy>'
            '</cp:coreProperties>')
        app = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
            f'<Application>{escape(self.creator)}</Application></Properties>')
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml", content_types)
            archive.writestr("_rels/.rels", root_rels)
            archive.writestr("docProps/core.xml", core)
            archive.writestr("docProps/app.xml", app)
            archive.writestr("xl/workbook.xml", workbook)
            archive.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
            archive.writestr("xl/styles.xml", styles)
            for index, sheet in enumerate(self.sheets, start=1):
                archive.writestr(f"xl/worksheets/sheet{index}.xml", self._sheet_xml(sheet))
        return target


def export_boq(boq: Any, *, csv_path: str | Path | None = None, xlsx_path: str | Path | None = None,
               detail_sheets: Sequence[tuple[str, Sequence[str], Iterable[Sequence[Any]]]] = ()) -> dict[str, str]:
    from .boq import BOQ_COLUMNS

    headers = list(BOQ_COLUMNS)
    rows = [list(item.row().get(column, "") for column in headers) for item in boq.items]
    written: dict[str, str] = {}
    if csv_path:
        written["csv"] = str(write_csv(csv_path, headers, rows))
    if xlsx_path:
        workbook = XlsxWorkbook()
        workbook.add_sheet("BOQ", headers, rows,
                           widths=[10, 42, 42, 8, 12, 12, 14, 9, 12, 10, 12, 30, 24, 18, 30],
                           decimal_columns=[4, 5, 6])
        totals = [
            ["", "Subtotal (priced items)", "", "", "", "", round(boq.subtotal, 2), boq.currency],
            ["", f"Overhead {boq.markup.overhead_pct:.1%}", "", "", "", "", round(boq.overhead_amount, 2), boq.currency],
            ["", f"Profit {boq.markup.profit_pct:.1%}", "", "", "", "", round(boq.profit_amount, 2), boq.currency],
            ["", f"Contingency {boq.markup.contingency_pct:.1%}", "", "", "", "",
             round(boq.contingency_amount, 2), boq.currency],
            ["", "Total", "", "", "", "", round(boq.total, 2), boq.currency],
            ["", "Priced items / unpriced items", "", "", "", "",
             f"{len(boq.priced_items)} / {len(boq.unpriced_items)}", ""],
        ]
        workbook.add_sheet("Totals", ["", "Description", "", "", "", "", "Amount", "Currency"],
                           totals, widths=[4, 42, 4, 4, 4, 4, 14, 9], decimal_columns=[6])
        for name, sheet_headers, sheet_rows in detail_sheets:
            workbook.add_sheet(name, sheet_headers, sheet_rows, widths=[22] * len(sheet_headers))
        written["xlsx"] = str(workbook.save(xlsx_path))
    return written


def export_takeoff_detail(takeoff: Any) -> tuple[str, Sequence[str], list[list[Any]]]:
    rows = [[q.item_key, q.category, q.rule_id, q.element_id, q.element_class, q.storey or "", q.unit,
             round(q.value, 4), q.formula, "; ".join(q.evidence)] for q in takeoff.quantities]
    return "Takeoff detail", list(TAKEOFF_DETAIL_COLUMNS), rows


def export_schedule(schedule: Any, *, csv_path: str | Path | None = None,
                    xlsx_path: str | Path | None = None) -> dict[str, str]:
    rows = [[activity.row().get(column, "") for column in SCHEDULE_COLUMNS] for activity in schedule.activities]
    written: dict[str, str] = {}
    if csv_path:
        written["csv"] = str(write_csv(csv_path, list(SCHEDULE_COLUMNS), rows))
    if xlsx_path:
        workbook = XlsxWorkbook()
        workbook.add_sheet("Schedule", list(SCHEDULE_COLUMNS), rows,
                           widths=[12, 46, 10, 12, 12, 12, 12, 10, 10, 8, 16, 16, 10, 8, 12, 8, 24, 30])
        critical = [a.id for a in schedule.activities if a.critical]
        workbook.add_sheet("Summary", ["Field", "Value"], [
            ["Project start", schedule.project_start.isoformat()],
            ["Project finish", schedule.project_finish.isoformat()],
            ["Duration (working days)", schedule.project_duration_working_days],
            ["Calendar", schedule.calendar.id],
            ["Activity count", len(schedule.activities)],
            ["Critical path", " -> ".join(critical)],
        ], widths=[28, 80])
        written["xlsx"] = str(workbook.save(xlsx_path))
    return written


def export_four_d(four_d: Any, *, csv_path: str | Path | None = None,
                  xlsx_path: str | Path | None = None) -> dict[str, str]:
    from .fourd import FOUR_D_COLUMNS

    rows = [[window.row().get(column, "") for column in FOUR_D_COLUMNS] for window in four_d.windows]
    written: dict[str, str] = {}
    if csv_path:
        written["csv"] = str(write_csv(csv_path, list(FOUR_D_COLUMNS), rows))
    if xlsx_path:
        workbook = XlsxWorkbook()
        workbook.add_sheet("4D sequence", list(FOUR_D_COLUMNS), rows, widths=[10, 20, 14, 46, 12, 12, 10, 14, 22])
        workbook.add_sheet("4D findings", ["Code", "Subject", "Message"],
                           [[f.code, f.subject, f.message] for f in four_d.findings], widths=[34, 22, 80])
        written["xlsx"] = str(workbook.save(xlsx_path))
    return written
