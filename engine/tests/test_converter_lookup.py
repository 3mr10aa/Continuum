"""One lookup for the DWG converter, and the setting that survives a launcher's own environment.

The Windows run failed a tool call with "dwg2dxf is not available" while the converter was on disk:
the step started the engine with an environment of its own and the variable that names the converter
never reached it. These tests hold the order of the lookup and the setting that closes that gap.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.config import settings  # noqa: E402
from continuum_mcp.converters import converter_path  # noqa: E402


class ConverterLookupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tool = Path(self.tmp.name) / "dwg2dxf"
        self.tool.write_text("#!/bin/sh\n", encoding="utf-8")
        self.tool.chmod(0o755)

    def test_the_environment_wins(self):
        with patch.dict(os.environ, {"DWG2DXF": str(self.tool)}):
            self.assertEqual(converter_path("dwg2dxf", "DWG2DXF"), str(self.tool))

    def test_the_setting_is_used_when_the_variable_is_missing(self):
        """The case that broke: a launcher starts the engine without the variable."""
        environment = {k: v for k, v in os.environ.items() if k != "DWG2DXF"}
        with patch.dict(os.environ, environment, clear=True), \
                patch.object(settings, "dwg2dxf_path", str(self.tool)), \
                patch("shutil.which", return_value=None):
            self.assertEqual(converter_path("dwg2dxf", "DWG2DXF"), str(self.tool))

    def test_a_setting_that_points_at_nothing_is_not_a_converter(self):
        environment = {k: v for k, v in os.environ.items() if k != "DWG2DXF"}
        with patch.dict(os.environ, environment, clear=True), \
                patch.object(settings, "dwg2dxf_path", str(Path(self.tmp.name) / "absent")), \
                patch("shutil.which", return_value=None):
            self.assertEqual(converter_path("dwg2dxf", "DWG2DXF"), "")

    def test_the_reader_that_refuses_uses_the_same_lookup(self):
        """The page route's own refusal is the same answer as the lookup, not a second one."""
        from continuum_mcp.drawing.dwg_route import DwgRouteError, _tool
        environment = {k: v for k, v in os.environ.items() if k != "DWG2DXF"}
        with patch.dict(os.environ, environment, clear=True), \
                patch.object(settings, "dwg2dxf_path", str(self.tool)), \
                patch("shutil.which", return_value=None):
            self.assertEqual(_tool("dwg2dxf", "DWG2DXF", "plan.dwg"), str(self.tool))
        with patch.dict(os.environ, environment, clear=True), \
                patch.object(settings, "dwg2dxf_path", ""), \
                patch("shutil.which", return_value=None):
            with self.assertRaises(DwgRouteError):
                _tool("dwg2dxf", "DWG2DXF", "plan.dwg")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
