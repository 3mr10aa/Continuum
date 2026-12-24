# SPDX-License-Identifier: GPL-3.0-or-later
"""Binary DXF without ezdxf: the envelope is decoded here, so the drawing still reads.

Two widths of group code are in the wild: one byte (255 escapes a two-byte code), and two
bytes little-endian, which is what the files this project actually receives carry. Reading
only the first width returned an empty first pair and stopped, so both are covered here.

This file was written against names the reader does not have and never ran: it imported
BINARY_SIG, _STR_CODES, _DBL_CODES, _INT16_CODES, _INT32_CODES, _INT64_CODES, binary_to_text,
read_dxf_with_ezdxf and _with_annotations, and none of them exist in dxf_reader.py - the
sentinel is BINARY_DXF_SENTINEL, the value types come from _binary_value_type, and the
conversion is binary_to_ascii. A test that cannot be collected is worse than a red one: it is
absent from the count, so nobody sees it. It now names what exists, and the encoding tables it
needs are written out here rather than imported, so the test cannot agree with the reader by
sharing its mistake.

The ezdxf merge that the old enrichment tests covered is not in this module: this reader
answers ASCII and binary DXF on its own, and a second reader is a separate boundary. Those
tests went with the API they described; the binary envelope they were written beside is what
this file keeps.
"""
from __future__ import annotations

import os
import struct
import tempfile
import unittest
from pathlib import Path

from continuum_mcp.programs.unified.dxf_reader import (
    BINARY_DXF_SENTINEL,
    binary_to_ascii,
    read_dxf,
)

EXAMPLE = Path(__file__).resolve().parents[2] / "autodesk/examples/sample_plan.dxf"
REAL = Path(os.environ.get("CONTINUUM_DXF_FIXTURES", "/downloads"))
MUSEUM = REAL / "museum-1-binary-457d2bd8.dxf"

#: The group codes in this drawing, and the width each one is written in. Written out here on
#: purpose: a test that imported the reader's own table would pass on a table with a mistake in
#: it. 0-9 are strings, 10-59 doubles, 60-79 16-bit integers, in every DXF that carries them.
STRING_CODES = {0, 1, 2, 3, 6, 8, 9}
DOUBLE_CODES = {10, 11, 20, 21, 30, 31, 41, 42, 43, 50}
INT16_CODES = {62, 66, 70}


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
    out = bytearray(BINARY_DXF_SENTINEL)
    for code, value in _pairs(path):
        if wide:
            out += code.to_bytes(2, "little")
        elif code >= 255:
            out += b"\xff" + code.to_bytes(2, "little")
        else:
            out.append(code)
        if code in STRING_CODES:
            out += value.encode("utf-8") + b"\x00"
        elif code in DOUBLE_CODES:
            out += struct.pack("<d", float(value))
        elif code in INT16_CODES:
            out += struct.pack("<h", int(float(value)))
        else:
            raise AssertionError(f"the test cannot encode group code {code}")
    return bytes(out)


class BinaryEnvelopeTests(unittest.TestCase):
    def test_the_sentinel_is_the_one_autocad_writes(self):
        # The file's first bytes are the whole test of "is this binary": AutoCAD writes
        # "AutoCAD Binary DXF\r\n\x1a\x00" and nothing else does.
        self.assertEqual(BINARY_DXF_SENTINEL, b"AutoCAD Binary DXF\r\n\x1a\x00")

    def test_both_group_code_widths_read_as_the_ascii_drawing(self):
        ascii_drawing = read_dxf(EXAMPLE)
        with tempfile.TemporaryDirectory() as tmp:
            for wide in (False, True):
                binary = Path(tmp) / f"plan_{'wide' if wide else 'narrow'}.dxf"
                binary.write_bytes(_envelope(EXAMPLE, wide))
                self.assertTrue(binary.read_bytes().startswith(BINARY_DXF_SENTINEL))
                drawing = read_dxf(binary)
                self.assertEqual(len(drawing["entities"]), len(ascii_drawing["entities"]),
                                 f"wide={wide}")

    def test_a_code_the_reader_cannot_size_stops_at_a_whole_pair(self):
        raw = BINARY_DXF_SENTINEL + b"\x00\x00SECTION\x00\x02\x00ENTITIES\x00\xff\xff\x00"
        text = binary_to_ascii(raw)
        self.assertTrue(text.startswith("0\nSECTION\n"))


@unittest.skipUnless(MUSEUM.is_file(), "the real binary drawing is not on this machine")
class RealBinaryDrawingTests(unittest.TestCase):
    def test_the_museum_drawing_reads_whole(self):
        drawing = read_dxf(MUSEUM)
        self.assertEqual(len(drawing["entities"]), 52077)
        self.assertEqual(drawing["unsupported"], {})
        self.assertEqual(drawing["insunits"], 6)


if __name__ == "__main__":
    unittest.main()
