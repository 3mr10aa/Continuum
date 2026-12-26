"""Two suffixes that were refused for the wrong reason.

`.dwt` is a DWG template - the same binary, the same converter - and it was refused as "not a
format this build reads" while 9 of them sat in the user's folder. `.rfa` is a Revit family,
locked exactly the way a Revit model is, and a bare "not a format" tells the reader the format
is unknown when it is known and unpublished.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp.reader import open_drawing  # noqa: E402
from continuum_mcp.reader.drawing import DWG_SUFFIXES, SUPPORTED_SUFFIXES  # noqa: E402


def test_a_dwg_template_is_read_as_a_dwg():
    assert ".dwt" in SUPPORTED_SUFFIXES
    assert ".dwt" in DWG_SUFFIXES
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "template.dwt"
        path.write_bytes(b"not a real dwg")
        # It reaches the DWG path and is refused there by the converter, not by the suffix.
        with pytest.raises(Exception) as caught:
            open_drawing(path)
        said = str(caught.value)
        assert "is not a drawing format this build reads" not in said
        assert "DWG" in said


def test_a_revit_family_says_it_is_a_revit_family():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "family.rfa"
        path.write_bytes(b"Revit family-ish bytes" * 10)
        with pytest.raises(Exception) as caught:
            open_drawing(path)
        said = str(caught.value)
        assert "Revit family" in said
        assert "not published" in said
        assert "is not a drawing format this build reads" not in said
