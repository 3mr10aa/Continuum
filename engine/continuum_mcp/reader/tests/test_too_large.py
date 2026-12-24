# SPDX-License-Identifier: GPL-3.0-or-later
"""A file too large to open is refused by name, with its own size - not killed by the machine.

14-, 19- and 20- of Amr's drawings are 9.6 to 13.6 MB of DWG and convert to 59 to 77 MB of DXF.
The process was gone inside the parse, before a single segment existed: no exception, no reason,
nothing a person could read. A refusal that says the file is too large, and how large, is the
difference between a reader that stopped and a program that died.
"""
from __future__ import annotations

import pytest

from continuum_mcp.reader import drawing as drawing_module
from continuum_mcp.reader.drawing import Refusal, open_drawing


def test_a_dxf_over_the_limit_is_refused_with_its_size(tmp_path, monkeypatch):
    path = tmp_path / "big.dxf"
    path.write_text("0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n")
    monkeypatch.setattr(drawing_module, "DXF_MAX_BYTES", 10)
    with pytest.raises(Refusal) as caught:
        open_drawing(str(path))
    assert caught.value.code == "dxf_too_large_to_read"
    message = str(caught.value)
    assert path.name in message
    assert "MB" in message and "streaming parser" in message


def test_a_dwg_over_the_limit_is_refused_before_it_is_converted(tmp_path, monkeypatch):
    """The conversion is not attempted: it is the DXF it writes that kills the process."""
    path = tmp_path / "big.dwg"
    path.write_bytes(b"AC1021" + b"\0" * 4096)
    monkeypatch.setattr(drawing_module, "DWG_MAX_BYTES", 1024)
    with pytest.raises(Refusal) as caught:
        open_drawing(str(path))
    assert caught.value.code == "dxf_too_large_to_read"
    assert "too large to open here" in str(caught.value)


@pytest.mark.needs_drawing("26-3")
def test_a_drawing_that_reads_is_nowhere_near_the_limit(drawing_path):
    """The guard must never touch a file that works: 26-3's DXF is 3.9 MB of a 40 MB limit."""
    assert drawing_path.stat().st_size < drawing_module.DXF_MAX_BYTES / 4
    model = open_drawing(str(drawing_path))
    assert model.prims
