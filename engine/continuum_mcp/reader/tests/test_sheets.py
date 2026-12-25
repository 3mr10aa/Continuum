# SPDX-License-Identifier: GPL-3.0-or-later
"""The paper per frame: a file with two sheets gives two papers, and no frame gives a reason.

The paper is the sheet's own size and does not depend on what is drawn on it. A sheet that carries
a plan at 1:100 and a detail at 1:1 is one sheet, and the views inside it are not the sheet: the
test that holds this in place draws the same frame twice with two different scales and requires the
same paper from both.
"""
from __future__ import annotations

from pathlib import Path

import pytest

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


def _viewport(cx: float, cy: float, w: float, h: float, custom: float) -> dict:
    return {"type": "viewport", "layer": "VP", "pts": [[cx, cy]],
            "paper_center_mm": [cx, cy], "paper_width_mm": w, "paper_height_mm": h,
            "model_view_center_mm": [cx, cy], "model_view_height_mm": h / custom,
            "custom_scale_paper_to_model": custom}


def test_the_scale_that_covers_the_largest_area_is_the_primary_and_the_rest_are_named():
    """Three scales written in one title-block column and two windows on the sheet: the primary is
    the one whose window covers more of the paper, and the scale with no window keeps its name and
    no area rather than a made-up one."""
    drawing = _drawing([
        _frame(0.0, 0.0, 796.0, 558.0),
        _text("1:1", (700.0, 40.0)), _text("1:100", (700.0, 30.0)), _text("1:200", (700.0, 20.0)),
        _wall(20.0, 20.0, 300.0, 200.0),
        _viewport(200.0, 300.0, 300.0, 200.0, 10.0),   # 1:100, 60,000 mm2
        _viewport(500.0, 300.0, 200.0, 100.0, 5.0),    # 1:200, 20,000 mm2
    ])
    read = sheets(drawing, 1000.0)["sheets"][0]
    assert read["scale"] == "1:100", read
    assert "337568" not in (read["scale_source"] or ""), read
    assert read["scale_source"].startswith("the viewports' own scale"), read
    others = {row["scale"]: row["paper_area_mm2"] for row in read["scales"]}
    assert others == {"1:100": 60000.0, "1:200": 20000.0, "1:1": None}, read
    assert read["scales"][0]["scale"] == read["scale"] == "1:100", read


def test_two_scales_covering_the_same_area_have_no_primary_and_say_why():
    drawing = _drawing([
        _frame(0.0, 0.0, 796.0, 558.0),
        _text("1:100", (700.0, 30.0)), _text("1:200", (700.0, 20.0)),
        _wall(20.0, 20.0, 300.0, 200.0),
        _viewport(200.0, 300.0, 300.0, 200.0, 10.0),   # 60,000 mm2
        _viewport(500.0, 300.0, 300.0, 195.0, 5.0),    # 58,500 mm2: within 10 percent
    ])
    read = sheets(drawing, 1000.0)["sheets"][0]
    assert read["scale"] is None, read
    assert "no single scale" in read["scale_reason"], read
    assert "within 10 percent" in read["scale_reason"], read
    # The two scales are named with their areas: a null alone would say "unknown", and this is
    # known.
    assert {row["scale"]: row["paper_area_mm2"] for row in read["scales"]} == \
        {"1:100": 60000.0, "1:200": 58500.0}, read


def test_a_window_bigger_than_the_sheet_is_not_a_view_of_the_sheet():
    """Every layout carries a viewport of its own, larger than the paper. Counting it would make the
    layout the biggest view on every sheet."""
    drawing = _drawing([
        _frame(0.0, 0.0, 796.0, 558.0),
        _text("1:100", (700.0, 30.0)), _text("1:200", (700.0, 20.0)),
        _wall(20.0, 20.0, 300.0, 200.0),
        _viewport(398.0, 279.0, 1057.0, 610.0, 10.0),
        _viewport(200.0, 300.0, 300.0, 200.0, 5.0),
    ])
    read = sheets(drawing, 1000.0)["sheets"][0]
    assert read["scale"] == "1:200", read
    others = {row["scale"]: row["paper_area_mm2"] for row in read["scales"]}
    assert others["1:100"] is None, read
    assert others["1:200"] == 60000.0, read


