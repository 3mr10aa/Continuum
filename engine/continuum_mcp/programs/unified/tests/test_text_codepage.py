# SPDX-License-Identifier: GPL-3.0-or-later
"""The decoder comes from the file, not from a guess about who drew it.

Every non-UTF-8 drawing used to be decoded as cp1256, on the note "older Arabic drawings".
26-3 declares ANSI_1252 and its Vietnamese "NGÀY THÁNG" came out as "NGہY THءNG" - Arabic
letters standing in for Vietnamese ones. A page of text in the wrong alphabet still reads as
text, so nothing on the drawing says it is wrong; the reader has to say it, and the way it says
it is by decoding with the codepage the file declares and naming the decoder it used.
"""
from __future__ import annotations

import os
import unittest
from pathlib import Path

from continuum_mcp.programs.unified.dxf_reader import (
    declared_codepage,
    decode_with_name,
)

REAL = Path(os.environ.get("CONTINUUM_DXF_FIXTURES", "/downloads"))
CANONICAL = REAL / "26-3-fb5024a9.dxf"


def _header(codepage: str) -> bytes:
    return (b"  0\r\nSECTION\r\n  2\r\nHEADER\r\n  9\r\n$DWGCODEPAGE\r\n  3\r\n"
            + codepage.encode("ascii") + b"\r\n  0\r\nENDSEC\r\n  0\r\nEOF\r\n")


class TheFileSaysHowItsTextIsEncoded(unittest.TestCase):
    def test_a_declared_western_codepage_reads_vietnamese_as_vietnamese(self):
        # These are 26-3's own bytes: 0xC0 and 0xC1 are A-grave and A-acute in cp1252, and the
        # Arabic letters they became in cp1256 are why this test exists.
        text, decoder = decode_with_name(b"NG\xc0Y TH\xc1NG\r\n")
        self.assertEqual(text.strip(), "NGÀY THÁNG")
        self.assertEqual(decoder, "cp1252")

    def test_a_file_that_declares_arabic_still_reads_arabic(self):
        arabic = "نص عربي"
        raw = _header("ANSI_1256") + arabic.encode("cp1256")
        self.assertEqual(declared_codepage(raw), "ANSI_1256")
        text, decoder = decode_with_name(raw)
        self.assertEqual(decoder, "cp1256")
        self.assertIn(arabic, text)

    def test_utf8_wins_over_any_declaration(self):
        text, decoder = decode_with_name("NGÀY THÁNG".encode("utf-8"))
        self.assertEqual((text, decoder), ("NGÀY THÁNG", "utf-8"))

    def test_a_file_with_no_declaration_uses_the_autocad_default_and_says_so(self):
        raw = b"  0\r\nSECTION\r\n  2\r\nHEADER\r\n  0\r\nENDSEC\r\n" + b"NG\xc0Y\r\n"
        self.assertIsNone(declared_codepage(raw))
        text, decoder = decode_with_name(raw)
        self.assertEqual(decoder, "cp1252")
        self.assertIn("NGÀY", text)

    @unittest.skipUnless(CANONICAL.is_file(), "the canonical 26-3 fixture is not on this machine")
    def test_the_real_drawing_has_no_arabic_letters_left_in_its_text(self):
        text, decoder = decode_with_name(CANONICAL.read_bytes())
        self.assertEqual(decoder, "cp1252")
        self.assertIn("NGÀY THÁNG", text)
        arabic = sorted({character for character in text if "\u0600" <= character <= "\u06ff"})
        self.assertEqual(arabic, [], f"Arabic letters where Vietnamese should be: {arabic}")


if __name__ == "__main__":
    unittest.main()
