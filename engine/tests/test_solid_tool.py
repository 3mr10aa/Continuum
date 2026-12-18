"""The geometry kernel through the tool surface, not through the HTTP route.

The route the interface uses and the tool an agent loop uses have to reach the same
kernel by the same path: one call, one refusal, one report. These tests call the tool
the way a client does - through the registry - and check that a plan ring comes back as
a solid with its opening cut out, and that a refusal is named rather than empty.

The kernel is a separate program this build ships for Windows. Where it is not on the
machine, the two tests that need it skip and the refusal test still runs, because a
missing kernel is exactly the state a client must see named.
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp import solid
from continuum_mcp.server import create_mcp_server

RING = [[0, 0], [6000, 0], [6000, 8000], [0, 8000]]
OPENING = [[2000, 3000], [2900, 3000], [2900, 3900], [2000, 3900]]


def tool(name="solid_extrude"):
    return create_mcp_server()._tool_manager.get_tool(name)


class OnTheSurface(unittest.TestCase):
    def test_the_tool_is_offered(self):
        names = {t.name for t in create_mcp_server()._tool_manager.list_tools()}
        self.assertIn("solid_extrude", names)

    def test_a_missing_kernel_is_named_not_empty(self):
        with mock.patch.dict(os.environ, {"CONTINUUM_SCULTA": "/nonexistent/sculta"}):
            with self.assertRaises(ValueError) as caught:
                tool().fn(points=RING, z0=0, z1=3200)
        self.assertIn("sculta_missing", str(caught.exception))

    def test_a_bad_ring_is_named(self):
        with self.assertRaises(ValueError) as caught:
            tool().fn(points=[[0, 0], [1, 1]], z0=0, z1=100)
        self.assertIn("bad_polygon", str(caught.exception))


class APlanBecomesASolid(unittest.TestCase):
    def setUp(self):
        try:
            solid.binary()
        except solid.SolidRefused:
            self.skipTest("the geometry kernel is not installed here")

    def test_the_opening_is_cut_out(self):
        report = json.loads(tool().fn(points=RING, holes=[OPENING], z0=0, z1=3200))
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["units"], "mm")
        mesh = report["mesh"]
        self.assertGreater(len(mesh["vertices"]), 8)  # a plain box has 8; the opening adds its corners
        corners = {(round(v[0]), round(v[1])) for v in mesh["vertices"]}
        for corner in ((2000, 3000), (2900, 3900)):
            self.assertIn(corner, corners, "the opening was not cut into the solid")
        self.assertEqual(report["lint"], [])
        self.assertIn("wall_min", report["features"])

    def test_the_same_ring_without_the_opening_is_a_box(self):
        report = json.loads(tool().fn(points=RING, z0=0, z1=3200))
        corners = {(round(v[0]), round(v[1])) for v in report["mesh"]["vertices"]}
        self.assertNotIn((2000, 3000), corners)


if __name__ == "__main__":
    unittest.main()
