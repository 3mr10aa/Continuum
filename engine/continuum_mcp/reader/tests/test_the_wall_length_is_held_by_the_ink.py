"""The walls' length is held by the ink, not by the pairing.

A wall in this drawing is two parallel lines, so the concrete layers' own linework gives a reference
without any of the reader's logic: 342 LINE records on the four concrete layers, 555,385.1 mm of ink.
Two lines per wall is 1,110,770.2 mm. The reading's total is 1,115,624.3 mm - 0.44% more, which is
the end caps and the curved wall.

That is an aggregate reference rather than an element-by-element one, and it is said so: the walls
are drawn as lines and not as closed polygons (only 28 closed polylines sit on the concrete layers,
none of them a wall), so there is no polygon count to match them against. What the ink can settle is
the total, and it settles it to within half a percent.
"""

import collections
import math

import pytest

pytestmark = pytest.mark.needs_drawing("26-3")


def _pairs(path):
    with open(path, "r", errors="ignore") as handle:
        lines = [line.rstrip("\r\n") for line in handle]
    for index in range(0, len(lines) - 1, 2):
        yield lines[index].strip(), lines[index + 1].strip()


def _records(path):
    record = {}
    for code, value in _pairs(path):
        if code == "0":
            if record:
                yield record
            record = {"0": value}
        else:
            record.setdefault(code, value)
    if record:
        yield record


@pytest.fixture
def concrete_ink(drawing_path):
    """Length of the LINE records on concrete layers, straight from the file."""
    total, count, layers = 0.0, 0, collections.Counter()
    for record in _records(str(drawing_path)):
        if record.get("0") != "LINE":
            continue
        layer = record.get("8", "")
        if "concrete" not in layer.lower():
            continue
        x1, y1 = float(record.get("10", 0)), float(record.get("20", 0))
        x2, y2 = float(record.get("11", 0)), float(record.get("21", 0))
        total += math.hypot(x2 - x1, y2 - y1) * 1000.0
        count += 1
        layers[layer.lower()] += 1
    return count, total, layers


def test_the_ink_on_the_concrete_layers_is_342_lines(concrete_ink):
    count, total, layers = concrete_ink
    assert count == 342
    assert total == pytest.approx(555385.1, abs=1.0)
    assert len(layers) == 4


def test_the_walls_are_twice_the_ink_to_within_half_a_percent(concrete_ink, drawing_path):
    """Two lines per wall: the total the reading gives is held by the drawing's own linework."""
    from continuum_mcp.reader.model import build_model

    _, ink, _ = concrete_ink
    counts = build_model(str(drawing_path))["counts"]
    total = counts["total_length_mm"]
    assert total == pytest.approx(1115624.3, abs=1.0)
    two_lines = ink * 2.0
    difference = abs(total - two_lines) / total
    assert difference < 0.005, (
        f"the reading's total is {total:.1f} mm and two lines per wall is {two_lines:.1f} mm, "
        f"{difference:.3%} apart: the end caps and the curved wall account for about half a percent")
