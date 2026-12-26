"""A face one degree off an axis is a face, and a dropped edge says why it was dropped.

03-FLOOR draws 213 primitives on a layer called WALL, 258 edges in all. The axis filter kept 54
of them and threw the rest away without a word, so the drawing reported zero walls while its wall
layer was full of lines. One degree of tilt over five metres is 87 mm of displacement, which is
87 times the tolerance the pairing grants: "not horizontal" was not a precision test.

A face within a degree of an axis is now snapped to it and says so, and every edge that is still
dropped is counted by reason.
"""

import pytest

pytestmark = pytest.mark.needs_drawing("floor-03")


def test_the_axis_filter_says_what_it_took(drawing_path):
    from continuum_mcp.reader import open_drawing
    from continuum_mcp.reader.plan import _segments

    drawing = open_drawing(str(drawing_path))
    report = {}
    segments = _segments(drawing, {"WALL"}, report=report)
    assert report["edges"] == 258
    assert len(segments) == report["segments"]
    assert (len(segments) == report["edges"] - report["dropped_zero_length"]
            - report["dropped_off_axis"])
    assert report["snapped_within_1_deg"] >= 18
    assert report["dropped_off_axis"] >= 50
    assert sum(report["off_axis_deg"].values()) == report["dropped_off_axis"]


def test_a_snapped_face_carries_the_angle_it_was_drawn_at(drawing_path):
    from continuum_mcp.reader import open_drawing
    from continuum_mcp.reader.plan import _segments

    drawing = open_drawing(str(drawing_path))
    segments = _segments(drawing, {"WALL"})
    snapped = [s for s in segments if s.get("snapped_to_axis")]
    assert snapped, "this drawing has faces within a degree of an axis"
    assert all(0.0 < s["angle_deg"] <= 1.0 for s in snapped)


def test_the_walls_that_were_being_thrown_away_are_read(drawing_path):
    from continuum_mcp.reader import open_drawing
    from continuum_mcp.reader.plan import _segments, _walls

    drawing = open_drawing(str(drawing_path))
    walls, _plates, _bodies = _walls(_segments(drawing, {"WALL"}))
    assert len(walls) >= 50
