"""The plan-to-solid route, and the refusals around a kernel that is not installed.

The kernel itself is an external program, so most of what can be tested without it is
the boundary: the script that is sent, the refusal that names a missing binary, and the
OBJ reader. One test runs the real kernel and skips when it is not on this machine.
"""
import json, os, shutil, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.solid import SolidRefused, _read_obj, _script, extrude


class ScriptTests(unittest.TestCase):
    def test_the_unit_is_always_written(self):
        # The kernel defaults to metres. Our models are millimetres, and a silent
        # thousand-fold error is the worst failure this file could have.
        self.assertTrue(_script([[0, 0], [1, 0], [1, 1]], [], 0, 100).startswith('units("mm")'))

    def test_holes_reach_the_script(self):
        s = _script([[0, 0], [10, 0], [10, 10]], [[[2, 2], [4, 2], [4, 4]]], 0, 100)
        self.assertIn("holes=[[(2.0000,2.0000),(4.0000,2.0000),(4.0000,4.0000)]]", s)

    def test_obj_faces_become_zero_based_polygons(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.obj"
            p.write_text("v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1 2 3 4\n")
            mesh = _read_obj(p)
        self.assertEqual(mesh["faces"], [[0, 1, 2, 3]])
        self.assertEqual(mesh["vertices"][1], [1.0, 0.0, 0.0])


class RefusalTests(unittest.TestCase):
    def test_a_missing_kernel_is_named(self):
        old = os.environ.pop("CONTINUUM_SCULTA", None)
        try:
            os.environ["CONTINUUM_SCULTA"] = "/no/such/sculta"
            with self.assertRaises(SolidRefused) as caught:
                extrude([[0, 0], [1, 0], [1, 1]], None, 0, 10)
            self.assertEqual(caught.exception.code, "sculta_missing")
            self.assertIn("/no/such/sculta", caught.exception.message)
        finally:
            os.environ.pop("CONTINUUM_SCULTA", None)
            if old is not None:
                os.environ["CONTINUUM_SCULTA"] = old

    def test_a_polygon_with_two_points_is_refused(self):
        with self.assertRaises(SolidRefused) as caught:
            extrude([[0, 0], [1, 1]], None, 0, 10)
        self.assertEqual(caught.exception.code, "bad_polygon")

    def test_a_top_below_the_bottom_is_refused(self):
        with self.assertRaises(SolidRefused) as caught:
            extrude([[0, 0], [1, 0], [1, 1]], None, 100, 10)
        self.assertEqual(caught.exception.code, "bad_height")


def _kernel():
    named = os.environ.get("CONTINUUM_SCULTA", "")
    return named if named and Path(named).exists() else shutil.which("sculta")


@unittest.skipUnless(_kernel(), "the geometry kernel is not installed here")
class LiveKernelTests(unittest.TestCase):
    def test_a_floor_with_a_stair_hole(self):
        r = extrude([[0, 0], [12000, 0], [12000, 8000], [0, 8000]],
                    [[[4200, 3000], [7800, 3000], [7800, 5000], [4200, 5000]]], 0, 3000)
        self.assertTrue(r["ok"])
        self.assertTrue(r["part"]["watertight"])
        self.assertEqual(r["part"]["genus"], 1, "a slab with a hole through it")
        self.assertAlmostEqual(r["part"]["volume_mm3"], 12000 * 8000 * 3000 - 3600 * 2000 * 3000, delta=1)
        self.assertGreater(len(r["mesh"]["faces"]), 0)
        self.assertIn("wall_min", r["features"])


if __name__ == "__main__":
    unittest.main()
