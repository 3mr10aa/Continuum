"""No walls is a reading result, and it is not the same as an empty file.

Twenty-three of the forty-five local drawings came back with "no linework on the wall layers at
all". One of them draws 51,945 lines. The sentence merged two different facts - the file draws
nothing, and the reading found no walls in a file full of ink - and the second one is the one that
needs looking at, so it is named separately and the file's own ink is counted into the sentence.
"""

import pytest

pytestmark = pytest.mark.needs_drawing("museum")


def test_a_drawing_with_no_walls_says_so_and_counts_the_ink_it_has(drawing_path):
    from continuum_mcp.reader import open_drawing
    from continuum_mcp.reader.plan import _reference_check, recognise

    drawing = open_drawing(str(drawing_path))
    walls = recognise(drawing).get("walls") or []
    assert walls == [], "this test is about a drawing the reading finds no walls in"
    report = _reference_check(drawing, walls)["report"]
    assert report["percent"] is None
    assert "no_walls_read" in report["not_measured"]
    # Segments, not entities: the file has 51,945 line entities and 59,917 segments once a
    # polyline's own edges are counted. The sentence quotes segments and says so.
    assert "59917 line segments" in report["not_measured"]
