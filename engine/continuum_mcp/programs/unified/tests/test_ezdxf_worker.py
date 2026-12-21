# SPDX-License-Identifier: GPL-3.0-or-later
"""The ezdxf boundary: binary DXF reads, the pure reader keeps every ASCII drawing.

The claim these tests hold, in the owner's terms: adding a second reader must not
change a single drawing that reads today. So the first test is about what is
unchanged, and only then about what is new.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from continuum_mcp.programs.unified.dxf_reader import (
    ReaderFailed,
    Unreadable,
    ReaderMissing,
    ReaderTimedOut,
    read_dxf,
)

WORKER = Path(__file__).resolve().parents[1] / "ezdxf_worker.py"


def _ezdxf():
    try:
        import ezdxf
    except ImportError:
        return None
    return ezdxf


def _drawing(ezdxf, path: Path, binary: bool) -> None:
    doc = ezdxf.new("R2018", setup=True)
    msp = doc.modelspace()
    msp.add_line((0, 0), (5000, 0), dxfattribs={"layer": "WALLS"})
    msp.add_lwpolyline([(0, 0), (0, 4000), (5000, 4000), (5000, 0)], close=True,
                       dxfattribs={"layer": "WALLS"})
    msp.add_text("ROOM 101", height=250, dxfattribs={"layer": "TEXT"}).set_placement((1000, 1000))
    dim = msp.add_linear_dim(base=(0, -800), p1=(0, 0), p2=(5000, 0), dxfattribs={"layer": "DIMS"})
    dim.render()
    hatch = msp.add_hatch(color=8, dxfattribs={"layer": "HATCH"})
    hatch.paths.add_polyline_path([(0, 0), (0, 4000), (5000, 4000), (5000, 0)], is_closed=True)
    msp.add_leader([(6000, 0), (6500, 500)], dxfattribs={"layer": "LEAD"})
    block = doc.blocks.new(name="DOOR")
    block.add_line((0, 0), (900, 0))
    msp.add_blockref("DOOR", (1000, 0), dxfattribs={"layer": "DOORS"})
    doc.saveas(str(path), fmt="bin" if binary else "asc")


@unittest.skipUnless(_ezdxf(), "ezdxf is not installed, so there is no second reader to test")
class EzdxfBoundary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.binary = self.dir / "binary.dxf"
        self.ascii = self.dir / "ascii.dxf"
        _drawing(_ezdxf(), self.binary, binary=True)
        _drawing(_ezdxf(), self.ascii, binary=False)

    def test_an_ascii_drawing_still_goes_through_the_pure_reader(self):
        drawing = read_dxf(self.ascii)
        self.assertNotIn("reader", drawing, "an ASCII drawing must not change reader")
        self.assertEqual(drawing["records_source"], "the file itself")
        # The pure reader reads a dimension, a hatch and a leader, with the numbers the file
        # states, so nothing of the three is left over as unsupported - and none of them is a
        # building element: they are annotations, kept apart from the geometry.
        self.assertEqual(drawing["unsupported"], {})
        kinds = [a["type"] for a in drawing["annotations"]]
        self.assertEqual(kinds.count("dimension"), 1)
        self.assertEqual(kinds.count("hatch"), 1)
        self.assertEqual(kinds.count("leader"), 1)
        self.assertEqual([e["type"] for e in drawing["entities"]].count("dimension"), 0)
        dimension = next(a for a in drawing["annotations"] if a["type"] == "dimension")
        self.assertAlmostEqual(dimension["measurement"], 5_000_000.0, places=3)

    def test_binary_dxf_is_read_instead_of_refused(self):
        drawing = read_dxf(self.binary)
        self.assertIn(drawing["exit_code"], (0, 3))
        kinds = {e["type"] for e in drawing["entities"]}
        self.assertTrue({"line", "poly", "text"} <= kinds, kinds)
        # The pure reader answers a binary drawing itself: ezdxf is not the one deciding what
        # the drawing holds, so it cannot be the one that loses an INSERT.
        self.assertNotIn("reader", drawing)
        self.assertEqual(len(drawing["entities"]), len(read_dxf(self.ascii)["entities"]))

    def test_the_two_readers_agree_on_the_geometry_they_share(self):
        pure, second = read_dxf(self.ascii), read_dxf(self.binary)
        pure_lines = sorted(tuple(map(tuple, e["pts"])) for e in pure["entities"] if e["type"] == "line")
        second_lines = sorted(tuple(map(tuple, e["pts"])) for e in second["entities"] if e["type"] == "line")
        self.assertEqual(pure_lines, second_lines, "the same line must land in the same place")

    def test_annotations_carry_the_number_not_only_the_shape(self):
        drawing = read_dxf(self.binary)
        dimensions = [a for a in drawing["annotations"] if a["type"] == "dimension"]
        hatches = [a for a in drawing["annotations"] if a["type"] == "hatch"]
        leaders = [a for a in drawing["annotations"] if a["type"] == "leader"]
        self.assertEqual(len(dimensions), 1)
        self.assertAlmostEqual(dimensions[0]["measurement"], 5_000_000.0, places=3)
        self.assertEqual(len(hatches), 1)
        self.assertGreater(hatches[0]["area"], 0.0)
        self.assertEqual(len(leaders[0]["pts"]), 2)

    def test_annotation_graphics_never_enter_the_entity_list(self):
        drawing = read_dxf(self.binary)
        layers = {e["layer"] for e in drawing["entities"]}
        self.assertNotIn("DIMS", layers, "a dimension's own lines are not building geometry")
        self.assertNotIn("LEAD", layers)

    def test_a_broken_binary_file_is_a_named_failure_not_a_crash(self):
        broken = self.dir / "broken.dxf"
        broken.write_bytes(b"AutoCAD Binary DXF\r\n\x1a\x00" + b"\x00" * 64)
        # The pure reader answers a binary drawing now, so a broken one comes back as the
        # reader's own refusal - named, with what it decoded - not as a crash and not as a
        # missing optional reader.
        with self.assertRaises(Unreadable) as caught:
            read_dxf(broken)
        self.assertIn("binary DXF", str(caught.exception))

    def test_the_worker_says_by_name_when_the_reader_is_absent(self):
        # Hide the user site-packages from the worker only: the same run must come back
        # as exit 4 with a reason, never as a traceback the caller has to parse.
        env = {**os.environ, "PYTHONNOUSERSITE": "1"}
        out = self.dir / "absent.json"
        done = subprocess.run([sys.executable, str(WORKER), "--file", str(self.binary),
                               "--out", str(out)], capture_output=True, text=True, env=env)
        if done.returncode != 4:
            self.skipTest("ezdxf is installed outside the user site, so it cannot be hidden")
        self.assertIn("ezdxf is not installed", json.loads(out.read_text())["reason"])


if __name__ == "__main__":
    unittest.main()
