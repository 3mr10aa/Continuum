# SPDX-License-Identifier: GPL-3.0-or-later
"""Binary DXF without ezdxf: the envelope is decoded here, so the drawing still reads.

Two widths of group code are in the wild: one byte (255 escapes a two-byte code), and two
bytes little-endian, which is what the files this project actually receives carry. Reading
only the first width returned an empty first pair and stopped, so both are covered here,
and the real drawings are read when they are on the machine.
"""
from __future__ import annotations

import os
import struct
import tempfile
import unittest
from pathlib import Path

from continuum_mcp.programs.unified.dxf_reader import (
    BINARY_SIG,
    _DBL_CODES,
    _INT16_CODES,
    _INT32_CODES,
    _INT64_CODES,
    _STR_CODES,
    binary_to_text,
    read_dxf,
)

EXAMPLE = Path(__file__).resolve().parents[2] / "autodesk/examples/sample_plan.dxf"
REAL = Path(os.environ.get("CONTINUUM_DXF_FIXTURES", "/downloads"))
MUSEUM = REAL / "museum-1-binary-457d2bd8.dxf"
SEVEN = REAL / "t_binary-7-entities-aaa6398f.dxf"


def _pairs(path: Path):
    lines = path.read_text(errors="replace").split("\n")
    out, i = [], 0
    while i + 1 < len(lines):
        code = lines[i].strip()
        if code.lstrip("-").isdigit():
            out.append((int(code), lines[i + 1].strip()))
            i += 2
        else:
            i += 1
    return out


def _envelope(path: Path, wide: bool) -> bytes:
    """An ASCII drawing in a binary envelope, written with one- or two-byte group codes."""
    out = bytearray(BINARY_SIG)
    for code, value in _pairs(path):
        if wide:
            out += code.to_bytes(2, "little")
        elif code >= 255:
            out += b"\xff" + code.to_bytes(2, "little")
        else:
            out.append(code)
        if code in _STR_CODES:
            out += value.encode("utf-8") + b"\x00"
        elif code in _DBL_CODES:
            out += struct.pack("<d", float(value))
        elif code in _INT16_CODES:
            out += struct.pack("<h", int(float(value)))
        elif code in _INT32_CODES:
            out += struct.pack("<i", int(float(value)))
        elif code in _INT64_CODES:
            out += struct.pack("<q", int(float(value)))
        elif 290 <= code <= 299:
            out.append(int(float(value)))
        else:
            raise AssertionError(f"the test cannot encode group code {code}")
    return bytes(out)


class BinaryEnvelopeTests(unittest.TestCase):
    def test_both_group_code_widths_read_as_the_ascii_drawing(self):
        ascii_drawing = read_dxf(EXAMPLE)
        with tempfile.TemporaryDirectory() as tmp:
            for wide in (False, True):
                binary = Path(tmp) / f"plan_{'wide' if wide else 'narrow'}.dxf"
                binary.write_bytes(_envelope(EXAMPLE, wide))
                self.assertTrue(binary.read_bytes().startswith(BINARY_SIG))
                drawing = read_dxf(binary)
                self.assertEqual(len(drawing["entities"]), len(ascii_drawing["entities"]),
                                 f"wide={wide}")

    def test_a_code_the_reader_cannot_size_stops_at_a_whole_pair(self):
        raw = BINARY_SIG + b"\x00\x00SECTION\x00\x02\x00ENTITIES\x00\xff\xff\x00"
        text = binary_to_text(raw)
        self.assertTrue(text.startswith("0\nSECTION\n"))


class EnrichmentTests(unittest.TestCase):
    """ezdxf after the pure reader: it may add, it may never take away.

    Run with no ezdxf installed, by standing a fake in its place: the merge is what is under
    test here, not the second reader.
    """


    def test_annotations_are_added_and_no_entity_is_taken_away(self):
        from continuum_mcp.programs.unified import dxf_reader as R
        pure = R.read_dxf(EXAMPLE)
        fake = {"annotations": [{"type": "dimension", "measurement": 5000.0},
                                {"type": "hatch", "area": 20.0}], "reader": "ezdxf"}
        original = R.read_dxf_with_ezdxf
        R.read_dxf_with_ezdxf = lambda path, unitless_mm=1.0: fake
        try:
            merged = R._with_annotations(EXAMPLE, dict(pure), 1.0)
        finally:
            R.read_dxf_with_ezdxf = original
        self.assertEqual(len(merged["entities"]), len(pure["entities"]))
        self.assertEqual(len(merged["annotations"]), 2)
        self.assertEqual(merged["annotations_reader"], "ezdxf")

    def test_a_second_reader_that_fails_leaves_the_pure_answer_standing(self):
        from continuum_mcp.programs.unified import dxf_reader as R
        pure = R.read_dxf(EXAMPLE)
        def boom(path, unitless_mm=1.0):
            raise R.ReaderFailed("ezdxf exited 9")
        original = R.read_dxf_with_ezdxf
        R.read_dxf_with_ezdxf = boom
        try:
            merged = R._with_annotations(EXAMPLE, dict(pure), 1.0)
        finally:
            R.read_dxf_with_ezdxf = original
        self.assertEqual(len(merged["entities"]), len(pure["entities"]))
        self.assertEqual(merged.get("annotations"), pure.get("annotations"))
        self.assertNotIn("annotations_reader", merged)


@unittest.skipUnless(MUSEUM.is_file() and SEVEN.is_file(),
                     "the real binary drawings are not on this machine")
class RealBinaryDrawingTests(unittest.TestCase):
    def test_the_museum_drawing_reads_whole(self):
        drawing = read_dxf(MUSEUM)
        self.assertEqual(len(drawing["entities"]), 52077)
        self.assertEqual(drawing["unsupported"], {})
        self.assertEqual(drawing["insunits"], 6)

    def test_the_seven_entity_fixture_reads_whole(self):
        drawing = read_dxf(SEVEN)
        # Five building elements, and the three that describe them kept as annotations.
        self.assertEqual(sorted(e["type"] for e in drawing["entities"]),
                         ["insert", "line", "line", "poly", "text"])
        self.assertEqual(sorted(a["type"] for a in drawing["annotations"]),
                         ["dimension", "hatch", "leader"])
        self.assertEqual(drawing["unsupported"], {})


if __name__ == "__main__":
    unittest.main()
