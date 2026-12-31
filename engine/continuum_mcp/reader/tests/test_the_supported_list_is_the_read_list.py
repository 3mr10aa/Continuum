# SPDX-License-Identifier: GPL-3.0-or-later
"""The list of formats this reader says it reads is the list of formats it reads.

`SUPPORTED_SUFFIXES` carried `.rvt`, `.png`, `.jpg`, `.jpeg`, `.tif`, `.tiff` and `.bmp`, and
every one of those refuses when it is opened: a picture is pixels and a Revit model's geometry is
not published. So the exported answer to "can this reader open a .png?" was yes, and the answer
when you tried was no. A caller cannot tell which list to believe, and the one it was given was
the wrong one.

What has to hold now:
  * every suffix on the supported list is opened without being told it is not a drawing format;
  * every suffix on the refused list refuses with the code that names its reason, and never with
    `unsupported_format` - a format the reader recognises is not an unknown one;
  * and no suffix is on both.
"""
from __future__ import annotations

import pytest

from continuum_mcp.reader import drawing
from continuum_mcp.reader.drawing import REFUSED_SUFFIXES, Refusal, SUPPORTED_SUFFIXES, open_drawing

NOT_A_FORMAT = "unsupported_format"


def test_no_suffix_is_both_supported_and_refused():
    assert set(SUPPORTED_SUFFIXES) & set(REFUSED_SUFFIXES) == set()


@pytest.mark.parametrize("suffix", SUPPORTED_SUFFIXES)
def test_a_supported_suffix_is_not_told_it_is_the_wrong_format(tmp_path, suffix):
    path = tmp_path / f"empty{suffix}"
    path.write_bytes(b"0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n")
    try:
        open_drawing(str(path))
    except Refusal as refusal:
        assert refusal.code != NOT_A_FORMAT, (
            f"{suffix} is on SUPPORTED_SUFFIXES and the reader says it is not a drawing format")
        assert refusal.code != "raster_needs_vector", suffix


@pytest.mark.parametrize("suffix,code", sorted(REFUSED_SUFFIXES.items()))
def test_a_refused_suffix_refuses_with_its_own_reason(tmp_path, suffix, code):
    path = tmp_path / f"empty{suffix}"
    path.write_bytes(b"\x89PNG\r\n\x1a\n" if suffix in (".png", ".bmp", ".jpg", ".jpeg")
                     else b"AC1021" + b"\0" * 512)
    with pytest.raises(Refusal) as caught:
        open_drawing(str(path))
    assert caught.value.code == code, (suffix, caught.value.code, str(caught.value)[:200])


def test_an_unknown_suffix_names_both_lists(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("not a drawing")
    with pytest.raises(Refusal) as caught:
        open_drawing(str(path))
    assert caught.value.code == NOT_A_FORMAT
    message = str(caught.value)
    assert ".dxf" in message
    assert ".png" in message, "the formats it refuses are named too, so the list is not a half-list"
    assert ".png" not in str(drawing.SUPPORTED_SUFFIXES)
