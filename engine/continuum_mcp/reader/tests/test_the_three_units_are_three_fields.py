"""Declared, resolved and output are three different units, and the factor follows the resolved one.

"effective" was read by two people as two different things - the unit the file declares and the unit
the output is written in - and a drawing whose unit could not be resolved was labelled as if it had
been. Three fields, each with its own name, and the factor says which one it came from.
"""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from continuum_mcp.reader.model import open_drawing  # noqa: E402

METRES = Path("/downloads/26-3-fb5024a9.dxf")
REBAR = Path("/downloads/Column.dwg")


def test_a_resolved_drawing_says_what_it_resolved_to():
    unit = open_drawing(METRES).meta["unit"]
    assert unit["declared_input_unit"] == "m"
    assert unit["resolved_input_unit"] == "m"
    assert unit["output_unit"] == "mm"
    assert unit["factor_to_mm"] == 1000.0
    assert unit["resolution"].startswith("resolved from the drawing")


def test_a_drawing_with_no_walls_is_resolved_from_its_sizes():
    """Column is a rebar detail: no unit makes walls, and the sizes decide before walls exist.

    The wall test cannot run first - walls are built in the resolved unit - so a resolver that
    needs walls is a circle, and the circle closed by silently applying the declared inches and
    reporting a rebar table as 4.4 km of building.
    """
    if not REBAR.exists():
        pytest.skip("sample not on this machine")
    drawing = open_drawing(REBAR)
    unit = drawing.meta["unit"]
    assert unit["declared_input_unit"] == "inch"
    assert unit["resolved_input_unit"] == "mm"
    assert unit["factor_to_mm"] == 1.0
    assert unit["resolution_evidence"] == "dimensions"
    assert unit["confirmed_by_walls"] is False
    # And the box is the table's own size, not 25.4 times it.
    assert drawing.meta["span_m"] == pytest.approx(173.73, abs=0.1)


def test_the_factor_matches_the_unit_it_came_from():
    for path, expected in ((METRES, 1000.0), (REBAR, 25.4)):
        if not path.exists():
            continue
        unit = open_drawing(path).meta["unit"]
        resolved = unit["resolved_input_unit"]
        if resolved is None:
            # Unresolved: the factor is the declared unit's, and the text says so.
            assert unit["factor_to_mm"] == expected
            assert "unresolved" in unit["resolution"]
        else:
            assert {"mm": 1.0, "cm": 10.0, "m": 1000.0, "inch": 25.4, "ft": 304.8}[resolved] \
                == unit["factor_to_mm"]
