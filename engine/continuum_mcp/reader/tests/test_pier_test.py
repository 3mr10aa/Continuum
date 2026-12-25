"""The pier test runs on every wall, and a wall it cannot measure is counted, not dropped.

Written after `ifc43-infra-bridge-c4cb697e.ifc` stopped the whole IFC path on 24 December 2026
with `KeyError: 'length'`: the pier test read `wall["length"]`, and a wall read out of a model
carries a `path`, not a length. A curved wall carries neither, so the same line would have
stopped any DXF that has one.

Three shapes, three answers, and the arithmetic is printed in each assertion so a reader can
check it: a straight wall (start/end), a model wall (path), a curved wall (radius and sweep,
no length at all).
"""

from continuum_mcp.reader.plan import _split_piers, _wall_length

#: 3,000 long and 200 thick: 15 x its thickness, a wall by any reading.
STRAIGHT = {"id": "W1", "start": [0.0, 0.0], "end": [3000.0, 0.0], "thickness": 200.0}
#: A wall out of a model: no start, no end, a centreline that turns. 1,500 + 1,200 = 2,700 long.
PATH_WALL = {"id": "W2", "thickness": 200.0,
             "path": [[0.0, 0.0], [1500.0, 0.0], [1500.0, 1200.0]]}
#: The same shape, short: 700 long and 600 thick is 1.17 x its thickness, a pier.
PATH_PIER = {"id": "W3", "thickness": 600.0, "path": [[0.0, 0.0], [700.0, 0.0]]}
#: A curved wall: a radius, an inner and an outer face, a count of arcs - and no length.
CURVED = {"id": "W4", "center": [0.0, 0.0], "radius": 1000.0, "r_inner": 900.0,
          "r_outer": 1100.0, "thickness": 200.0, "arcs": 3}
#: A wall with a thickness and no geometry at all. Nothing to measure, nothing to drop.
BARE = {"id": "W5", "thickness": 200.0}


def test_a_wall_read_from_a_model_is_measured_along_its_path():
    assert _wall_length(PATH_WALL) == 2700.0
    assert _wall_length(PATH_PIER) == 700.0


def test_a_straight_wall_is_measured_from_its_two_ends():
    assert _wall_length(STRAIGHT) == 3000.0


def test_a_curved_wall_has_no_length_and_is_reported_as_unmeasured():
    assert _wall_length(CURVED) is None
    assert _wall_length(BARE) is None


def test_the_pier_test_does_not_stop_on_a_wall_it_cannot_measure():
    """The exact shape of the 24 December failure: a wall with a thickness and no length."""
    kept, piers, unmeasured = _split_piers([STRAIGHT, PATH_WALL, PATH_PIER, CURVED, BARE])
    assert [w["id"] for w in piers] == ["W3"]
    assert [w["id"] for w in kept] == ["W1", "W2", "W4", "W5"]
    assert [w["id"] for w in unmeasured] == ["W4", "W5"]


def test_every_wall_is_either_kept_taken_or_counted():
    """No wall leaves the model silently: kept + taken = what went in, unmeasured is a subset."""
    walls = [STRAIGHT, PATH_WALL, PATH_PIER, CURVED, BARE]
    kept, piers, unmeasured = _split_piers(walls)
    assert len(kept) + len(piers) == len(walls)
    assert set(w["id"] for w in unmeasured) <= set(w["id"] for w in kept)
