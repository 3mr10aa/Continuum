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
    assert counts["walls"] == 211, counts["walls"]
    # Two of the walls that stood at 180 were only walls because a door stretched them: as drawn
    # they are 985 mm and 550 mm long, and both are piers in this reading.
    # 12 until the same widening: the piers now stand at 450 mm and 498.5 mm on
    # `a_bu_drywall_s`, two thicknesses the fixed list did not have, and five of them are
    # bodies the reader could not see before.
    assert counts["piers"] == 17, counts["piers"]
    # 54 -> 55 when the facade walls arrived: one facade wall carries an opening whose reach
    # passes its end, and it is a wall in this reading like any other.
    assert counts["walls_with_openings_beyond_their_end"] == 55, counts
    # Three of the fifty-seven that the rule met are piers in the final reading, so the count is
    # taken on the walls this payload publishes: 54 walls carry the number.
    named = counts["walls_with_openings_beyond_their_end_named"]
    assert "W001" in named, named
    for wall_id in named:
        wall = [w for w in payload["model"]["walls"] if w["id"] == wall_id][0]
        assert wall["opening_overhang_mm"] and wall["opening_overhang_mm"] > 0.5, (wall_id, wall.get("opening_overhang_mm"))
