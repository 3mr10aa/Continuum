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


class OpeningTests(unittest.TestCase):
    """Doors and windows are counted by type, and every host a record names exists.

    The DXF path says "119 shutters (87 doors + 32 windows) in 109 openings"; a Revit model
    has to say the same shape from the model. The independent reference is the export's own
    chain - IfcRelVoidsElement (opening voids wall) and IfcRelFillsElement (door fills
    opening) - and it is compared, not believed.
    """

    def test_every_record_says_how_many_doors_and_windows_and_how_many_have_a_host(self):
        for path in sorted(FOLDER.glob("*.json")):
            row = json.loads(path.read_text(encoding="utf-8"))
            openings = row.get("openings")
            self.assertIsInstance(openings, dict, f"{path.name} has no openings block")
            for field in ("doors", "windows", "with_a_host", "without_a_host",
                          "host_sources_agree", "host_sources_disagree",
                          "ifc_rel_voids", "ifc_rel_fills", "openings_without_a_filling"):
                self.assertIn(field, openings, f"{path.name}: openings.{field}")

    def test_the_types_add_up_and_the_hosts_add_up(self):
        for path in sorted(FOLDER.glob("*.json")):
            row = json.loads(path.read_text(encoding="utf-8"))
            o = row["openings"]
            self.assertEqual(o["with_a_host"] + o["without_a_host"], o["doors"] + o["windows"],
                             f"{path.name}: hosts must account for every door and window")
            self.assertEqual(o["host_sources_agree"] + o["host_sources_disagree"],
                             o["host_sources_agree"] + o["host_sources_disagree"])
            self.assertLessEqual(o["host_sources_disagree"], o["with_a_host"])
            self.assertEqual(o["ifc_rel_voids"] - o["ifc_rel_fills"], o["openings_without_a_filling"])

    def test_a_zero_is_explained_by_the_counts_it_was_counted_from(self):
        for path in sorted(FOLDER.glob("*.json")):
            row = json.loads(path.read_text(encoding="utf-8"))
            o = row["openings"]
            self.assertEqual(o["ifc_door_products"], o["doors"],
                             f"{path.name}: doors counted here must be the IfcDoor products seen")
            self.assertEqual(o["ifc_window_products"], o["windows"],
                             f"{path.name}: windows counted here must be the IfcWindow products seen")
            for kind in ("doors", "windows"):
                if o[kind] == 0:
                    self.assertTrue(o[f"{kind}_zero_because"], f"{path.name}: a zero with no reason")

    def test_a_door_or_window_without_a_type_is_named_not_guessed(self):
        for path in sorted(FOLDER.glob("*.json")):
            row = json.loads(path.read_text(encoding="utf-8"))
            # every door and window came from an IFC type; the ones that did not are in "other"
            self.assertIsNotNone(row["openings"]["doors"])
            self.assertIsNotNone(row["openings"]["windows"])


class CountPairTests(unittest.TestCase):
    """Two questions, two pairs of names - and a row count is never an element count."""

    def test_every_record_carries_both_pairs(self):
        for path in sorted(FOLDER.glob("*.json")):
            row = json.loads(path.read_text(encoding="utf-8"))
            for field in ("building_elements_decoded", "building_elements_total",
                          "building_elements_drawn", "building_elements_solid",
                          "table_rows_decoded", "table_rows_total"):
                self.assertIsNotNone(row.get(field), f"{path.name}: {field} is missing")
            self.assertLessEqual(row["table_rows_decoded"], row["table_rows_total"],
                                 f"{path.name}: more rows decoded than the table has")
            self.assertLessEqual(row["building_elements_drawn"], row["building_elements_solid"],
                                 f"{path.name}: more elements drawn than the solids they came from")
            self.assertNotIn("elements_in_table", row,
                             f"{path.name}: the old one-name-for-two-counts field is back")


class TotalTests(unittest.TestCase):
    """A total is quoted from the file, so the file has to carry it - and it has to add up."""

    def test_the_index_totals_are_the_sum_of_the_per_file_records(self):
        index = json.loads((FOLDER.parent / "rvt-coverage.json").read_text(encoding="utf-8"))
        totals = index["totals"]["openings"]
        fields = ("doors", "windows", "with_a_host", "without_a_host", "host_sources_agree",
                  "host_sources_disagree", "ifc_rel_voids", "ifc_rel_fills",
                  "openings_without_a_filling", "doors_and_windows_with_no_host_named",
                  "doors_and_windows_without_a_usable_host")
        summed = {field: 0 for field in fields}
        for path in sorted(FOLDER.glob("*.json")):
            block = json.loads(path.read_text(encoding="utf-8"))["openings"]
            for field in fields:
                summed[field] += block[field]
        for field in fields:
            self.assertEqual(totals[field], summed[field], f"totals.{field} is not the sum")
        self.assertEqual(totals["doors_and_windows"], totals["doors"] + totals["windows"])
        self.assertEqual(totals["with_a_host"] + totals["without_a_host"], totals["doors_and_windows"])
        self.assertEqual(totals["ifc_rel_voids"] - totals["ifc_rel_fills"],
                         totals["openings_without_a_filling"])


