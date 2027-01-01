# SPDX-License-Identifier: GPL-3.0-or-later
"""A grid line drawn in two places means the sheets are not registered - and nothing else.

The check this holds was added with the v4 reader fixes and shipped without a test. On a real
sheet (`architecture-floor-plan.dxf`, one A-GRID layer, eleven labelled grid lines) two identical
copies at the same origin reported eleven conflicts, every one of them 247.7 mm: the label beside
a grid line had been matched to a short leader drawn next to the bubble, and the distance was
measured from one line's start to the other's middle. A check that cries on identical sheets is
worth no more than one that stays silent on a broken pair.

What these tests hold, and what the numbers have to be:

* Two identical sheets: no conflict at all.
* One sheet moved 2000 mm across the vertical grid lines: seven conflicts, each 2000.0 mm - and
  the four horizontal grid lines are silent, because sliding along a line does not move it off
  itself. Moving in y turns that round: four conflicts, the horizontal lines.
* A label that sits on a line running another way is named as not comparable, not counted as a
  misregistration, and not dropped without a word.
* A leader line beside a grid label is not the grid line: the longest labelled line wins.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[4]))          # engine/

import ezdxf  # noqa: E402

from continuum_mcp.programs.unified.checks import run_checks  # noqa: E402
from continuum_mcp.programs.unified.model import build_model, load_project  # noqa: E402

GRID_LAYER = "A-GRID"


def a_sheet(folder: Path, name: str = "sheet.dxf", leader: bool = True) -> Path:
    """Three vertical and two horizontal grid lines, each with its own label.

    `leader` draws the short line that broke the check on the real sheet: a bubble leader a few
    hundred millimetres long, starting at the grid line's end, with the label nearest to it.
    """
    document = ezdxf.new("R2018")
    document.header["$INSUNITS"] = 4      # millimetres: the numbers below are millimetres
    document.layers.add(GRID_LAYER)
    space = document.modelspace()
    for index, x in enumerate((2200.0, 5500.0, 8800.0)):
        space.add_line((x, 2800.0), (x, 13800.0), dxfattribs={"layer": GRID_LAYER})
        space.add_text(str(index + 1), height=300.0,
                       dxfattribs={"layer": GRID_LAYER}).set_placement((x, 2600.0))
        if leader:
            # the leader leaves the top of the grid line at an angle, and the bubble sits on it
            space.add_line((x, 13800.0), (x + 500.0, 14200.0), dxfattribs={"layer": GRID_LAYER})
    for label, y in zip("AB", (3600.0, 6730.0)):
        space.add_line((1400.0, y), (22800.0, y), dxfattribs={"layer": GRID_LAYER})
        space.add_text(label, height=300.0,
                       dxfattribs={"layer": GRID_LAYER}).set_placement((1200.0, y))
    path = folder / name
    document.saveas(path)
    return path


class GridRegistration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.folder = Path(cls.tmp.name)
        cls.sheet = a_sheet(cls.folder)
        # a project needs levels and defaults; the sample is the one the package already uses
        sample = cls.folder / "sample"
        sys.path.insert(0, str(HERE.parents[0] / ".." / "examples"))
        import make_sample  # noqa: E402

        make_sample.main(sample)
        cls.project = load_project(sample / "project.json")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def two_sheets(self, offset):
        project = {**self.project,
                   "drawings": [
                       {"id": "sheet-a", "path": str(self.sheet), "discipline": "arch",
                        "level": "L01", "offset": [0, 0], "rotation": 0},
                       {"id": "sheet-b", "path": str(self.sheet), "discipline": "struct",
                        "level": "L01", "offset": offset, "rotation": 0}]}
        return build_model(project)

    @staticmethod
    def conflicts(model):
        return sorted((c["label"], c["distance_mm"]) for c in (model.get("grid_conflicts") or []))

    def test_two_identical_sheets_are_not_a_conflict(self):
        model = self.two_sheets([0, 0])
        self.assertEqual(len(model["grids"]), 5, "the five labelled grid lines were not read")
        self.assertEqual(self.conflicts(model), [])
        self.assertEqual([r for r in run_checks(model) if r["rule"] == "GRID_MISMATCH"], [])

    def test_a_sheet_moved_across_the_vertical_grid_reports_those_lines_at_their_distance(self):
        model = self.two_sheets([2000, 0])
        self.assertEqual(self.conflicts(model), [("1", 2000.0), ("2", 2000.0), ("3", 2000.0)])
        mismatches = [r for r in run_checks(model) if r["rule"] == "GRID_MISMATCH"]
        self.assertEqual(len(mismatches), 3)
        self.assertEqual({r["severity"] for r in mismatches}, {"critical"})

    def test_a_sheet_moved_along_the_horizontal_grid_reports_the_other_two(self):
        model = self.two_sheets([0, 2000])
        self.assertEqual(self.conflicts(model), [("A", 2000.0), ("B", 2000.0)])

    def test_a_leader_beside_a_label_is_not_the_grid_line(self):
        """The line that carried the label on the real sheet was a leader, and it was shorter."""
        with tempfile.TemporaryDirectory() as folder:
            sheet = a_sheet(Path(folder), "with-leader.dxf", leader=True)
            project = {**self.project,
                       "drawings": [
                           {"id": "a", "path": str(sheet), "discipline": "arch", "level": "L01",
                            "offset": [0, 0], "rotation": 0},
                           {"id": "b", "path": str(sheet), "discipline": "struct", "level": "L01",
                            "offset": [0, 0], "rotation": 0}]}
            model = build_model(project)
        self.assertEqual(self.conflicts(model), [])
        self.assertEqual(model.get("grid_not_comparable") or [], [])

    def test_a_label_on_a_line_running_another_way_is_named_not_counted(self):
        """A label that lands on a line at another angle is said, and is not a misregistration."""
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            first = a_sheet(folder, "first.dxf", leader=False)
            document = ezdxf.new("R2018")
            document.header["$INSUNITS"] = 4
            document.layers.add(GRID_LAYER)
            space = document.modelspace()
            # the same labels, on lines turned 90 degrees: nothing here is the other sheet's axis
            for index, y in enumerate((2200.0, 5500.0, 8800.0)):
                space.add_line((1400.0, y), (13800.0, y), dxfattribs={"layer": GRID_LAYER})
                space.add_text(str(index + 1), height=300.0,
                               dxfattribs={"layer": GRID_LAYER}).set_placement((1200.0, y))
            turned = folder / "turned.dxf"
            document.saveas(turned)
            project = {**self.project,
                       "drawings": [
                           {"id": "a", "path": str(first), "discipline": "arch", "level": "L01",
                            "offset": [0, 0], "rotation": 0},
                           {"id": "b", "path": str(turned), "discipline": "struct", "level": "L01",
                            "offset": [0, 0], "rotation": 0}]}
            model = build_model(project)
        self.assertEqual(self.conflicts(model), [])
        named = model.get("grid_not_comparable") or []
        self.assertEqual(sorted(c["label"] for c in named), ["1", "2", "3"])
        self.assertTrue(any("not compared" in note for note in model["notes"]),
                        "a grid that could not be compared was dropped without a word")


if __name__ == "__main__":
    unittest.main()
