"""One definition of "recognised", not two copies of it.

`core_geometry.py` mirrored the Autodesk reader's layer and block patterns with a note saying a
copy keeps "unknown" from drifting with the program's internals. A copy is exactly how the two
definitions drift: edit one and the Core page and the MCP tools disagree about what a wall is.
These assertions are identity, not equality - a second `re.compile` with the same source is
still a second definition, and it fails here.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp import core_geometry
from continuum_mcp.programs.autodesk.tools import model


class SharedRecognitionTests(unittest.TestCase):
    def test_the_core_reads_the_programs_patterns(self):
        for name in ("WALL_LAYER", "COL_LAYER", "DOOR_BLK", "WIN_BLK"):
            self.assertIs(getattr(core_geometry, name), getattr(model, name),
                          f"{name} is a second definition in core_geometry")

    def test_an_entity_the_reader_recognises_is_not_unknown_to_the_core(self):
        entities = [{"type": "LINE", "layer": "A-WALL", "pts": [[0, 0], [1000, 0]]},
                    {"type": "LINE", "layer": "S-COLS", "pts": [[0, 0], [200, 200]]},
                    {"type": "LINE", "layer": "TEXT-NOTES", "pts": [[0, 0], [10, 10]]}]
        unknown = core_geometry.unknown_elements(entities)
        self.assertTrue(unknown, "the entity on no recognised layer is not reported")
        self.assertTrue(all(row["layer"] == "TEXT-NOTES" for row in unknown),
                        f"a recognised layer was reported as unknown: {unknown}")


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
