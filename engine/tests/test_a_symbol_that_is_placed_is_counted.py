"""A symbol placed in an opening is counted as placed, and the link is the one that exists.

`symbols_placed` read 0 beside 119 door and window symbols that are placed in openings: the count
read `opening["symbol"]`, which exists and is empty, while the link was in `opening["leaves"]` -
the leaves are the symbols the opening was read from.
"""
from pathlib import Path

from continuum_mcp.core_geometry import read_drawing

CANONICAL = Path("/downloads/26-3.dwg")


def test_every_placed_symbol_is_counted_and_the_parts_add_up():
    read = read_drawing(str(CANONICAL))
    counts = read["counts"]
    assert counts["symbols_placed"] > 0, counts
    assert counts["symbols_placed"] == (counts["door_symbols_placed"]
                                        + counts["window_symbols_placed"]), counts
    assert counts["door_symbols_placed"] <= counts["door_symbols"], counts
    assert counts["window_symbols_placed"] <= counts["window_symbols_read"], counts
