"""What dwg.inspect reports, as the model and the log see it.

Two statuses that must never be collapsed into each other: a drawing whose content is inside
block definitions and none of it is placed, and a drawing nothing could read. Both are content
statements about the person's file; "no geometry" is neither of them.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
# The legacy drawing server imports its siblings by bare name, as it does when it runs as a
# script. Its own folder goes on the path so the module imports the same way it is shipped.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "continuum_mcp" / "drawing" / "legacy"))

import continuum_mcp.drawing.dwg_route as route
from continuum_mcp.drawing.legacy.server import _inspect_dwg


class InspectTests(unittest.TestCase):
    def test_blocks_only_is_its_own_status_with_its_own_sentence(self):
        record = {"path": "libre", "version": "AC1014", "version_name": "R14",
                  "elements": 803, "geometry_count": 803, "geometry": [], "attempts": [],
                  "blocks_only": True}
        with mock.patch.object(route, "read_dwg", return_value=record):
            result = _inspect_dwg("/tmp/site.dwg", {})
        self.assertEqual(result["status"], "blocks_only")
        self.assertEqual(result["route"], "libre")
        self.assertIn("inside blocks", result["message"])
        self.assertIn("803", result["message"])

    def test_a_read_that_works_is_ok_and_carries_the_route(self):
        record = {"path": "libre", "version": "AC1015", "version_name": "2000",
                  "elements": 120, "geometry_count": 120, "geometry": [{"type": "LINE"}],
                  "attempts": [{"route": "libre", "ok": True}]}
        with mock.patch.object(route, "read_dwg", return_value=record):
            result = _inspect_dwg("/tmp/site.dwg", {"include_entities": True})
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["route"], "libre")
        self.assertEqual(result["geometry_count"], 120)
        self.assertEqual(len(result["geometry"]), 1)

    def test_no_converter_refuses_with_the_one_shared_sentence(self):
        """On a machine with no converter, the tool result says which file it left unread."""
        # A named temporary file, written and closed before the reader sees it. NamedTemporaryFile
        # keeps the file open for as long as the block runs, and on Windows that is an exclusive
        # handle: the reader's own open() came back as PermissionError [Errno 13] and this test
        # could not run there at all (run 50822626216). The product is what it is meant to check.
        with tempfile.TemporaryDirectory() as tmpdir:
            victim = Path(tmpdir) / "no-converter.dwg"
            victim.write_bytes(b"AC1015" + b"\0" * 64)
            with mock.patch.dict("os.environ", {}, clear=False):
                import os
                os.environ.pop("DWG2DXF", None)
                with mock.patch("shutil.which", return_value=None):
                    result = _inspect_dwg(str(victim), {})
            self.assertEqual(result["status"], "refused")
            self.assertEqual(result["code"], "dwg_no_converter")
            self.assertIn(victim.name, result["message"])
            self.assertIn("was not read", result["message"])


if __name__ == "__main__":
    unittest.main()
