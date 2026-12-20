# SPDX-License-Identifier: GPL-3.0-or-later
"""The pure DXF reader's answers, pinned byte for byte.

The rule this file enforces is the owner's: adding a second reader must not change one
character of what the first one says about an ASCII drawing. Not "the same number of
entities" - the same JSON, hashed.

The four hashes below were taken from the reader **before** the ezdxf boundary was
added (`git show HEAD:.../dxf_reader.py`), on the repository's own ASCII fixtures. If
one of them moves, this test fails and names the file: either the change was intended
and the hash is re-recorded on purpose, or an ASCII drawing just changed answer without
anyone deciding that.
"""
from __future__ import annotations

import hashlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))  # engine/

from continuum_mcp.programs.unified.dxf_reader import read_dxf

REPO = Path(__file__).resolve().parents[5]  # the repository root

#: file -> sha256 of `json.dumps(record, sort_keys=True, default=str)` measured on the
#: pre-ezdxf reader, 2026-12-21.
GOLDEN = {
    "engine/continuum_mcp/programs/unified/tests/fixtures/ezdxf_block_r2000.dxf":
        "caa2b2bbe4629db23bc979fc9ccfcb459c73beee903844f433940541862f19eb",
    "engine/continuum_mcp/programs/unified/tests/fixtures/ezdxf_entities_r2018.dxf":
        "c7dd44bf55377b940bfbb1be5ea2e5ff85de7e62878b9e4ce18804f5e32d08c8",
    "engine/continuum_mcp/programs/autodesk/examples/sample_plan.dxf":
        "e71acbe2c3fe3cc1abe464f38bf1659f801da5163dffc069a56ff4b625cbb00b",
    "engine/continuum_mcp/programs/autodesk/examples/demo_output/roundtrip.dxf":
        "cb96860d30c242e7da58fccf780fcab1a652c2a343f53e4c699d3d8c22cfcb17",
}


def _digest(record: dict) -> str:
    return hashlib.sha256(json.dumps(record, sort_keys=True, default=str).encode()).hexdigest()


class ThePureReaderIsUnchanged(unittest.TestCase):
    def test_each_ascii_fixture_still_answers_byte_for_byte(self):
        for relative, expected in GOLDEN.items():
            path = REPO / relative
            with self.subTest(file=relative):
                self.assertTrue(path.is_file(), f"fixture is missing: {relative}")
                self.assertEqual(_digest(read_dxf(path)), expected,
                                 f"{path.name} changed answer; the pure reader must not")

    def test_the_pure_reader_is_still_the_one_that_answers_ascii(self):
        path = REPO / "engine/continuum_mcp/programs/autodesk/examples/sample_plan.dxf"
        record = read_dxf(path)
        self.assertNotIn("reader", record, "an ASCII drawing must not be answered by ezdxf")
        self.assertEqual(record["records_source"], "the file itself")


if __name__ == "__main__":
    unittest.main()
