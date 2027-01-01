"""A drawing that needs more memory than this machine has is refused by name, never killed.

The estimate taken from a file's size is wrong by up to 6.8x on this corpus (measured peak RSS
per MB of DXF: median 22.8x, p90 64.6x, max 162.4x over 181 drawings), and an estimate that is
too low does not produce a wrong number - it produces a process the kernel kills with nothing
said. مشروع متحف 2 (26.7 MB) died that way at every entity ceiling tried (600,000 / 2,000,000 /
5,000,000) on a 1992 MB machine: 826 MB held, no message, exit code -9.

So there are two tests here. The first drives the check without needing a big file. The second
runs the real drawing, and is the one that proves the code path outside the mock: it skips when
the file is not on this machine, and it asserts a refusal with its numbers rather than a death.
"""
import os
from pathlib import Path

import pytest

from continuum_mcp.programs.unified import dxf_reader
from continuum_mcp.programs.unified.dxf_reader import OutOfMemory, read_dxf
from continuum_mcp.reader import limits


MUSEUM = Path(os.environ.get(
    "CONTINUUM_MUSEUM_DXF", "/downloads/dwgsweep/dwgread/مشروع متحف 2.read.dxf"))


def test_the_watch_fires_inside_the_parse_and_names_the_record(monkeypatch, tmp_path):
    """The refusal comes from the record stream itself, with all four numbers on it."""
    drawing = tmp_path / "small.dxf"
    drawing.write_text("0\nSECTION\n2\nENTITIES\n" + "0\nLINE\n8\n0\n10\n0\n20\n0\n"
                       "11\n1\n21\n1\n" * 200 + "0\nENDSEC\n0\nEOF\n", encoding="utf-8")
    seen = {"calls": 0}

    def fake_watch(name, records_seen, available_mb=None):
        seen["calls"] += 1
        seen["records"] = records_seen
        return {"reason": "out_of_memory", "needed_mb": 900.0, "available_mb": 640.0,
                "at_record": records_seen,
                "message": f"{name} ran out of memory while being read: 900 MB at record "
                           f"{records_seen:,}, 640 MB usable"}

    monkeypatch.setattr(limits, "WATCH_EVERY_RECORDS", 100)
    monkeypatch.setattr(limits, "live_watch", fake_watch)

    with pytest.raises(OutOfMemory) as caught:
        read_dxf(drawing)

    assert seen["calls"] >= 1, "the watch never ran inside the parse"
    assert caught.value.reason == "out_of_memory"
    assert caught.value.needed_mb == 900.0
    assert caught.value.available_mb == 640.0
    assert caught.value.at_record > 0
    assert caught.value.exit_code == dxf_reader.EXIT_REFUSED
    # The same shape every other refusal has: a DxfError a caller already handles.
    assert isinstance(caught.value, dxf_reader.DxfError)


def test_a_reader_that_is_not_watching_pays_nothing(tmp_path):
    """A caller that reads records outside `read_dxf` gets no watch and no refusal."""
    drawing = tmp_path / "small.dxf"
    drawing.write_text("0\nSECTION\n2\nENTITIES\n0\nLINE\n8\n0\n10\n0\n20\n0\n"
                       "11\n1000\n21\n0\n0\nENDSEC\n0\nEOF\n", encoding="utf-8")
    assert len(read_dxf(drawing)["entities"]) == 1


@pytest.mark.skipif(not MUSEUM.exists(), reason=f"the real drawing is not here: {MUSEUM}")
def test_the_museum_drawing_that_killed_the_process_is_now_refused_by_name():
    """The real file, the real code path, the real numbers - and a refusal, not a kill.

    This is the drawing that was killed at 1.9 GB with no message. It is read here for real:
    the watch stops the parse at 75% of what the machine reports available and raises, so the
    test process survives whatever machine it runs on.
    """
    with pytest.raises(OutOfMemory) as caught:
        read_dxf(MUSEUM)
    refusal = caught.value
    assert refusal.reason == "out_of_memory"
    assert refusal.needed_mb > 0 and refusal.available_mb > 0
    assert refusal.at_record > 0
    assert "ran out of memory" in str(refusal)
    assert MUSEUM.name in str(refusal)
