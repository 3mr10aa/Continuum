# SPDX-License-Identifier: GPL-3.0-or-later
"""The paper per frame: a file with two sheets gives two papers, and no frame gives a reason."""
from __future__ import annotations

from pathlib import Path

from continuum_mcp.reader.drawing import Drawing
from continuum_mcp.reader.identity import sheets


def _frame(x0: float, y0: float, w: float = 82000.0, h: float = 71000.0, pid: str = "F1") -> dict:
    return {"id": pid, "type": "poly", "closed": True, "layer": "BORDER",
            "pts": [[x0, y0], [x0 + w, y0], [x0 + w, y0 + h], [x0, y0 + h]]}


def _text(text: str, at: tuple) -> dict:
    return {"type": "text", "text": text, "layer": "BORDER", "insertion_pt": list(at),
            "pts": [list(at)], "height": 182.3}


def _drawing(prims: list) -> Drawing:
    return Drawing(Path("sheet.dwg"), prims, {"BORDER": {"role": "frame"}, "WALL": {"role": "wall"}},
                   {}, [])


def test_two_frames_are_two_sheets_each_with_its_own_scale():
    drawing = _drawing([
        _frame(0.0, 0.0, pid="F1"), _text("1:100", (1000.0, 1000.0)),
        _frame(100000.0, 0.0, pid="F2"), _text("1:200", (101000.0, 1000.0)),
        {"type": "line", "layer": "WALL", "pts": [[500.0, 500.0], [40000.0, 500.0]]},
        {"type": "line", "layer": "WALL", "pts": [[100500.0, 500.0], [140000.0, 500.0]]},
    ])
    read = sheets(drawing)
    assert read["count"] == 2, read
    first, second = read["sheets"]
    assert (first["frame"], first["scale"], second["frame"], second["scale"]) == \
        ("F1", "1:100", "F2", "1:200")
    assert (first["paper_width_mm"], first["paper_height_mm"]) == (710.0, 820.0), first
    assert (second["paper_width_mm"], second["paper_height_mm"]) == (355.0, 410.0), second


def test_a_frame_with_no_scale_inside_it_says_so_and_inherits_nothing():
    drawing = _drawing([_frame(0.0, 0.0, pid="F1"),
                        {"type": "line", "layer": "WALL", "pts": [[500.0, 500.0], [4000.0, 500.0]]}])
    read = sheets(drawing)
    assert read["count"] == 1
    assert read["sheets"][0]["scale"] is None
    assert "no scale is written inside this frame" in read["sheets"][0]["scale_reason"]
    assert read["sheets"][0]["paper_width_mm"] is None


def test_no_frame_is_named_with_the_number_of_candidates_looked_at():
    drawing = _drawing([{"type": "line", "layer": "BORDER", "pts": [[0.0, 0.0], [100.0, 0.0]]}])
    read = sheets(drawing)
    assert read["count"] == 0
    assert read["reason"] == "frame_not_identified"
    assert "candidates" in read


def test_a_paper_that_is_not_an_iso_size_is_not_given_an_iso_name():
    drawing = _drawing([_frame(0.0, 0.0, pid="F1"), _text("1:100", (1000.0, 1000.0)),
                        {"type": "line", "layer": "WALL", "pts": [[500.0, 500.0], [4000.0, 500.0]]}])
    read = sheets(drawing)
    assert read["sheets"][0]["paper"] == "no_iso_match"
    assert (read["sheets"][0]["paper_width_mm"],
            read["sheets"][0]["paper_height_mm"]) == (710.0, 820.0)
