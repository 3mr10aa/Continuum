"""A curtain wall is one surface per stack, not one pane per pair of lines.

On 26-3 the building's outside is a curtain wall drawn on steel, aluminium and glass layers:
3,944 primitives in stacks of five parallel lines - glazing, mullion, steel, insulation,
facing. The reader paired wall faces only, so the envelope became no element at all and the
3D showed four corner room blocks inside a floor the size of the whole plan. The obvious fix -
call those layers walls - is worse: five lines pair into ten panes, and the building wears ten
skins. These tests hold the rule that reads a stack as one surface, and that joins the pieces a
drafter draws each line in.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.reader.drawing import open_drawing, layer_role  # noqa: E402
from continuum_mcp.reader import plan as plan_module  # noqa: E402


def _line(layer: str, a, b) -> list[str]:
    return ["0", "LINE", "8", layer,
            "10", str(a[0]), "20", str(a[1]), "30", "0",
            "11", str(b[0]), "21", str(b[1]), "31", "0"]


def _facade_drawing(tmp_path, pieces: int = 2) -> Path:
    """One side of a curtain wall: three parallel lines, each drawn in `pieces` pieces."""
    ents: list[str] = []
    for offset in (0, 100, 200):
        step = 12000 // pieces
        for i in range(pieces):
            ents += _line("A-GLASS", (i * step, offset), ((i + 1) * step, offset))
    header = ["0", "SECTION", "2", "HEADER", "9", "$INSUNITS", "70", "4", "0", "ENDSEC"]
    tables = ["0", "SECTION", "2", "TABLES", "0", "TABLE", "2", "LAYER"]
    for name in ("A-GLASS",):
        tables += ["0", "LAYER", "2", name, "70", "0", "62", "7", "6", "CONTINUOUS"]
    tables += ["0", "ENDTAB", "0", "ENDSEC"]
    body = ["0", "SECTION", "2", "ENTITIES"] + ents + ["0", "ENDSEC", "0", "EOF"]
    path = tmp_path / "facade.dxf"
    path.write_text("\n".join(header + tables + body) + "\n", encoding="utf-8")
    return path


def test_the_glass_layer_is_named_for_glass_and_not_for_walls(tmp_path):
    drawing = open_drawing(str(_facade_drawing(tmp_path)))
    assert layer_role("A-GLASS") == "glass"
    assert "A-GLASS" not in {n for n, v in drawing.layers.items() if v.get("role") == "wall"}


def test_three_parallel_lines_are_one_surface_and_not_three(tmp_path):
    drawing = open_drawing(str(_facade_drawing(tmp_path)))
    facades = plan_module._facades(drawing, {"A-GLASS"})
    assert len(facades) == 1, f"a stack of three lines is one surface, got {len(facades)}"
    panel = facades[0]
    # The outermost line is the face: the stack runs 0..200 from the middle line at 100.
    assert panel["thickness"] == 200.0
    assert panel["length"] == 12000.0
    assert panel["start"][1] == 200.0 and panel["end"][1] == 200.0
    assert panel["form"] == "curtain_wall"


def test_the_pieces_a_line_is_drawn_in_are_joined_before_the_stack_is_measured(tmp_path):
    """A drafter draws each line in pieces; the surface is the run, not the first piece."""
    one = plan_module._facades(open_drawing(str(_facade_drawing(tmp_path, pieces=1))), {"A-GLASS"})
    four = plan_module._facades(open_drawing(str(_facade_drawing(tmp_path, pieces=4))), {"A-GLASS"})
    assert len(one) == len(four) == 1
    assert one[0]["length"] == four[0]["length"] == 12000.0


def test_a_single_line_is_a_line_and_not_a_surface(tmp_path):
    drawing = open_drawing(str(_facade_drawing(tmp_path)))
    assert plan_module._facades(drawing, set()) == []
