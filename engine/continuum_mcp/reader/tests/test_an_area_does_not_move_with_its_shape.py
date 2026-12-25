"""An area does not change when the shape is moved.

The reader summed the absolute cross product of each edge, so the sign that makes the terms
cancel was thrown away and the total depended on where the shape sat relative to the origin.
A 560 x 600 plate 19 m from the origin read 23.0 where its own area is 0.336, and the drawing's
fills came to 373,694.6 where the loops enclose 997.0. Nothing about the count was wrong, so no
count test caught it: the number was plausible and 147 times too large.

This is a property, not a value. A pinned area would be moved by whoever re-pinned it; a shape
that reads the same after being moved cannot be wrong about its own area.
"""

import pytest

from continuum_mcp.reader.plan import _loop_area

PLATE = [[(19.0, -20.7), (18.44, -20.7), (18.44, -21.3), (19.0, -21.3)]]


def _moved(loops, dx, dy):
    return [[(x + dx, y + dy) for x, y in loop] for loop in loops]


def test_a_rectangle_is_its_own_area():
    """560 x 600 mm is 0.336 in the drawing's units, and the number is that and not a fan."""
    assert _loop_area(PLATE) == pytest.approx(0.336, abs=1e-9)


@pytest.mark.parametrize("dx,dy", [(1000, 1000), (-1000, -1000), (0, 1000), (-5000, 250)])
def test_moving_the_shape_does_not_move_the_area(dx, dy):
    """The whole defect in one line: translate the loop and the area must not notice."""
    assert _loop_area(_moved(PLATE, dx, dy)) == pytest.approx(_loop_area(PLATE), abs=1e-9)


def test_a_clockwise_loop_has_the_same_area_as_an_anticlockwise_one():
    """The sign is taken once, at the end: a fill's loops come in either direction."""
    assert _loop_area([list(reversed(PLATE[0]))]) == pytest.approx(_loop_area(PLATE), abs=1e-9)


def test_two_loops_that_do_not_touch_add_up():
    """A fill with an island in it carries two loops, and the area is both of them."""
    other = _moved([[(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]], 0, 0)
    assert _loop_area(PLATE + other) == pytest.approx(_loop_area(PLATE) + 1.0, abs=1e-9)
