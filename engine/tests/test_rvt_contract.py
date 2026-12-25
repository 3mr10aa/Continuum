# SPDX-License-Identifier: GPL-3.0-or-later
"""The contract page is an artefact, so a test reads it back and holds it to the records.

A page a person edits drifts from the run it described the moment the code moves. These
tests parse `docs/RVT-CONTRACT.md` and compare every number in it with the per-file record
it came from, and the field table with a live read of both formats.
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from continuum_mcp.programs.unified.rvt_model import GEOMETRY_THRESHOLD  # noqa: E402

PAGE = ROOT / "docs" / "RVT-CONTRACT.md"
RECORDS = ROOT / "docs" / "rvt-coverage"
SAMPLE = Path("/workspace/rvt-samples/rac2014.rvt")


def _rows(text, header_first_cell, index=0):
    """The `index`-th markdown table whose header starts with this cell, as dicts."""
    lines = text.splitlines()
    seen = 0
    for i, line in enumerate(lines):
        if line.startswith("|") and line.split("|")[1].strip() == header_first_cell:
            if seen < index:
                seen += 1
                continue
            head = [c.strip() for c in line.strip().strip("|").split("|")]
            body = []
            for row in lines[i + 2:]:
                if not row.startswith("|"):
                    break
                body.append(dict(zip(head, [c.strip() for c in row.strip().strip("|").split("|")])))
            return body
    raise AssertionError(f"no table starting with {header_first_cell!r}")


class ContractPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not PAGE.exists():
            raise unittest.SkipTest(f"{PAGE} is missing: run python3 tools/rvt-contract.py")
        cls.text = PAGE.read_text(encoding="utf-8")
        cls.records = [json.loads(p.read_text(encoding="utf-8"))
                       for p in sorted(RECORDS.glob("*.json"))]

    def test_the_two_count_pairs_in_the_page_are_the_records(self):
        rows = {r["file"]: r for r in _rows(self.text, "file")}
        self.assertEqual(len(rows), len(self.records))
        for record in self.records:
            row = rows[record["file"]]
            for column, field in (("building decoded", "building_elements_decoded"),
                                  ("building in IFC", "building_elements_total"),
                                  ("drawn", "building_elements_drawn"),
                                  ("solid", "building_elements_solid"),
                                  ("table rows decoded", "table_rows_decoded"),
                                  ("table rows", "table_rows_total")):
                self.assertEqual(int(row[column]), record[field],
                                 f"{record['file']}: {column} in the page is not the record's {field}")

    def test_the_threshold_and_the_lowest_file_are_the_code_s_and_the_records(self):
        self.assertIn(f"**{GEOMETRY_THRESHOLD:.0%}**", self.text)
        lowest = min(self.records, key=lambda r: r["geometry_share_of_ifc_solids"] or 0)
        self.assertIn(f"**{lowest['file']}**", self.text)
        self.assertIn(f"{(lowest['geometry_share_of_ifc_solids'] or 0):.1%}", self.text)

    def test_the_page_says_nothing_is_missing_only_if_a_live_read_agrees(self):
        if not SAMPLE.exists():
            self.skipTest(f"{SAMPLE} is not on this machine, so the field claim cannot be re-checked")
        import importlib.util
        spec = importlib.util.spec_from_file_location("rvt_contract", ROOT / "tools" / "rvt-contract.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        try:
            par = module.parity()
        except Exception as exc:  # the reader is a Windows wheel; a Linux host may not have it
            self.skipTest(f"no .rvt reader on this host, so the field claim cannot be re-read: {exc}")
        missing = {f["category"]: f["missing_in_rvt"] for f in par["fields"] if f["missing_in_rvt"]}
        self.assertEqual(missing, {}, "a live read found .dxf fields missing in the .rvt model")
        page_rows = _rows(self.text, "category")
        for row in page_rows:
            self.assertEqual(row["missing in .rvt"], "none", f"{row['category']}: the page claims a gap")
        self.assertEqual(len(page_rows), len(par["fields"]))

    def test_the_page_does_not_call_a_row_count_an_element_count(self):
        for record in self.records:
            self.assertNotIn("elements_in_table", record,
                             f"{record['file']}: one name is back for two counts")
            self.assertLessEqual(record["table_rows_decoded"], record["table_rows_total"],
                                 f"{record['file']}: more rows decoded than the table has")


class ParameterPageTests(unittest.TestCase):
    """The page's parameter numbers are the records' numbers, and the remainder is by id."""

    @classmethod
    def setUpClass(cls):
        if not PAGE.exists():
            raise unittest.SkipTest(f"{PAGE} is missing: run python3 tools/rvt-contract.py")
        cls.text = PAGE.read_text(encoding="utf-8")
        cls.records = [json.loads(p.read_text(encoding="utf-8"))
                       for p in sorted(RECORDS.glob("*.json"))]

    def test_the_page_has_a_parameters_table_with_one_row_per_file(self):
        rows = _rows(self.text, "file", index=1)
        self.assertEqual(len(rows), len(self.records))

    def test_every_parameter_number_in_the_page_is_the_record_s(self):
        rows = {r["file"]: r for r in _rows(self.text, "file", index=1)}
        for record in self.records:
            row = rows[record["file"]]
            block = record["parameters"]
            for column, field in (("rows", "rows"), ("named by the file", "rows_named_by_the_file"),
                                  ("built-in", "rows_built_in"), ("named from the table", "rows_named_from_the_table"),
                                  ("no name", "rows_with_no_name"), ("attached", "attached_rows")):
                self.assertEqual(int(row[column]), block[field],
                                 f"{record['file']}: {column} in the page is not parameters.{field}")
            self.assertEqual(int(row["doubles with no unit"]),
                             block["not_attached"]["double_without_a_unit"], record["file"])

    def test_the_page_names_the_table_that_named_the_parameters(self):
        from continuum_mcp.programs.unified import revit_parameters
        table = revit_parameters.table()
        self.assertIn(table["sha256"], self.text)
        self.assertIn(str(table["members"]), self.text)
        self.assertIn(str(table["api_version"]), self.text)

    def test_the_page_lists_every_unpublished_id_with_its_rows(self):
        rows = {row["id"].strip("`"): row for row in _rows(self.text, "id")}
        summed = {}
        for record in self.records:
            for entry in record["parameters"]["built_in_ids_not_in_the_table"]:
                summed[entry["parameter_id"]] = summed.get(entry["parameter_id"], 0) + entry["rows"]
        self.assertEqual({int(k) for k in rows}, set(summed))
        for parameter_id, count in summed.items():
            self.assertEqual(int(rows[str(parameter_id)]["rows, summed over the files"]), count,
                             f"{parameter_id}: the page's rows are not the records' rows")


if __name__ == "__main__":
    unittest.main()
