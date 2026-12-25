# SPDX-License-Identifier: GPL-3.0-or-later
"""The paper per frame: a file with two sheets gives two papers, and no frame gives a reason.

The paper is the sheet's own size and does not depend on what is drawn on it. A sheet that carries
a plan at 1:100 and a detail at 1:1 is one sheet, and the views inside it are not the sheet: the
test that holds this in place draws the same frame twice with two different scales and requires the
same paper from both.
"""
from __future__ import annotations

from pathlib import Path

from continuum_mcp.reader.drawing import Drawing
from continuum_mcp.reader.identity import identity, sheets


def _frame(x0: float, y0: float, w: float = 400.0, h: float = 277.0, pid: str = "F1") -> dict:
    return {"id": pid, "type": "poly", "closed": True, "layer": "BORDER",
            "pts": [[x0, y0], [x0 + w, y0], [x0 + w, y0 + h], [x0, y0 + h]]}


def _text(text: str, at: tuple) -> dict:
    return {"type": "text", "text": text, "layer": "BORDER", "insertion_pt": list(at),
            "pts": [list(at)], "height": 18.0}


def _cross(x: float, y: float, arm: float = 15.0) -> list:
    """The registration cross a sheet is printed with at each corner: two short lines that cross."""
    return [{"type": "line", "layer": "BORDER", "pts": [[x - arm, y], [x + arm, y]]},
            {"type": "line", "layer": "BORDER", "pts": [[x, y - arm], [x, y + arm]]}]


def _marks(x0: float, y0: float, x1: float, y1: float) -> list:
    return (_cross(x0, y0) + _cross(x1, y0) + _cross(x0, y1) + _cross(x1, y1))


def _wall(x0: float, y0: float, x1: float, y1: float) -> dict:
    return {"type": "line", "layer": "WALL", "pts": [[x0, y0], [x1, y1]]}


def _drawing(prims: list) -> Drawing:
    return Drawing(Path("sheet.dwg"), prims, {"BORDER": {"role": "frame"}, "WALL": {"role": "wall"}},
                   {}, [])


def test_the_paper_does_not_depend_on_the_scale_written_in_the_frame():
    """The same sheet at 1:100 and at 1:200 is the same sheet. A paper that moves with the scale is
    a paper divided by a number that is not about the paper."""
    at_100 = _drawing([_frame(0.0, 0.0), _text("1:100", (50.0, 50.0)),
                       _wall(20.0, 20.0, 300.0, 200.0)])
    at_200 = _drawing([_frame(0.0, 0.0), _text("1:200", (50.0, 50.0)),
                       _wall(20.0, 20.0, 300.0, 200.0)])
    first, second = sheets(at_100)["sheets"][0], sheets(at_200)["sheets"][0]
    assert first["scale"] == "1:100" and second["scale"] == "1:200"
    assert (first["paper"], first["paper_width_mm"], first["paper_height_mm"]) == \
        (second["paper"], second["paper_width_mm"], second["paper_height_mm"])
    assert first["paper"] == "A3", first
    assert (first["paper_width_mm"], first["paper_height_mm"]) == (420.0, 297.0), first


def test_the_registration_crosses_at_the_corners_are_the_paper_and_are_named_as_the_witness():
    """Two witnesses, and the answer says which one it used: the crosses the sheet is printed with
    win over the border guess, because they are the paper's own edge."""
    framed = [_frame(0.0, 0.0), _text("1:100", (50.0, 50.0)), _wall(20.0, 20.0, 300.0, 200.0)]
    guessed = sheets(_drawing(framed))["sheets"][0]
    measured = sheets(_drawing(framed + _marks(-10.0, -10.0, 410.0, 287.0)))["sheets"][0]
    assert measured["paper"] == "A3", measured
    assert (measured["paper_width_mm"], measured["paper_height_mm"]) == (420.0, 297.0), measured
    assert "registration crosses" in measured["paper_source"], measured
    assert "border" in guessed["paper_source"], guessed


