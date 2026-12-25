"""A rectangular wall's centreline, and the rule that holds for every four-cornered band.

The footprints here are generated from a length, a thickness, a shear and a taper, so the
answer is known before the code is asked: a band 4,000 mm long and 200 mm thick encloses
800,000 mm2 whether it is a rectangle or sheared into a parallelogram, and a trapezoid that
tapers from 200 mm to 400 mm over 4,000 mm encloses 1,200,000 mm2 and has a mean thickness of
300 mm.

Written because the pairing rule that came before it paired the diagonals of a rectangle - both
diagonals meet at the centre - so a model wall measured 0 mm long and 440 m thick on
ifc43-infra-bridge and every wall in that file was taken out as a "pier". The area check at the
bottom is the one that makes the rule falsifiable: the area the centreline and the thickness
describe has to be the area the ring encloses.
"""

import math

from continuum_mcp.reader.plan import _quad_path, _wall_path


def quad(length: float, thickness: float, shear: float = 0.0, taper: float = 0.0):
    """A closed four-cornered footprint, in millimetres, wound the way a solid's face is.

    `shear` slides the far cap along the wall's length (a parallelogram), `taper` widens the
    far cap (a trapezoid). With both at zero it is a rectangle, which is the shape the rule
    that came before this one could not measure.
    """
    near_start, near_end = (0.0, 0.0), (length, 0.0)
    far_end = (length + shear, thickness + taper)
    far_start = (shear, thickness)
    ring = [near_start, near_end, far_end, far_start]
    return ring + [ring[0]]


def shoelace(ring):
    """The area the ring encloses, computed here rather than taken from the module under test."""
    total = 0.0
    for index, point in enumerate(ring[:-1]):
        following = ring[index + 1]
        total += point[0] * following[1] - following[0] * point[1]
    return abs(total) / 2.0


def measure(ring):
    path, thickness = _quad_path(ring[:-1])
    length = math.hypot(path[1][0] - path[0][0], path[1][1] - path[0][1])
    return path, length, thickness


def test_a_rectangle_is_measured_along_its_length_not_across_its_diagonals():
    path, length, thickness = measure(quad(4000.0, 200.0))
    assert round(length, 3) == 4000.0
    assert round(thickness, 3) == 200.0
    # The two ends of the centreline, in whichever order the caps were met.
    assert sorted(path) == [(0.0, 100.0), (4000.0, 100.0)]


def test_a_sheared_band_is_the_same_wall_as_the_rectangle_it_came_from():
    """A parallelogram 4,000 by 200 is 4,000 long and 200 thick, sheared or not."""
    _path, length, thickness = measure(quad(4000.0, 200.0, shear=600.0))
    assert round(length, 3) == 4000.0
    assert round(thickness, 3) == 200.0


def test_a_tapered_wall_carries_its_mean_thickness():
    """200 mm at one cap and 400 mm at the other: area over length is the mean thickness, and
    that is the only single thickness a tapered wall has.

    It is 299.9 and not 300.0 because the centreline runs cap midpoint to cap midpoint, and on
    a taper those two midpoints are not 4,000 apart - they are 4,001.25, so the area divides by
    a slightly longer length. Both numbers are printed here rather than rounded into agreement.
    """
    _path, length, thickness = measure(quad(4000.0, 200.0, taper=200.0))
    assert round(length, 2) == 4001.25
    assert round(thickness, 1) == 299.9


def test_a_square_names_the_side_as_both_length_and_thickness():
    _path, length, thickness = measure(quad(1000.0, 1000.0))
    assert round(length, 3) == 1000.0
    assert round(thickness, 3) == 1000.0


def test_the_area_the_rule_reports_is_the_area_the_ring_encloses():
    """The check that makes the rule falsifiable: length x thickness = the ring's own area."""
    for ring in (quad(4000.0, 200.0), quad(4000.0, 200.0, shear=600.0),
                 quad(4000.0, 200.0, taper=200.0), quad(1000.0, 1000.0),
                 quad(12000.0, 240.0, shear=-1500.0, taper=60.0)):
        _path, length, thickness = measure(ring)
        assert round(length * thickness, 3) == round(shoelace(ring), 3)


def test_wall_path_itself_uses_the_rule_for_a_four_cornered_outline():
    """The wiring, not just the rule: this is the test that fails if the branch is removed.

    Written after a mutation of that branch passed every test in this file, because they called
    `_quad_path` directly - a check that passes when its subject is removed is the same disease
    as a count that matches by luck.
    """
    path, thickness = _wall_path(quad(4000.0, 200.0))
    length = math.hypot(path[1][0] - path[0][0], path[1][1] - path[0][1])
    assert round(length, 3) == 4000.0
    assert round(thickness, 3) == 200.0