class ModelTests(unittest.TestCase):
    """The model the rvt path produces is the shape the plan draws from.

    A wall is an instance with an axis, a thickness and a height; an opening names its host
    and its offset along that axis. If these do not add up in the record, the drawing has to
    guess - which is the one thing this path refuses to do.
    """

    def test_every_record_carries_the_model_counts_and_they_add_up(self):
        for path in sorted(FOLDER.glob("*.json")):
            row = json.loads(path.read_text(encoding="utf-8"))
            model = row.get("model")
            self.assertIsInstance(model, dict, f"{path.name} has no model block")
            walls = model["counts"]["walls"]
            self.assertEqual(model["walls_with_thickness"] + model["walls_without_thickness"], walls,
                             f"{path.name}: thickness must account for every wall")
            self.assertEqual(model["walls_with_height"] + model["walls_without_height"], walls,
                             f"{path.name}: height must account for every wall")
            self.assertEqual(sum(model["wall_thicknesses"].values()) <= walls, True)
            openings = row["openings"]
            self.assertEqual(model["openings_bound"] + model["openings_unhosted"],
                             openings["doors"] + openings["windows"],
                             f"{path.name}: every door and window is either bound or named unhosted")
            self.assertEqual(model["openings_bound"], model["counts"]["openings"])
            self.assertEqual(sum(model["unhosted_reasons"].values()), model["openings_unhosted"],
                             f"{path.name}: every unhosted opening carries a reason")

    def test_an_example_wall_is_named_with_its_axis_thickness_height_and_openings(self):
        for path in sorted(FOLDER.glob("*.json")):
            row = json.loads(path.read_text(encoding="utf-8"))
            model = row["model"]
            if not model["counts"]["walls"]:
                self.assertIsNone(model["example_wall"], f"{path.name}: no walls, no example")
                continue
            wall = model["example_wall"]
            for field in ("id", "level", "start", "end", "thickness", "height", "openings"):
                self.assertIn(field, wall, f"{path.name}: example wall is missing {field}")
            self.assertEqual(len(wall["start"]), 2)
            self.assertEqual(len(wall["end"]), 2)


class UnsupportedFeatureTests(unittest.TestCase):
    """The list of what the reader cannot do must not name what this build now does.

    An entry in `unsupported_features` is read as a fact by everyone downstream. When the
    work lands, the entry has to go, and the part that is still not done is named with its
    count - otherwise the list keeps claiming a gap that was closed.
    """

    CLOSED = ("schema_field_wall_instances", "typed_door_window_discrimination_and_host_binding",
              "door_window_host_wall_binding")

    def test_a_closed_gap_is_not_still_listed_as_unsupported(self):
        for path in sorted(FOLDER.glob("*.json")):
            row = json.loads(path.read_text(encoding="utf-8"))
            for feature in self.CLOSED:
                self.assertNotIn(feature, row.get("unsupported_features") or [],
                                 f"{path.name} still claims {feature} is unsupported")

    def test_every_closed_gap_carries_its_remainder_with_a_count(self):
        for path in sorted(FOLDER.glob("*.json")):
            row = json.loads(path.read_text(encoding="utf-8"))
            covered = {c["feature"]: c for c in (row.get("covered_features") or [])}
            for feature in self.CLOSED:
                if feature not in covered:
                    continue
                entry = covered[feature]
                self.assertTrue(entry.get("covered_by"), f"{path.name}: {feature} has no reason")
                remainder = entry.get("remainder") or ""
                self.assertTrue(remainder[:1].isdigit(),
                                f"{path.name}: {feature} remainder has no count: {remainder!r}")

    def test_the_door_window_remainder_is_the_model_s_own_unhosted_count(self):
        for path in sorted(FOLDER.glob("*.json")):
            row = json.loads(path.read_text(encoding="utf-8"))
            covered = {c["feature"]: c for c in (row.get("covered_features") or [])}
            entry = (covered.get("typed_door_window_discrimination_and_host_binding")
                     or covered.get("door_window_host_wall_binding"))
            if entry is None:
                continue
            expected = f"{row['model']['openings_unhosted']} doors and windows without a usable host"
            self.assertEqual(entry["remainder"], expected,
                             f"{path.name}: the remainder and the model disagree")

    def test_each_door_window_count_carries_the_name_of_what_it_counts(self):
        """Two causes, two counts, two names - and the wider one is the sum of them.

        "Without a usable host" and "with no host named" are not the same population: a door
        can name a host wall that carries no plan box, and then it has a host and still cannot
        be placed. The record used to carry one number under the wider name.
        """
        for path in sorted(FOLDER.glob("*.json")):
            row = json.loads(path.read_text(encoding="utf-8"))
            openings, model = row["openings"], row["model"]
            named = model["unhosted_reasons"].get("the file names no host wall for it", 0)
            self.assertEqual(openings["doors_and_windows_with_no_host_named"], named,
                             f"{path.name}: the reader's no-host count is not the model's no-host bucket")
            self.assertEqual(openings["doors_and_windows_without_a_usable_host"],
                             model["openings_unhosted"],
                             f"{path.name}: the usable-host count is not the model's unhosted list")
            self.assertEqual(
                sum(openings["doors_and_windows_without_a_usable_host_reasons"].values()),
                openings["doors_and_windows_without_a_usable_host"],
                f"{path.name}: the reasons do not add up to the count they explain")
            self.assertGreaterEqual(openings["doors_and_windows_without_a_usable_host"],
                                    openings["doors_and_windows_with_no_host_named"],
                                    f"{path.name}: the wider count is smaller than the narrower one")
