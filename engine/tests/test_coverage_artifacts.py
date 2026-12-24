# SPDX-License-Identifier: GPL-3.0-or-later
"""The committed coverage records check themselves.

`docs/rvt-coverage/<file>.json` is what a person reads a number from, a month later, with no
way to re-run the read. So each record has to carry the counts its own shares were divided
by, and this test divides them again: a share without its denominator on the same page is a
number nobody can check.
"""
import json
import unittest
from pathlib import Path

FOLDER = Path(__file__).resolve().parents[1] / "docs" / "rvt-coverage"


class CoverageArtifactTests(unittest.TestCase):
    def setUp(self):
        self.files = sorted(FOLDER.glob("*.json"))
        self.assertTrue(self.files, f"no coverage records under {FOLDER}")

    def test_every_record_carries_the_counts_its_shares_divided_by(self):
        for path in self.files:
            row = json.loads(path.read_text(encoding="utf-8"))
            for field in ("file", "sha256", "elements_in_ifc", "ifc_solids", "ifc_spaces",
                          "with_real", "with_box", "with_parts", "spaces_with_body",
                          "geometry_share_of_ifc_solids", "geometry_share_of_ifc_all",
                          "drawn_share", "gate"):
                self.assertIn(field, row, f"{path.name} is missing {field}")

    def test_the_solids_and_the_spaces_are_the_elements_in_the_ifc(self):
        for path in self.files:
            row = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(row["ifc_solids"] + row["ifc_spaces"], row["elements_in_ifc"],
                             f"{path.name}: solids + spaces must be the elements in the IFC")

    def test_each_share_divides_by_the_count_in_its_name(self):
        for path in self.files:
            row = json.loads(path.read_text(encoding="utf-8"))
            real = row["with_real"]
            if row["ifc_solids"]:
                self.assertAlmostEqual(row["geometry_share_of_ifc_solids"] / (real / row["ifc_solids"]),
                                       1.0, places=4, msg=f"{path.name}: solids share")
            if row["elements_in_ifc"]:
                self.assertAlmostEqual(row["geometry_share_of_ifc_all"] / (real / row["elements_in_ifc"]),
                                       1.0, places=4, msg=f"{path.name}: all share")

    def test_a_space_with_a_body_is_not_a_space_without_one(self):
        for path in self.files:
            row = json.loads(path.read_text(encoding="utf-8"))
            self.assertLessEqual(row["spaces_with_body"], row["ifc_spaces"],
                                 f"{path.name}: more spaces with bodies than spaces")
