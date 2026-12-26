"""Block-expanded ink counts as ink only when there is nothing direct to count.

`hotel-room-plan` draws each of its seven walls once inside a block and inserts it, so every line
on its wall layer arrives with a block handle (`286/A7`). The reference check put anything with a
slash in the handle outside the direct set, the subtraction then removed the whole set, and the
drawing came back with walls and "no linework on the wall layers" - ten drawings like it.

The fallback uses that block geometry as the ink, and it is allowed to fire only when the direct
set is empty: a drawing with direct ink must come out exactly as it did before, or the fallback
would quietly widen itself onto every file in the corpus.
"""

import pytest


@pytest.mark.needs_drawing("hotel-room")
def test_a_drawing_whose_only_ink_is_a_block_gets_a_number(drawing_path):
    from continuum_mcp.reader import open_drawing
    from continuum_mcp.reader.plan import _reference_check, recognise

    drawing = open_drawing(str(drawing_path))
    walls = recognise(drawing).get("walls") or []
    report = _reference_check(drawing, walls)["report"]
    assert walls, "the drawing has walls; the check is about their ink"
    assert report["denominator"] > 0
    assert report["percent"] is not None
    assert report["ink_from_blocks"] is True
    assert report["coverage_source"] == "blocks"
    # What it took, named: one block, on the wall layer.
    assert report["ink_from_blocks_blocks"] == 1
    assert "A-WALL" in (report["ink_from_blocks_layers"] or {})


@pytest.mark.needs_drawing("26-3")
def test_a_drawing_with_direct_ink_is_untouched(drawing_path):
    from continuum_mcp.reader import open_drawing
    from continuum_mcp.reader.plan import _reference_check, recognise

    drawing = open_drawing(str(drawing_path))
    walls = recognise(drawing).get("walls") or []
    report = _reference_check(drawing, walls)["report"]
    # 906 segments and 40.9%: the number the reports quote, unchanged by the fallback.
    assert report["denominator"] == 906
    assert report["percent"] == pytest.approx(40.9, abs=0.1)
    assert report["ink_from_blocks"] is False
    assert report["coverage_source"] == "direct"


@pytest.mark.needs_drawing("sample-electrical")
def test_pattern_ink_is_not_coverage(drawing_path):
    """A block's lines on a pattern layer are hatching, not walls.

    The fallback took 872 segments from one block on A-WALL-PATT and reported 1.7% coverage, which
    reads as "this file is bad" when it means "this file draws no wall where we looked for one".
    A number that says the first while meaning the second is worse than no number.
    """
    from continuum_mcp.reader import open_drawing
    from continuum_mcp.reader.plan import _reference_check, recognise

    drawing = open_drawing(str(drawing_path))
    walls = recognise(drawing).get("walls") or []
    report = _reference_check(drawing, walls)["report"]
    assert report["percent"] is None
    assert "block_ink_is_pattern_only" in report["not_measured"]
    assert report["ink_from_blocks"] is False


@pytest.mark.needs_drawing("hotel-room")
def test_a_sentinel_box_is_no_box(drawing_path):
    """`-2e+20` is the format saying "no extent", and it is not a box of that size.

    Read as a box it made the drawing report "the file states a box and no primitive is inside
    it": true of the sentinel, false of the file.
    """
    from continuum_mcp.reader import open_drawing

    meta = open_drawing(str(drawing_path)).meta
    assert meta["extmin_units"] is None and meta["extmax_units"] is None
    assert meta["header_box"].startswith("none (sentinel")
    assert "states no box" in (meta["span_source"] or "")
    assert meta["span_m"] is not None
