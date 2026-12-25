"""A facade wall is made in one direction only, and one wall per primary face.

On 26-3 the curtain wall's outer face is on `a_bu_drywall_s` and its partner 200 mm inside on
`a_bu_steel_e`. The pairing that builds walls only joins faces on wall layers, so the facade was
not a wall and the building's perimeter had nothing on it.

The rule is directional: the primary face is on a wall layer and the partner is on a layer that
is not a wall. A steel line may not be a primary, and two steel lines may not pair - steel carries
columns and beams everywhere, and a frame's ink is not a building. One wall per primary face: the
nearest partner is the other face, and the rest are counted as alternatives rather than built,
because 136 faces with two partners each would otherwise arrive as 272 walls.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.reader.plan import _facade_walls  # noqa: E402

ROLES = {"a_bu_drywall_s": "wall", "a_bu_steel_e": "steel", "a_bu_glass_s": "glass"}


def _seg(layer, off, a, b, o="H", pid="P1"):
    return {"layer": layer, "o": o, "off": off, "a": a, "b": b,
            "prim": {"id": pid, "handle": pid}}


def test_a_wall_face_and_a_steel_face_make_one_wall_of_the_gap():
    primaries = [_seg("a_bu_drywall_s", 46520.0, 3470.0, 13330.0, pid="P10")]
    partners = [_seg("a_bu_steel_e", 46320.0, 3470.0, 13330.0, pid="P11")]
    walls, counts = _facade_walls(primaries, [], ROLES, partners)
    assert len(walls) == 1, walls
    assert walls[0]["thickness"] == 200.0, walls[0]
    assert walls[0]["partner_layer"] == "a_bu_steel_e", walls[0]
    assert counts["facade_walls_formed"] == 1, counts


def test_a_steel_primary_with_a_wall_partner_makes_nothing():
    primaries = [_seg("a_bu_steel_e", 46320.0, 3470.0, 13330.0, pid="P20")]
    partners = [_seg("a_bu_drywall_s", 46520.0, 3470.0, 13330.0, pid="P21")]
    walls, counts = _facade_walls(primaries, [], ROLES, partners)
    assert walls == [], walls
    # A steel line is not a wall face at all, so it is not even a candidate: it is not counted as
    # an unpaired wall face, and it does not become a wall.
    assert counts["face_unpaired"]["count"] == 0, counts


def test_two_steel_lines_make_nothing():
    primaries = [_seg("a_bu_steel_e", 46320.0, 3470.0, 13330.0, pid="P30")]
    partners = [_seg("a_bu_steel_e", 46520.0, 3470.0, 13330.0, pid="P31")]
    walls, counts = _facade_walls(primaries, [], ROLES, partners)
    assert walls == [], walls
    assert counts["face_unpaired"]["count"] == 0, counts


def test_two_partners_make_one_wall_and_the_other_is_counted_not_built():
    primaries = [_seg("a_bu_drywall_s", 46520.0, 3470.0, 13330.0, pid="P40")]
    partners = [_seg("a_bu_steel_e", 46320.0, 3470.0, 13330.0, pid="P41"),
                _seg("a_bu_glass_s", 46240.0, 3470.0, 13330.0, pid="P42")]
    walls, counts = _facade_walls(primaries, [], ROLES, partners)
    assert len(walls) == 1, walls
    assert walls[0]["thickness"] == 200.0, walls[0]
    assert counts["partner_alternatives_dropped"] == 1, counts
