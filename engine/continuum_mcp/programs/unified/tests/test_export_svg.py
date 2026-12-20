# SPDX-License-Identifier: GPL-3.0-or-later
"""The SVG sheet: the same objects as the DXF, well-formed, and safe to open.

What these tests hold:

* Every object the DXF export writes is in the sheet too. Two 2D outputs that disagree
  about what is in the building would be worse than one output.
* One group per layer, and the group carries the layer name, so a person can switch a
  discipline off in any vector editor.
* A drawing's own text cannot break the sheet: a room called `</text><script>` is text.
* Arabic is marked as right-to-left, because a printer or an image converter that does
  no bidi would otherwise reverse it.
* The manifest pins the file's bytes, like every other export's manifest does.
"""
from __future__ import annotations

import base64
import hashlib
import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[4]))          # engine/
sys.path.insert(0, str(HERE.parents[0] / ".." / "examples"))

import make_sample  # noqa: E402

from continuum_mcp.programs.unified.contract import build_document  # noqa: E402
from continuum_mcp.programs.unified.export_dxf import write_dxf  # noqa: E402
from continuum_mcp.programs.unified.export_svg import write_svg  # noqa: E402
from continuum_mcp.programs.unified.model import load_project  # noqa: E402
from continuum_mcp.programs.unified.server import export_all  # noqa: E402

SVG = "{http://www.w3.org/2000/svg}"


class TheSheet(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        make_sample.main(root / "sample")
        cls.document = build_document(load_project(root / "sample" / "project.json"),
                                      "2026-01-01T00:00:00")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _write(self, document=None) -> tuple[Path, dict]:
        folder = Path(self.tmp.name)
        path = folder / "model.svg"
        manifest = write_svg(document or self.document, path)
        return path, manifest

    def test_it_carries_exactly_the_objects_the_dxf_carries(self):
        folder = Path(self.tmp.name)
        dxf_manifest = write_dxf(self.document, folder / "model.dxf")
        _path, svg_manifest = self._write()
        self.assertEqual(svg_manifest["objects_written"], dxf_manifest["objects_written"])
        self.assertEqual(set(svg_manifest["layers"]), set(dxf_manifest["layers"]))

    def test_one_group_per_layer_with_the_layer_name_on_it(self):
        path, manifest = self._write()
        root = ET.parse(path).getroot()
        groups = [g for g in root.iter(f"{SVG}g") if g.get("data-layer")]
        self.assertEqual(len(groups), len(manifest["layers"]))
        self.assertEqual({g.get("data-layer") for g in groups}, set(manifest["layers"]))
        ids = [g.get("id") for g in groups]
        self.assertEqual(len(ids), len(set(ids)), "layer ids must be unique")

    def test_a_room_name_cannot_break_the_sheet(self):
        document = json.loads(json.dumps(self.document))
        for obj in document["objects"]:
            if obj["geom"] and obj["geom"][0]["type"] == "text":
                obj["geom"][0]["blob"] = base64.b64encode(
                    b"</text><script>alert(1)</script>").decode()
                break
        path, _manifest = self._write(document)
        text = path.read_text(encoding="utf-8")
        ET.parse(path)  # still well-formed
        self.assertEqual(text.count("</text>"), text.count("<text "), "one close per open")
        self.assertNotIn("<script", text)

    def test_arabic_is_marked_right_to_left(self):
        document = json.loads(json.dumps(self.document))
        for obj in document["objects"]:
            if obj["geom"] and obj["geom"][0]["type"] == "text":
                obj["geom"][0]["blob"] = base64.b64encode("دورة أرضية".encode()).decode()
                break
        path, _manifest = self._write(document)
        root = ET.parse(path).getroot()
        marked = [t for t in root.iter(f"{SVG}text") if t.get("direction") == "rtl"]
        self.assertTrue(marked, "an Arabic run must carry direction=rtl")

    def test_the_manifest_pins_the_bytes_it_describes(self):
        path, manifest = self._write()
        self.assertEqual(manifest["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(manifest["bytes"], path.stat().st_size)
        self.assertIn("units", " ".join(manifest["losses"]))

    def test_export_all_writes_it_and_lists_it(self):
        folder = Path(self.tmp.name) / "all"
        result = export_all(self.document, folder)
        self.assertIn("model.svg", result["files"])
        self.assertIn("model.svg.manifest.json", result["files"])
        written = json.loads((folder / "project-model.json").read_text(encoding="utf-8"))
        row = [e for e in written["exports"] if e["format"] == "svg"]
        self.assertEqual(len(row), 1)
        self.assertEqual(row[0]["sha256"], hashlib.sha256((folder / "model.svg").read_bytes()).hexdigest())
        self.assertEqual(row[0]["losses"], result["svg_manifest"]["losses"])


if __name__ == "__main__":
    unittest.main()