def test_a_size_that_is_no_iso_size_says_which_size_it_came_closest_to_and_by_how_much():
    drawing = _drawing([_frame(0.0, 0.0, 500.0, 350.0), _text("1:100", (50.0, 50.0)),
                        _wall(20.0, 20.0, 300.0, 200.0)])
    read = sheets(drawing)["sheets"][0]
    assert read["paper"] == "no_iso_match", read
    # The border is chosen by which one lands closest, so the size names the margin it took rather
    # than one margin being assumed for every file.
    assert (read["paper_width_mm"] - 500.0) / 2 in (10.0, 15.0, 20.0, 25.0), read
    assert (read["paper_height_mm"] - 350.0) / 2 == (read["paper_width_mm"] - 500.0) / 2, read
    assert "closest is" in read["paper_reason"], read
    assert "mm off" in read["paper_reason"], read
    assert read["paper_width_mm"] > read["paper_height_mm"], read


def test_a_frame_drawn_around_the_model_uses_the_scale_in_it_to_reach_paper_millimetres():
    """82000 units at 1:100 is 820 mm of paper, and the frame's numbers are millimetres once the
    scale has been applied: a field named _mm that carries drawing units is the defect this
    covers."""
    drawing = _drawing([_frame(0.0, 0.0, 82000.0, 71000.0), _text("1:100", (5000.0, 5000.0)),
                        _wall(2000.0, 2000.0, 60000.0, 40000.0)])
    read = sheets(drawing)["sheets"][0]
    assert (read["frame_width_mm"], read["frame_height_mm"]) == (820.0, 710.0), read
    assert (read["paper_width_mm"], read["paper_height_mm"]) == (840.0, 730.0), read
    assert read["paper"] == "no_iso_match", read
    assert "closest is A1" in read["paper_reason"], read


def test_two_frames_are_two_sheets_each_with_its_own_scale_and_its_own_paper():
    drawing = _drawing([
        _frame(0.0, 0.0, pid="F1"), _text("1:100", (50.0, 50.0)),
        _frame(1000.0, 0.0, pid="F2"), _text("1:200", (1050.0, 50.0)),
        _wall(20.0, 20.0, 300.0, 200.0),
        _wall(1020.0, 20.0, 1300.0, 200.0),
    ])
    read = sheets(drawing)
    assert read["count"] == 2, read
    first, second = read["sheets"]
    assert (first["frame"], first["scale"], second["frame"], second["scale"]) == \
        ("F1", "1:100", "F2", "1:200")
    assert (first["paper"], second["paper"]) == ("A3", "A3"), read


def test_a_frame_with_no_scale_inside_it_says_so_and_still_knows_its_paper():
    """The paper is the sheet's, so a frame whose scale cannot be read still has one: the two
    questions are independent and only one of them is missing."""
    drawing = _drawing([_frame(0.0, 0.0), _wall(20.0, 20.0, 300.0, 200.0)])
    read = sheets(drawing)["sheets"][0]
    assert read["scale"] is None
    assert "no scale is written inside this frame" in read["scale_reason"]
    assert read["paper"] == "A3", read


def test_no_frame_is_named_with_the_number_of_candidates_looked_at():
    drawing = _drawing([{"type": "line", "layer": "BORDER", "pts": [[0.0, 0.0], [100.0, 0.0]]}])
    read = sheets(drawing)
    assert read["count"] == 0
    assert read["reason"] == "frame_not_identified"
    assert "candidates" in read


def test_a_file_of_four_sheets_has_no_size_of_its_own():
    """26-3 read 688 x 879 mm: the box around four frames, a size no sheet has. The size of a sheet
    is in `sheets`, one per frame, and the file says that instead of answering wrongly."""
    prims = []
    for index, x in enumerate((0.0, 0.0, 1000.0, 1000.0)):
        prims += [_frame(x, 0.0 if index < 2 else 600.0, pid=f"F{index}"),
                  _wall(x + 20.0, 20.0, x + 300.0, 200.0)]
        prims += _marks(x - 12.0, -12.0, x + 412.0, 289.0) if index == 0 else []
    read = identity(_drawing(prims))
    assert read["sheet_size"] is None, read
    assert "the file holds 4 sheets" in read["sheet_size_reason"], read