def test_a_sheet_says_where_it_sits_and_not_only_how_big_it_is():
    drawing = _drawing([_frame(1000.0, 2000.0, 400.0, 277.0), _text("1:100", (1050.0, 2050.0)),
                        _wall(1020.0, 2020.0, 1300.0, 2200.0)])
    read = sheets(drawing)["sheets"][0]
    assert read["frame_box_mm"] == [1000.0, 2000.0, 1400.0, 2277.0], read


def test_width_is_the_side_along_x_and_orientation_says_which_way_the_sheet_lies():
    """Width is the horizontal side and height the vertical, in the sheet's own axes. Sorting the
    two numbers is how a landscape sheet and a portrait sheet become the same answer, and how a
    sheet gets drawn turned ninety degrees."""
    landscape = sheets(_drawing([_frame(0.0, 0.0, 400.0, 277.0), _text("1:100", (50.0, 50.0)),
                                 _wall(20.0, 20.0, 300.0, 200.0)]))["sheets"][0]
    portrait = sheets(_drawing([_frame(0.0, 0.0, 277.0, 400.0), _text("1:100", (50.0, 50.0)),
                                _wall(20.0, 20.0, 200.0, 300.0)]))["sheets"][0]
    assert (landscape["paper"], landscape["paper_width_mm"], landscape["paper_height_mm"],
            landscape["paper_orientation"]) == ("A3", 420.0, 297.0, "landscape"), landscape
    assert (portrait["paper"], portrait["paper_width_mm"], portrait["paper_height_mm"],
            portrait["paper_orientation"]) == ("A3", 297.0, 420.0, "portrait"), portrait


def test_a_sheet_carries_its_own_windows_so_the_shell_does_not_read_them_from_elsewhere():
    drawing = _drawing([
        _frame(0.0, 0.0, 796.0, 558.0), _text("1:100", (700.0, 30.0)),
        _wall(20.0, 20.0, 300.0, 200.0),
        _viewport(200.0, 300.0, 300.0, 200.0, 10.0),
    ])
    sheet = sheets(drawing, 1000.0)["sheets"][0]
    assert len(sheet["views"]) == 1, sheet
    view = sheet["views"][0]
    assert view["scale"] == "1:100", view
    for key in ("paper_center_mm", "paper_width_mm", "paper_height_mm",
                "custom_scale_paper_to_model", "model_view_center_mm",
                "model_view_height_mm", "view_twist_deg"):
        assert key in view, (key, view)
    assert "views_reason" not in sheet, sheet


def test_a_sheet_with_no_window_says_so_instead_of_carrying_an_empty_list():
    sheet = sheets(_drawing([_frame(0.0, 0.0, 400.0, 277.0), _text("1:100", (50.0, 50.0)),
                             _wall(20.0, 20.0, 300.0, 200.0)]))["sheets"][0]
    assert sheet["views"] == [], sheet
    assert "no viewport" in sheet["views_reason"], sheet


@pytest.mark.needs_drawing("26-3")
def test_the_sheets_reach_the_root_of_the_payload_next_to_the_layouts():
    """A shape that lives only under `meta` is a shape the page never sees. `layouts` and `sheets`
    are siblings there, and promoting one of them alone is how the shell read the root, found no
    `sheets`, and drew a page with no paper while the reader was holding four sheets."""
    from continuum_mcp.core_geometry import read_drawing

    read = read_drawing("/downloads/26-3-fb5024a9.dxf")
    keys = list(read)
    assert "sheets" in keys, keys
    assert keys.index("sheets") == keys.index("layouts") + 1, keys
    # A copy, not a second source: the values are the meta's own, and the reader that builds them
    # is the one under `meta`. Identity is not asserted: a cached answer is a JSON round trip.
    assert read["sheets"] == read["model"]["meta"]["sheets"], "the root is a copy, meta is the source"
    assert read["sheets"]["count"] == 5, read["sheets"]["count"]
    assert read["sheets"]["sheets"][0]["paper"] == "A1", read["sheets"]["sheets"][0]
    assert read["sheets"]["sheets"][0]["views"], read["sheets"]["sheets"][0]


