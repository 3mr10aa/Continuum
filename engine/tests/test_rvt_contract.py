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


def _rows(text, header_first_cell):
    """The markdown table whose header starts with this cell, as dicts."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("|") and line.split("|")[1].strip() == header_first_cell:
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
        par = module.parity()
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


if __name__ == "__main__":
    unittest.main()
