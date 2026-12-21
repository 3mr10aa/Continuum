"""`dwg.inspect` -> `geometry_to_model`, with nothing mapped by hand.

This is the chain a person asks for in one sentence and a model runs in two calls: look at the
drawing, then build the model from what you looked at. It was broken in three places, and each
one alone was enough to produce zero walls:

1. `dwg_route.dxf_geometry` read a LINE's second endpoint (group codes 11/21) into `x2`/`y2` and
   left `points` holding the start only - half a line, so no parallel pair could ever be found.
2. `dwg_route._from_reader_shape` dropped `x2`/`y2` on the way back from the block explosion, so
   in any drawing that carries block definitions - which is every real drawing - the end of every
   line was gone before anything could read it.
3. `dwg.inspect` answered in `points` while the recogniser asked in `pts`, so the honest chain was
   a `KeyError: 'pts'` rather than a model.

Measured before the fix, on the same two files: `two_walls.dxf` -> KeyError straight through, and
`walls = 0` with the rename alone; `sample_plan.dxf` -> KeyError straight through. Measured after:
`two_walls.dxf` -> 2 walls, `sample_plan.dxf` -> 5 walls, with no mapping anywhere.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SAMPLE_PLAN = (Path(__file__).resolve().parents[1] / "continuum_mcp" / "programs" / "autodesk"
               / "examples" / "sample_plan.dxf")


def inspect(path: Path) -> dict:
    from continuum_mcp.drawing import call_drawing_tool
    return call_drawing_tool("dwg.inspect", {"dwg_path": str(path)})


def build(geometry: list) -> dict:
    """The tool exactly as a chat request calls it: through the program's own dispatch.

    `geometry_to_model` is declared a mutation by the program itself - it builds a model and can
    save one - so the first call comes back as questions. That is the gate doing its job, and it
    is part of the chain: the person's answer is what runs it.
    """
    from continuum_mcp.programs.autodesk import gate
    asked = gate.dispatch("geometry_to_model", {"entities": geometry})
    if asked.get("status") != "needs_answers":
        return asked
    answers = {question["id"]: True for question in asked.get("questions") or []}
    return gate.dispatch("geometry_to_model", {"entities": geometry},
                         ticket=str(asked.get("ticket") or ""), answers=answers)


def test_every_line_arrives_with_both_of_its_ends():
    got = inspect(FIXTURES / "two_walls.dxf")
    lines = [item for item in got["geometry"] if item["type"] == "LINE"]
    assert len(lines) == 4
    for line in lines:
        assert len(line["pts"]) == 2, line
    assert lines[0]["pts"] == [[0.0, 0.0], [5000.0, 0.0]]


def test_the_two_calls_are_a_chain_and_not_a_translation():
    """No rename, no adapter, no hand-written mapping: the inspect output is the model input."""
    got = inspect(FIXTURES / "two_walls.dxf")
    out = build(got["geometry"])
    assert out["summary"]["walls"] == 2, out["summary"]
    assert out["model"]["walls"][0]["thickness"] == 200.0


def test_a_drawing_that_carries_blocks_keeps_its_geometry():
    """The normal case, and the one the block round trip used to empty."""
    got = inspect(SAMPLE_PLAN)
    assert got["status"] == "ok"
    out = build(got["geometry"])
    assert out["summary"]["walls"] >= 1, out["summary"]


def test_the_surface_speaks_one_name():
    """`pts` everywhere the model can see, and no `points` left on the drawing surface."""
    for path in (FIXTURES / "two_walls.dxf", SAMPLE_PLAN):
        for item in inspect(path)["geometry"]:
            assert "pts" in item, item
            assert "points" not in item, item
