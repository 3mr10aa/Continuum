"""A drawing whose ink is mostly symbols is turned by the symbols' angle, and loses its walls.

The reader turns a drawing into its own axes before pairing faces, and the angle comes from a
histogram of every segment. On a site plan most of the ink is blocks and survey lines, so the
dominant angle is not the building's: the turn moves the walls off the axes the pairing test
allows - half a millimetre of tolerance - and the drawing reports no wall at all while recording
the turn as applied. On Overall_Plan.dwg 307 pairs exist in the drawing as it is drawn and 15
reach the pairing.

The turn is now counted like everything else: pairs before it and after it, and it is kept only
when it leaves more.
"""

from pathlib import Path

from continuum_mcp.reader import open_drawing, recognise

_HEAD = ["0", "SECTION", "2", "HEADER", "9", "$INSUNITS", "70", "4", "0", "ENDSEC",
         "0", "SECTION", "2", "ENTITIES"]


def _line(layer, x1, y1, x2, y2):
    return ["0", "LINE", "8", layer, "10", f"{x1}", "20", f"{y1}", "11", f"{x2}", "21", f"{y2}"]


def _drawing(tmp_path, extra):
    """Three 200 mm walls on a layer called `0`, and whatever ink the caller adds.

    The walls sit on a layer whose name says nothing, which is the case this is about: when the
    drawing names no wall layer every layer votes on the angle, so the ink can outvote the
    building.
    """
    body = list(_HEAD)
    for index, base in enumerate((0.0, 400.0, 800.0)):
        body += _line("0", 0, base, 6000, base)
        body += _line("0", 0, base + 200, 6000, base + 200)
        body += _line("0", 0, base, 0, base + 200)
        body += _line("0", 6000, base, 6000, base + 200)
    body += extra
    body += ["0", "ENDSEC", "0", "EOF"]
    path = tmp_path / "turned.dxf"
    path.write_text("\n".join(body) + "\n", encoding="utf-8")
    return path


def _diagonal_ink(count, angle_deg):
    """Ink drawn at one angle, along one line: it outweighs the wall and pairs into nothing.

    A site's survey ink is like this - long, diagonal, and no wall in it. Turning the drawing by
    its angle makes the wall diagonal and the ink one line, so the turn leaves fewer pairs than
    it found.
    """
    import math

    radians = math.radians(angle_deg)
    step = 3000.0
    ink = []
    for index in range(count):
        start = 20000.0 + index * step
        ink += _line("SYMBOLS",
                     round(start * math.cos(radians), 3), round(start * math.sin(radians), 3),
                     round((start + step) * math.cos(radians), 3),
                     round((start + step) * math.sin(radians), 3))
    return ink


def test_the_count_says_the_turn_costs_pairs(tmp_path):
    """The measurement itself: the same drawing, counted as drawn and counted turned."""
    from continuum_mcp.reader.plan import _Rotated, _dominant_rotation, _pairable

    drawing = open_drawing(_drawing(tmp_path, _diagonal_ink(80, 30.0)))
    angle = _dominant_rotation(drawing.prims, drawing.layers)
    assert angle > 1.0, f"the ink is drawn at 30 degrees and outweighs the wall: {angle}"
    as_drawn = _pairable(drawing)
    turned = _pairable(_Rotated(drawing, -angle))
    assert as_drawn > turned, f"the turn must cost pairs here: {as_drawn} then {turned}"


def test_a_turn_that_costs_pairs_is_not_applied(tmp_path):
    plan = recognise(open_drawing(_drawing(tmp_path, _diagonal_ink(80, 30.0))))
    rotation = plan["rotation"]
    assert rotation["deg"] > 1.0, rotation
    assert rotation["applied"] is False, rotation
    assert rotation["pairs_without_the_turn"] > rotation["pairs_with_the_turn"], rotation
    assert "lost pairs" in (rotation.get("why") or ""), rotation


def test_a_drawing_that_is_square_is_not_turned_at_all(tmp_path):
    path = _drawing(tmp_path, [])
    plan = recognise(open_drawing(path))
    rotation = plan["rotation"]
    assert rotation["applied"] is False, rotation
    assert "pairs_without_the_turn" not in rotation, (
        "a drawing that is square is not turned at all, so there is no turn to measure: " + str(rotation))
