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


def test_an_unresolved_drawing_says_so_and_names_the_factor_it_used():
    """Column is a rebar detail: no unit makes walls, so the resolution fails and must say so."""
    if not REBAR.exists():
        pytest.skip("sample not on this machine")
    unit = open_drawing(REBAR).meta["unit"]
    assert unit["declared_input_unit"] == "inch"
    assert unit["resolved_input_unit"] is None
    assert unit["factor_to_mm"] == 25.4
    assert unit["resolution"].startswith("unresolved")
    assert "declared unit was applied" in unit["resolution"]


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