def test_the_paper_has_bounds_in_the_same_space_as_the_frame():
    """A size without a place is a sheet drawn at the origin. The paper's box is the paper's own
    corners in the file's coordinates, converted exactly like the frame's box, so the two can be
    drawn in one space."""
    framed = [_frame(1000.0, 2000.0, 400.0, 277.0), _text("1:100", (1050.0, 2050.0)),
              _wall(1020.0, 2020.0, 1300.0, 2200.0)]
    by_marks = sheets(_drawing(framed + _marks(990.0, 1990.0, 1410.0, 2287.0)))["sheets"][0]
    by_border = sheets(_drawing(framed))["sheets"][0]
    assert by_marks["paper_box_mm"] == [990.0, 1990.0, 1410.0, 2287.0], by_marks
    assert by_border["paper_box_mm"] == [990.0, 1990.0, 1410.0, 2287.0], by_border
    assert "registration crosses" in by_marks["paper_source"], by_marks
    assert "border" in by_border["paper_source"], by_border
    for read in (by_marks, by_border):
        box, frame = read["paper_box_mm"], read["frame_box_mm"]
        assert frame[0] >= box[0] and frame[1] >= box[1], read
        assert frame[2] <= box[2] and frame[3] <= box[3], read
        assert (round(box[2] - box[0], 1), round(box[3] - box[1], 1)) == \
            (read["paper_width_mm"], read["paper_height_mm"]), read


def _framed(x0: float, y0: float, w: float, h: float, pid: str, layout: str) -> dict:
    prim = _frame(x0, y0, w, h, pid)
    prim["layout"] = layout
    return prim


def _drawing_with(prims: list, meta: dict) -> Drawing:
    return Drawing(Path("sheet.dwg"), prims, {"BORDER": {"role": "frame"}, "WALL": {"role": "wall"}},
                   meta, [])


def test_two_layouts_drawn_at_the_same_box_are_two_sheets_not_one():
    """26-3 draws D01 and B01 at the same box. A sheet taken by position gives one sheet two names
    or two sheets one name, and the page draws A01's sheet with D01's frame."""
    drawing = _drawing_with([
        _framed(0.0, 0.0, 796.0, 558.0, "P1", "D01_100"),
        _framed(0.0, 0.0, 796.0, 558.0, "P2", "B01_100"),
        _wall(20.0, 20.0, 300.0, 200.0),
    ], {})
    read = sheets(drawing)
    assert read["count"] == 2, read
    assert [(s["layout"], s["frame"]) for s in read["sheets"]] == \
        [("D01_100", "P1"), ("B01_100", "P2")], read
    assert read["sheets"][0]["frame_box_mm"] == read["sheets"][1]["frame_box_mm"], read


def test_the_sheet_takes_the_largest_frame_in_its_layout_and_the_rest_are_inside_it():
    """An inner border and a title block are rectangles inside the sheet, not other sheets."""
    drawing = _drawing_with([
        _framed(0.0, 0.0, 796.0, 558.0, "OUTER", "A01_100"),
        _framed(5.0, 5.0, 786.0, 548.0, "INNER", "A01_100"),
        _framed(650.0, 20.0, 130.0, 300.0, "TITLE", "A01_100"),
        _wall(20.0, 20.0, 300.0, 200.0),
    ], {})
    read = sheets(drawing)
    assert read["count"] == 1, read
    assert read["sheets"][0]["frame"] == "OUTER", read["sheets"][0]


def test_a_layout_that_declares_no_frame_is_named_rather_than_left_out():
    """A count that skips the sheet nobody drew is a count that looks complete and is not."""
    drawing = _drawing_with([
        _framed(0.0, 0.0, 796.0, 558.0, "P1", "A01_100"),
        _wall(20.0, 20.0, 300.0, 200.0),
    ], {"layouts": [{"name": "A01_100"}, {"name": "C01_100"}]})
    read = sheets(drawing)
    assert read["count"] == 2, read
    declared = [s for s in read["sheets"] if s["layout"] == "C01_100"]
    assert len(declared) == 1, read
    assert declared[0]["frame"] is None and declared[0]["paper"] is None, declared[0]
    assert "no frame" in declared[0]["paper_reason"], declared[0]


