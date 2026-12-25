"""A wall the layer's own thicknesses removed is named, in the list, with its geometry.

The fixture is 26-3's `a_bu_drywall_s` layer, written out as 940 lines and nothing else, plus
twenty dimension primitives because the fixed band is only read where the file says it is a
building. On the real drawing that layer loses sixteen bodies when its own thicknesses decide
what a wall is; the same sixteen come back here, which is what makes this a test of the rule and
not of one drawing.

The wall this file is named after is the 600 mm body 6,000 mm long at offset 21,000. Under the
fixed band it is a wall; under the layer's own thicknesses it is not; so it belongs in the list
of bodies that need a drawing decision, named by its layer, thickness, span and offset.
"""
import hashlib
from pathlib import Path

from continuum_mcp.reader import build_model

FIXTURE = Path(__file__).parent / "fixtures" / "a_wall_the_layer_thicknesses_took_away.dxf"
# The fixture, named by its content: 26-3's drywall layer as the reader read it.
FIXTURE_SHA256_12 = "26681145fe53"

THE_WALL = {"layer": "a_bu_drywall_s", "thickness_mm": 600.0, "length_mm": 6000.0,
            "offset_mm": 21000.0, "from_mm": 29700.0, "to_mm": 35700.0}


def _plan():
    _built, _drawing, plan = build_model(str(FIXTURE), keep=True)
    return plan


def test_the_fixture_is_the_file_this_test_names():
    assert hashlib.sha256(FIXTURE.read_bytes()).hexdigest()[:12] == FIXTURE_SHA256_12


def test_the_wall_is_gone_from_the_walls_and_named_in_the_list():
    plan = _plan()
    walls = plan["walls"]
    # 120 until the layer's own caps were allowed to widen its thickness list: this layer closes
    # on 100, 240, 290, 450, 500 and 740 mm, so seven of the sixteen bodies it used to take away
    # are walls again. The 600 mm body this file is named after closes on nothing, and it stays
    # out - the widening restores what the drawing shows, not what the list would like.
    assert len(walls) == 122, [(w["id"], w["layer"], w["thickness"]) for w in walls[:5]]
    # Not a wall in this reading, by the geometry the list gives it.
    for wall in walls:
        a, b = sorted((wall["start"][0], wall["end"][0]))
        off = (wall["start"][1] + wall["end"][1]) / 2.0
        assert not (abs(off - 21000.0) < 5.0 and abs(a - 29700.0) < 5.0 and abs(b - 35700.0) < 5.0), wall
    named = [w for w in plan["thickness_excluded"]
             if all(abs(w[k] - v) < 0.5 for k, v in THE_WALL.items() if k != "layer")
             and w["layer"] == THE_WALL["layer"]]
    assert len(named) == 1, [(w["layer"], w["thickness_mm"], w["offset_mm"]) for w in plan["thickness_excluded"]]
    assert named[0]["absent_from_this_reading"] is True


def test_every_body_the_rule_took_away_is_in_the_list_and_says_why():
    plan = _plan()
    assert plan["thickness_excluded_count"] == 9, plan["thickness_excluded_count"]
    # All nine are inside a plausible range of the layer's own values, so all sixteen are a
    # drawing decision and none is dismissed as not-a-wall.
    assert len(plan["thickness_needs_drawing_decision"]) == 9
    assert plan["thickness_not_a_wall_count"] == 0
    for body in plan["thickness_needs_drawing_decision"]:
        values = body["layer_thicknesses_mm"]
        assert values, body
        assert body["thickness_mm"] <= max(values) * 2.0, (body["thickness_mm"], values)
        assert body["question"], body
