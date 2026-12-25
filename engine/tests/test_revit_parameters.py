# SPDX-License-Identifier: GPL-3.0-or-later
"""The built-in parameter table: Autodesk's published ids and names, checked in the tree.

The table is generated, so the thing to test is not "does it have the right name in it" - that
is Autodesk's page - but "is this file the file that page produced": its member count is the
number of entries, its sha256 is the fingerprint of its entries, no entry is nameless, and the
one id Autodesk's page gives two names is kept with both.

The runtime half is `rvt_worker._parameters`, tested against decoded element records built here:
every row is counted once, a built-in id is named, an unpublished id is counted and not named,
and a double whose unit the reader did not report is not attached as if it were millimetres.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp.programs.unified import revit_parameters, rvt_worker  # noqa: E402


class TableTests(unittest.TestCase):
    def setUp(self):
        self.document = revit_parameters.table()
        self.entries = self.document["entries"]

    def test_the_table_is_in_the_tree_and_not_missing(self):
        self.assertIsNone(self.document.get("missing"), self.document.get("missing"))
        self.assertGreater(len(self.entries), 3000, "a table this small is not Autodesk's enum")

    def test_the_count_and_the_fingerprint_are_the_entries_own(self):
        self.assertEqual(self.document["members"], len(self.entries))
        self.assertEqual(self.document["sha256"], revit_parameters.fingerprint(self.entries))

    def test_every_entry_has_a_name(self):
        nameless = [key for key, value in self.entries.items() if not value.get("names")]
        self.assertEqual(nameless, [])

    def test_one_id_can_carry_two_published_names_and_both_are_kept(self):
        # C# lets two enum members share a value; Autodesk's page does it for this one.
        self.assertEqual(sorted(self.entries["-1007900"]["names"]),
                         ["ARC_CURVE_CNTR_MRK_VISIBLE", "ARC_WALL_CNTR_MRK_VISIBLE"])
        self.assertEqual(revit_parameters.names_of(-1007900),
                         ["ARC_CURVE_CNTR_MRK_VISIBLE", "ARC_WALL_CNTR_MRK_VISIBLE"])

    def test_a_known_id_resolves_to_the_name_and_label_autodesk_publishes(self):
        self.assertEqual(revit_parameters.name_of(-1001205), "ALL_MODEL_COST")
        self.assertEqual(revit_parameters.label_of(-1001205), "Cost")
        self.assertEqual(revit_parameters.name_of(-1010103), "ALL_MODEL_DESCRIPTION")

    def test_an_unpublished_id_is_none_and_not_a_neighbour(self):
        for parameter_id in (-1001111, -1001101, -1001115, -1001116):
            self.assertIsNone(revit_parameters.name_of(parameter_id),
                              "an unpublished id must not be given a name from a nearby one")

    def test_describe_carries_the_source_and_the_fingerprint(self):
        described = revit_parameters.describe()
        self.assertEqual(described["members"], self.document["members"])
        self.assertEqual(described["sha256"], self.document["sha256"])
        self.assertIn("help.autodesk.com", described["source"])
        self.assertEqual(described["missing"], None)

    def test_check_reports_nothing_wrong_with_the_tree_s_copy(self):
        self.assertEqual(revit_parameters.check(), [])


def _element(element_id, rows, class_name="Wall"):
    return {"id": element_id, "class_name": class_name, "parameters": rows}


def _built_in(parameter_id, value, storage="Double", unit=None, si_value=None):
    return {"kind": "built_in", "parameter_id": parameter_id, "name": None, "value": value,
            "storage_type": storage, "si_unit": unit, "si_value": si_value}


class ParameterRowTests(unittest.TestCase):
    """Every row is counted once, and a number is never attached without its unit."""

    def setUp(self):
        self.elements = [
            _element(1, [
                _built_in(-1001205, 0.0),                                  # ALL_MODEL_COST, no unit
                _built_in(-1001108, -0.3048, unit="m", si_value=-0.3048),  # WALL_BASE_OFFSET, a length
                _built_in(-1001111, -0.3048),                              # unpublished, same value
                {"kind": "family", "name": "Pile Type", "value": 509468, "storage_type": "ElementId"},
                {"kind": "shared", "name": "Fire Rating", "value": "", "storage_type": "String"},
            ]),
            _element(2, [_built_in(-1010103, "Common brick", storage="String")]),
        ]
        self.attached, self.coverage = rvt_worker._parameters(self.elements)

    def test_every_row_is_counted_exactly_once(self):
        p = self.coverage
        self.assertEqual(p["rows"], p["attached_rows"] + p["not_attached"]["no_value"]
                         + p["not_attached"]["double_without_a_unit"] + p["rows_with_no_name"])
        self.assertEqual(p["rows"], 6)
        self.assertEqual(p["rows_with_no_name"], p["rows_built_in_without_a_name"])

    def test_a_built_in_id_is_named_from_the_table(self):
        self.assertEqual(self.attached["2"]["ALL_MODEL_DESCRIPTION"], "Common brick")
        self.assertEqual(self.coverage["rows_named_from_the_table"], 3)

    def test_a_double_is_attached_only_with_the_unit_the_reader_reported(self):
        self.assertEqual(self.attached["1"]["WALL_BASE_OFFSET_m"], -0.3048)
        self.assertNotIn("ALL_MODEL_COST", self.attached["1"],
                         "a double with no reported unit must not be attached as if it had one")
        self.assertEqual(self.coverage["not_attached"]["double_without_a_unit"], 1,
                         "only ALL_MODEL_COST is a named double with no unit; -1001111 has no name")

    def test_a_unitless_value_is_attached_as_it_is(self):
        self.assertEqual(self.attached["1"]["Pile Type"], 509468)

    def test_a_named_row_with_no_value_is_counted_not_attached(self):
        self.assertEqual(self.coverage["not_attached"]["no_value"], 1)
        self.assertNotIn("Fire Rating", self.attached["1"])

    def test_an_unpublished_id_is_counted_with_its_rows_and_its_twin(self):
        entry = self.coverage["built_in_ids_not_in_the_table"][0]
        self.assertEqual(entry["parameter_id"], -1001111)
        self.assertEqual(entry["rows"], 1)
        self.assertEqual(entry["classes"], ["Wall"])
        self.assertEqual(entry["rows_whose_value_the_same_element_carries_under_a_named_parameter"], 1)
        self.assertEqual(entry["named_parameter_with_the_same_value"], "WALL_BASE_OFFSET")

    def test_the_block_says_which_table_named_it(self):
        self.assertEqual(self.coverage["table"]["sha256"], revit_parameters.table()["sha256"])
        self.assertEqual(self.coverage["table"]["members"], revit_parameters.table()["members"])


if __name__ == "__main__":
    unittest.main()
