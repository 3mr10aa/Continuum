"""The unit's name and its factor say one thing, and the guard runs on the real path.

museum-1's record said `resolved_input_unit: ft` beside `factor_to_mm: 1000.0`: a foot is 304.8,
so the name and the number described different units in the same sentence. The name is now taken
from the factor that was applied, and the unit that was chosen but not applied is kept beside it.

The size guard is tested through `open_drawing`, not through its own function: a guard that exists
in a function nobody calls is not a guard, and the way to show it runs is to read the file the
wrong unit produced and see the refusal.
"""

import pytest


@pytest.mark.needs_drawing("museum-binary")
def test_the_name_of_the_unit_is_the_one_the_factor_applies(drawing_path):
    from continuum_mcp.reader import open_drawing
    from continuum_mcp.reader.drawing import _unit_name

    unit = open_drawing(str(drawing_path)).meta["unit"]
    assert unit["resolved_input_unit"] == _unit_name(unit["factor_to_mm"])
    assert unit["resolved_input_unit"] == "m"


@pytest.mark.needs_drawing("museum-binary")
def test_the_size_guard_runs_on_the_path_that_reads_the_file(drawing_path):
    from continuum_mcp.reader import open_drawing

    meta = open_drawing(str(drawing_path)).meta
    assert meta["span_m"] is None
    assert "unit_unresolved" in meta["unit_unresolved"]
    assert meta["span_m_if_the_unit_were_right"] is not None


@pytest.mark.needs_drawing("museum-binary")
def test_the_size_comes_from_a_percentile_box_and_says_how_many_points_it_left_out(drawing_path):
    from continuum_mcp.reader import open_drawing

    method = open_drawing(str(drawing_path)).meta["extent_method"]
    assert "percentile" in method["method"]
    assert method["points_outside"] > 0
    assert method["max_point_mm"] > method["box_mm"][0]
