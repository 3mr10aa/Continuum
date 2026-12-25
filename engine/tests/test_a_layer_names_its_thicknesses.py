"""The layer names the thicknesses it uses; the fallback range is the last resort, not the rule.

A layer that carries three 200 mm walls, three 600 mm walls, three pairs of drafting lines 35 mm
apart and one pair of faces 2,260 mm apart has two thicknesses and two artefacts. A band drawn
from the thinnest supported gap to the thickest was rejected whole on this layer, and the walls
fell back to a fixed 40-610 mm range - which then invented a 400 mm wall out of a gap that is
nothing but space between two walls.

The values are guarded one at a time: a partition under 50 mm is a drafting artefact and a wall
over a metre is the distance between two walls, so both are dropped and the 200 and the 600 stay.
"""
from pathlib import Path

from continuum_mcp.reader import build_model

FIXTURE = Path(__file__).parent / "fixtures" / "layer_thicknesses.dxf"


def _plan():
    _built, _drawing, plan = build_model(str(FIXTURE), keep=True)
    return plan


def test_the_walls_carry_the_thicknesses_the_layer_repeats_and_nothing_else():
    plan = _plan()
    assert sorted({w["thickness"] for w in plan["walls"]}) == [200.0, 600.0], (
        [(w["id"], w["thickness"]) for w in plan["walls"]])
    # Six walls: three at 200 mm and three at 600 mm. The 35 mm double lines and the 2,260 mm gap
    # between two faces are not walls, and a fallback range would have made one out of the gap.
    assert len(plan["walls"]) == 6, [(w["id"], w["thickness"]) for w in plan["walls"]]
