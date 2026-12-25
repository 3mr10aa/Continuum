"""A wall count that does not say which walls it counted is one number answering two questions.

26-3's walls are 180 inside the building and 40 on its envelope, and one of the envelope walls is
43,050 mm. "220 walls" cannot be told apart from a plan whose 220 walls are all inside it, and a
facade wall is a different thing to build than an interior one.
"""
from pathlib import Path

from continuum_mcp.core_geometry import read_drawing

CANONICAL = Path("/downloads/26-3.dwg")


def _read():
    return read_drawing(str(CANONICAL))


def test_the_wall_count_is_split_and_the_parts_add_up_to_it():
    model = _read()
    counts = model["counts"]
    interior = counts["interior_walls"]
    facade = counts["facade_walls"]
    # The total counts the curved wall as well: it was in the number before the split and it
    # stays in it, or the number moves by one for a reason nobody reading it can see.
    assert interior["count"] + facade["count"] + counts["curved_walls"] == counts["walls_total"], counts
    assert counts["walls_total"] == counts["walls"] + counts["curved_walls"], counts
    assert abs(interior["length_mm"] + facade["length_mm"]
               - counts["walls_total_length_mm"]) <= 0.2, counts
    assert abs(counts["walls_total_length_mm"] - counts["walls_length_mm"]) <= 0.2, counts
    # Both parts are real on this drawing, so neither can be zero by a rule that put everything
    # in one bucket: a split that always answers 220 and 0 answers nothing.
    assert interior["count"] > 0 and facade["count"] > 0, counts
    assert interior["length_mm"] > 0 and facade["length_mm"] > 0, counts
