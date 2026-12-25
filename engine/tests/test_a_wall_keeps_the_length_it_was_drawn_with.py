"""A wall's length is the geometry it was drawn with, and nothing a rule adds to it.

W001 on 26-3 is one closed rectangle on a_bu_concrete_s: 600 mm thick, from -29,700 to -21,300,
8,400 mm long (primitive P04958). Until 25 December the reader stretched the wall to cover a door
drawn past its end - D001 sits at station 9,525 with a 2,250 mm width, so its far edge reaches
11,775 on an 8,400 mm wall - and the length a person read was 10,650 mm: 2,250 mm of rule, shown
as a wall.

The length is the element now, every wall's length equals its own start-to-end distance, and the
stretch is a number of its own: `opening_overhang_mm` on the wall and `beyond_wall_end_mm` on the
opening.
"""
from pathlib import Path

import pytest

from continuum_mcp.core_geometry import read_drawing

CANONICAL = Path("/downloads/26-3.dwg")


def _payload():
    return read_drawing(str(CANONICAL))


def test_every_wall_is_as_long_as_its_own_geometry():
    payload = _payload()
    wrong = []
    for wall in payload["model"]["walls"]:
        (x1, y1), (x2, y2) = wall["start"], wall["end"]
        drawn = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
        if abs(drawn - wall["length"]) > 0.5:
            wrong.append((wall["id"], wall["length"], round(drawn, 1)))
    assert wrong == [], wrong[:5]


def test_the_wall_the_rule_used_to_stretch_keeps_its_drawn_length():
    payload = _payload()
    wall = [w for w in payload["model"]["walls"] if w["id"] == "W001"][0]
    assert wall["start"] == [-29700.0, -21000.0], wall["start"]
    assert wall["end"] == [-21300.0, -21000.0], wall["end"]
    assert wall["length"] == 8400.0, wall["length"]
    assert wall["span_mm"] == 8400.0, wall["span_mm"]
    # The 2,250 mm did not vanish: it is the door's reach past this wall's end, on both records.
    assert wall["opening_overhang_mm"] == 2250.0, wall["opening_overhang_mm"]
    door = [o for o in payload["model"]["openings"] if o.get("host") == "W001"][0]
    assert door["station_mm"] == 9525.0, door["station_mm"]
    assert door["width"] == 2250.0, door["width"]
    assert door["beyond_wall_end_mm"] == 2250.0, door["beyond_wall_end_mm"]


def test_the_count_says_how_many_walls_had_an_opening_past_their_end():
    payload = _payload()
    counts = payload["counts"]
    # 178 -> 180 when the layer's own caps widened its thickness list (two 500 mm walls at the
    # building's two ends), and 180 -> 211 when a wall face was allowed to pair with a face on a
    # layer that is not a wall: 31 facade walls, 24 of them at exactly 200 mm on the building's
    # own perimeter (±46,520) where the curtain wall `pb-bt-fac_200_stand` runs.
    # The counts are read against the model they describe, not pinned to a number: a wall count
    # that moves with the reader is not this test's subject, and pinning it here made the test
    # fail on every wall the reader gained without saying anything about lengths.
    model_walls = payload["model"]["walls"]
    assert counts["walls"] == len(model_walls), (counts["walls"], len(model_walls))
    named = counts["walls_with_openings_beyond_their_end_named"]
    # The named list is the count, in full: a count with a truncated list beside it cannot be
    # checked, and the list is what makes the number answerable.
    assert counts["walls_with_openings_beyond_their_end"] == len(named), (
        counts["walls_with_openings_beyond_their_end"], len(named))
    by_id = {wall["id"]: wall for wall in model_walls}
    for wall_id in named:
        assert wall_id in by_id, wall_id
        wall = by_id[wall_id]
        assert wall["opening_overhang_mm"] and wall["opening_overhang_mm"] > 0.5, (
            wall_id, wall.get("opening_overhang_mm"))
    # And the wall this test is named after is still the one it is about: found by the line it
    # is drawn on, and its length still the 8,400 it was drawn with.
    drawn = [wall for wall in model_walls
             if abs(wall["start"][1] - wall["end"][1]) < 0.5
             and abs(wall["start"][1] - (-21000.0)) < 0.5
             and min(wall["start"][0], wall["end"][0]) == -29700.0]
    assert drawn, "the wall at y = -21,000 from x = -29,700 is not in the model"
    assert drawn[0]["length"] == 8400.0, drawn[0]["length"]