@pytest.mark.needs_drawing("26-3")
def test_every_sheet_on_26_3_is_its_own_layout_and_its_frame_is_that_layouts():
    from continuum_mcp.reader import open_drawing

    drawing = open_drawing("/downloads/26-3-fb5024a9.dxf")
    read = sheets(drawing, 1000.0)
    layouts = [row.get("name") for row in (drawing.meta or {}).get("layouts") or []]
    assert read["count"] == len(layouts) == 5, (read["count"], layouts)
    by_id = {prim.get("id"): prim.get("layout") for prim in drawing.prims}
    for sheet in read["sheets"]:
        assert sheet["layout"] in layouts, sheet
        if sheet["frame"] is None:
            assert sheet["layout"] == "AA4-F04-C01_100", sheet
            continue
        assert by_id[sheet["frame"]] == sheet["layout"], sheet


@pytest.mark.needs_drawing("26-3")
def test_the_app_path_reads_the_same_sheets_as_the_direct_call():
    """The reader was right and the caller threw it away: `drawing.py` passed an empty meta to
    `sheets`, so the layout with no frame could not be named and the app reported 4 sheets where
    the reader reported 5. One file, two paths, one number."""
    from continuum_mcp.core_geometry import read_drawing
    from continuum_mcp.reader import open_drawing

    app = read_drawing("/downloads/26-3-fb5024a9.dxf")
    direct = sheets(open_drawing("/downloads/26-3-fb5024a9.dxf"), 1000.0)
    assert direct["count"] == 5, direct["count"]
    assert app["sheets"]["count"] == direct["count"], (app["sheets"]["count"], direct["count"])
    assert [(s["layout"], s["frame"]) for s in app["sheets"]["sheets"]] == \
           [(s["layout"], s["frame"]) for s in direct["sheets"]], app["sheets"]["sheets"]


def _mm_box(prim: dict) -> list:
    xs = [point[0] for point in prim["pts"]]
    ys = [point[1] for point in prim["pts"]]
    return [round(min(xs), 1), round(min(ys), 1), round(max(xs), 1), round(max(ys), 1)]


@pytest.mark.needs_drawing("26-3")
def test_every_sheets_frame_box_is_its_own_frame_elements_box():
    """One box per sheet, from one source: the frame's. On 25 December the page drew the sheet on
    `frame_box_mm` and the boundary on the element's own box, and the two were 28 mm apart."""
    from continuum_mcp.reader import Refusal, open_drawing

    try:
        drawing = open_drawing("/downloads/26-3.dwg")
    except Refusal as refusal:
        pytest.skip(f"no DWG converter on this machine: {refusal.code}")
    read = sheets(drawing, 1000.0)
    assert read["count"] == 5, read["count"]
    by_id = {prim.get("id"): prim for prim in drawing.prims}
    for sheet in read["sheets"]:
        assert sheet["frame"], sheet
        assert sheet["frame_box_mm"] == _mm_box(by_id[sheet["frame"]]), sheet


@pytest.mark.needs_drawing("26-3")
def test_the_sheet_index_row_carries_the_sheets_own_box_and_paper():
    """Two numbers for one sheet is how the boundary and the paper disagree. The row carries the
    sheet's, and the layout record's own numbers are kept beside them under their own names."""
    from continuum_mcp.core_geometry import read_drawing

    payload = read_drawing("/downloads/26-3-fb5024a9.dxf")
    by_layout = {sheet["layout"]: sheet for sheet in payload["sheets"]["sheets"]}
    rows = [row for row in payload["sheet_index"] if row["name"] in by_layout]
    assert rows, payload["sheet_index"]
    for row in rows:
        sheet = by_layout[row["name"]]
        assert row["frame_box_mm"] == sheet["frame_box_mm"], row
        assert (row["paper_width_mm"], row["paper_height_mm"]) == \
               (sheet["paper_width_mm"], sheet["paper_height_mm"]), row
        assert row["paper_orientation"] == sheet["paper_orientation"], row
        # The layout record says the other thing, and it says it under its own name.
        assert (row["layout_paper_width_mm"], row["layout_paper_height_mm"]) != \
               (row["paper_width_mm"], row["paper_height_mm"]) or \
               row["layout_paper_width_mm"] is None, row
