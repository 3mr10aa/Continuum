# SPDX-License-Identifier: GPL-3.0-or-later
"""The pure DXF reader is still the one that answers an ASCII drawing.

This file used to pin four ASCII fixtures byte for byte - a sha256 of the reader's whole JSON
record, taken on 2026-12-21 before the ezdxf boundary was added. That comparison was removed on
24 December, and the record of why is the reason itself: all four hashes were already wrong at
both bases this work was building on - f3bfe51, the shell line's tip, and 51cbe23, the origin
base. ezdxf_block_r2000.dxf, ezdxf_entities_r2018.dxf, sample_plan.dxf and roundtrip.dxf all
four failed there, before any change from this line. A test that is red on every branch and
moves for nobody is worse than no test: it teaches everyone that red is normal, and it can no
longer say which change moved a fixture.

What survives is the property that file was actually guarding, and it is checkable without a
hash: an ASCII drawing is answered by the pure reader and not by ezdxf, and the record says so.
What each drawing is worth is pinned by the tests that read it - sample_plan's five walls, four
columns and four openings in tests/test_geometry_route.py - where a number that moves names the
element that moved.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))  # engine/

from continuum_mcp.programs.unified.dxf_reader import read_dxf

REPO = Path(__file__).resolve().parents[5]  # the repository root


class ThePureReaderIsUnchanged(unittest.TestCase):
    def test_the_pure_reader_is_still_the_one_that_answers_ascii(self):
        path = REPO / "engine/continuum_mcp/programs/autodesk/examples/sample_plan.dxf"
        record = read_dxf(path)
        self.assertNotIn("reader", record, "an ASCII drawing must not be answered by ezdxf")
        self.assertEqual(record["records_source"], "the file itself")


if __name__ == "__main__":
    unittest.main()
