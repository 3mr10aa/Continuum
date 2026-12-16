"""The unknown elements, and the names a person gives them.

The rule being held here: an element the reader cannot name comes back as unknown
rather than disappearing, and a definition given once applies to every later drawing
with the same key, in any file, and outranks the reader's own guess.
"""
import json, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp import definitions
from continuum_mcp.core_geometry import read_drawing, unknown_elements

SAMPLE = Path(__file__).resolve().parents[1] / "continuum_mcp" / "programs" / "autodesk" / "examples" / "sample_plan.dxf"


class UnknownTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "definitions.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_dimension_layer_comes_back_as_unknown(self):
        ents = [
            {"type": "LINE", "layer": "A-WALL", "pts": [[0, 0], [1000, 0]]},
            {"type": "LINE", "layer": "A-WALL", "pts": [[0, 200], [1000, 200]]},
            {"type": "INSERT", "layer": "A-DOOR", "name": "DOOR", "pts": [[500, 0]]},
            {"type": "DIMENSION", "layer": "A-ANNO-DIMS", "pts": [[0, -300], [1000, -300]]},
            {"type": "TEXT", "layer": "A-ANNO-TEXT", "pts": [[0, 900]]},
        ]
        rows = unknown_elements(ents)
        keys = {r["key"]: r["count"] for r in rows}
        self.assertIn("A-ANNO-DIMS|DIMENSION", keys)
        self.assertIn("A-ANNO-TEXT|TEXT", keys)
        # The wall and the door are the reader's own, so they are not unknown.
        self.assertNotIn("A-WALL|LINE", keys)
        self.assertNotIn("A-DOOR|INSERT|DOOR", keys)

    def test_a_definition_names_every_instance_of_its_key(self):
        ents = [{"type": "DIMENSION", "layer": "A-ANNO-DIMS", "pts": [[0, 0], [10, 0]]}]
        rows = definitions.apply(unknown_elements(ents), path=self.path)
        self.assertFalse(rows[0]["defined"])
        definitions.define(rows[0]["key"], "بُعد أفقي", "dimension", path=self.path)
        named = definitions.apply(rows, path=self.path)
        self.assertTrue(named[0]["defined"])
        self.assertEqual(named[0]["term"], "بُعد أفقي")
        self.assertEqual(named[0]["kind_ar"], "بُعد")

    def test_a_definition_survives_a_second_reading(self):
        ents = [{"type": "HATCH", "layer": "A-HATCH", "pts": [[0, 0], [10, 0], [10, 10]]}]
        definitions.define("A-HATCH|HATCH", "تهشير خرسانة", "hatch", path=self.path)
        # A different drawing, the same key.
        other = [{"type": "HATCH", "layer": "A-HATCH", "pts": [[5, 5], [9, 5], [9, 9]]}]
        named = definitions.apply(unknown_elements(other), path=self.path)
        self.assertEqual(named[0]["term"], "تهشير خرسانة")

    def test_a_definition_needs_a_key_and_a_name(self):
        with self.assertRaises(ValueError):
            definitions.define("", "x", "other", path=self.path)
        with self.assertRaises(ValueError):
            definitions.define("a|b", "  ", "other", path=self.path)
        with self.assertRaises(ValueError):
            definitions.define("a|b", "x", "not_a_kind", path=self.path)

    def test_the_sample_plan_answers_with_its_unknowns(self):
        # The sample carries only walls, openings and columns, so nothing is unknown;
        # what matters is that the key exists and is a list, not that it is full.
        out = read_drawing(str(SAMPLE))
        self.assertIn("unknown", out)
        self.assertIsInstance(out["unknown"], list)


if __name__ == "__main__":
    unittest.main()
