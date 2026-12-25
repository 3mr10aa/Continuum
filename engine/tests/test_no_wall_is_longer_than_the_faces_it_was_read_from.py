"""A wall cannot be longer than the lines it was read from.

W080 on 26-3 stood at 16,600 mm with 14,200 mm of faces: the body ran from -35,700 to -19,100
while nothing was drawn between -21,300 and -19,100. Two rules produced it - a wall stretched to
cover a door past its end, and a merge that kept the absorbed body's span and threw its faces
away - so the length was arithmetically consistent and geometrically false.

The invariant is one line and it is the whole point: for every wall, the span of the faces it
names is at least the wall's own length. A wall that spans a stretch with no face drawn is a wall
the drawing does not have.
"""
from pathlib import Path

from continuum_mcp.core_geometry import read_drawing

CANONICAL = Path("/downloads/26-3.dwg")


def _payload():
    return read_drawing(str(CANONICAL))


def test_no_wall_is_longer_than_its_faces():
    payload = _payload()
    longer = [(w["id"], w["length"], w.get("face_span_mm")) for w in payload["model"]["walls"]
              if (w.get("face_span_mm") or 0.0) + 0.5 < w["length"]]
    assert longer == [], longer[:5]


def test_the_wall_that_spanned_an_undrawn_gap_is_its_drawn_span():
    payload = _payload()
    # The wall on y = 26,950 between -35,700 and -21,300, by its geometry: ids shift with the list.
    wall = [w for w in payload["model"]["walls"]
            if w["layer"] == "a_bu_drywall_s"
            and abs(w["start"][1] - 26950.0) < 0.5 and abs(w["end"][1] - 26950.0) < 0.5
            and abs(min(w["start"][0], w["end"][0]) + 35700.0) < 0.5][0]
    assert wall["start"] == [-35700.0, 26950.0], wall["start"]
    assert wall["end"] == [-21300.0, 26950.0], wall["end"]
    assert wall["length"] == 14400.0, wall["length"]
    assert wall["face_span_mm"] == 14400.0, wall["face_span_mm"]
    # And the wall that starts where this one ends is its own wall, not a stretch of it.
    neighbour = [w for w in payload["model"]["walls"]
                 if w["layer"] == "a_bu_drywall_s"
                 and abs(w["start"][1] - 26950.0) < 0.5 and abs(w["end"][1] - 26950.0) < 0.5
                 and abs(min(w["start"][0], w["end"][0]) + 19100.0) < 0.5]
    assert neighbour and neighbour[0]["length"] == 1500.0, neighbour[:1]
