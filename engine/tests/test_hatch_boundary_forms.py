"""A fill's boundary is read in both forms DXF writes it, and both give the same lines.

A HATCH boundary path is either a polyline (92 has bit 2: 93 counts vertices, each a 10/20 pair
with its bulge) or a set of edges (93 counts edges, each written 72 for its type, then 10/20 and
11/21 for a line). The reader took every path for the polyline form, so on an edge-form boundary
it read the edge type 72 as a bulge and stopped at the first 11/21 - and a perfectly good fill
came out with its region and none of its lines. An ezdxf-written ANSI31 hatch on a plain
rectangle was exactly that case: 2 regions, 0 lines.

The two records below are the same 100 x 60 rectangle with the same pattern, written once each
way, so the property is arithmetic and not a matter of taste: the same boundary and the same
pattern must give the same number of lines. 35 is what ANSI31 at scale 1 gives on this rectangle.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _hatch(edges: bool) -> str:
    """One HATCH record on a 100 x 60 rectangle, as an edge path or as a polyline path."""
    pattern = ["78", "1", "53", "45.0", "43", "0.0", "44", "0.0",
               "45", "-2.2450640303", "46", "2.2450640303", "79", "0"]
    if edges:
        path = ["92", "1", "93", "4"]
        for (x0, y0), (x1, y1) in (((0, 0), (100, 0)), ((100, 0), (100, 60)),
                                   ((100, 60), (0, 60)), ((0, 60), (0, 0))):
            path += ["72", "1", "10", str(x0), "20", str(y0), "11", str(x1), "21", str(y1)]
    else:
        path = ["92", "3", "72", "0", "73", "1", "93", "4",
                "10", "0", "20", "0", "10", "100", "20", "0",
                "10", "100", "20", "60", "10", "0", "20", "60"]
    head = ["0", "HATCH", "8", "A-FILL", "2", "ANSI31", "70", "0", "71", "0",
            "91", "1"] + path + ["97", "0", "75", "1", "76", "1", "52", "0.0",
                                  "41", "1.0", "77", "0"] + pattern + ["98", "0"]
    return "\n".join(head) + "\n"


def _read(text: str):
    from continuum_mcp.programs.unified import dxf_reader as reader

    handle = tempfile.NamedTemporaryFile("w", suffix=".dxf", delete=False)
    try:
        handle.write("0\nSECTION\n2\nENTITIES\n" + text + "0\nENDSEC\n0\nEOF\n")
        handle.close()
        return reader.read_dxf(handle.name)
    finally:
        if not handle.closed:
            handle.close()
        os.unlink(handle.name)


def _lines(drawing) -> int:
    return sum(1 for entity in drawing["entities"] if entity["type"] == "hatch_line")


def test_a_polyline_boundary_gives_the_patterns_lines():
    assert _lines(_read(_hatch(edges=False))) == 35


def test_an_edge_boundary_gives_the_same_lines_as_the_polyline_form():
    # The defect this test exists for: 0 lines from the edge form, 35 from the polyline form,
    # on the same rectangle. A difference here is a boundary the reader cannot follow.
    assert _lines(_read(_hatch(edges=True))) == _lines(_read(_hatch(edges=False))) == 35
