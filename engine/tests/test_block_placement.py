"""A block is placed, not counted: the same geometry, by the same code, in both readers.

A real drawing keeps most of its linework in block definitions and places it with an INSERT.
On Amr's own file 857 of 1,081 shapes sit inside blocks, and the page came back with one
rectangle while the route's own numbers said ten walls. The cause was one line in each reader:
the page's `read_dxf` walked the ENTITIES section and stopped, and the tool's `dxf_geometry`
counted the block definitions and handed on the bare placements.

These tests hold both readers to the same arithmetic on one file: two walls and a door, drawn
inside two blocks, placed three times - once straight, once turned 90 degrees and scaled 2.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.drawing.dwg_route import dxf_geometry  # noqa: E402
from continuum_mcp.programs.autodesk.tools.dxf import read_dxf  # noqa: E402
from continuum_mcp.programs.autodesk.tools.model import recognize  # noqa: E402


def _block(name: str, ents: list[str]) -> list[str]:
    return ["0", "BLOCK", "8", "0", "2", name, "70", "0", "10", "0", "20", "0", "30", "0",
            "3", name] + ents + ["0", "ENDBLK", "8", "0"]


WALL = ["0", "LINE", "8", "0", "10", "0", "20", "0", "11", "3000", "21", "0",
        "0", "LINE", "8", "0", "10", "0", "20", "200", "11", "3000", "21", "200"]
DOOR = ["0", "LINE", "8", "0", "10", "0", "20", "0", "11", "900", "21", "0"]


def _drawing() -> str:
    lines = ["0", "SECTION", "2", "HEADER", "9", "$INSUNITS", "70", "4", "0", "ENDSEC",
             "0", "SECTION", "2", "BLOCKS"]
    lines += _block("WALLPAIR", WALL)
    lines += _block("DOOR", DOOR)
    lines += ["0", "ENDSEC", "0", "SECTION", "2", "ENTITIES",
              # one placement, straight
              "0", "INSERT", "8", "A-WALL", "2", "WALLPAIR", "10", "1000", "20", "1000",
              "41", "1", "42", "1", "50", "0",
              # the same block turned a quarter turn and doubled: the transform has to show
              "0", "INSERT", "8", "A-WALL", "2", "WALLPAIR", "10", "8000", "20", "1000",
              "41", "2", "42", "2", "50", "90",
              "0", "INSERT", "8", "A-DOOR", "2", "DOOR", "10", "1200", "20", "1000",
              "41", "1", "50", "0",
              "0", "ENDSEC", "0", "EOF"]
    return "\n".join(lines) + "\n"


def _written(tmp_path) -> Path:
    path = tmp_path / "blocks.dxf"
    path.write_text(_drawing(), encoding="utf-8")
    return path


def test_the_page_reader_places_the_block_and_finds_the_walls_inside_it(tmp_path):
    read = read_dxf(str(_written(tmp_path)))

    # The placements alone recognise nothing: this is the drawing Amr's file became, one
    # rectangle's worth of linework and zeros in the header.
    placements_only = [e for e in read["entities"] if not e.get("from_block")]
    before = recognize(placements_only)
    assert (len(before["walls"]), len(before["openings"])) == (0, 1), before

    after = recognize(read["entities"])
    assert len(after["walls"]) == 2, after["walls"]
    assert len(after["openings"]) == 1, after["openings"]
    straight, turned = sorted(after["walls"], key=lambda w: w["start"][0])
    # The straight placement: 200 thick, 3000 long, at the insertion point.
    assert straight["start"] == [1000.0, 1100.0] and straight["end"] == [4000.0, 1100.0], straight
    assert straight["thickness"] == 200.0
    # The turned one: the quarter turn makes it run in y, and the scale of 2 doubles the
    # thickness to 400. A transform that was not applied would have put it in x, at 200.
    assert turned["start"][0] == turned["end"][0], turned
    assert abs(turned["end"][1] - turned["start"][1]) == 6000.0, turned
    assert turned["thickness"] == 400.0, turned

    assert read["block_stats"]["inserts"] == 3
    assert read["block_stats"]["expanded"] == 3
    assert read["block_stats"]["missing"] == 0


def test_the_tool_route_places_them_with_the_same_code(tmp_path):
    """The numbers either side of this change, on this file.

    Before: elements 3, geometry 3 - three bare INSERTs, no linework, and block_elements 3
    counting the definitions it never placed. After: elements 8, geometry 8 - the three
    placements plus the five shapes they bring in - and block_elements still 3, because it
    counts definitions and always did.
    """
    g = dxf_geometry(str(_written(tmp_path)))
    assert g["elements"] == 8, g["elements"]
    assert g["geometry_count"] == 8, g["geometry_count"]
    assert g["block_elements"] == 3, g["block_elements"]
    lines = [e for e in g["drawable"] if e["type"] == "LINE"]
    assert len(lines) == 5, lines
    # The turned placement's two lines run in y, 400 apart: rotation and scale both applied.
    turned = [e for e in lines if e["points"][0][0] == e["points"][1][0] and e["points"][0][0] > 7000]
    assert len(turned) == 2, lines
    xs = sorted(e["points"][0][0] for e in turned)
    assert xs[1] - xs[0] == 400.0, xs


def test_a_block_that_places_itself_is_not_followed_forever(tmp_path):
    path = tmp_path / "loop.dxf"
    path.write_text("\n".join(
        ["0", "SECTION", "2", "BLOCKS"] + _block("LOOP", ["0", "INSERT", "8", "0", "2", "LOOP",
                                                          "10", "0", "20", "0"])
        + ["0", "ENDSEC", "0", "SECTION", "2", "ENTITIES",
           "0", "INSERT", "8", "0", "2", "LOOP", "10", "5", "20", "5",
           "0", "ENDSEC", "0", "EOF"]) + "\n", encoding="utf-8")
    read = read_dxf(str(path))
    assert read["block_stats"]["too_deep"] >= 1, read["block_stats"]


def test_a_line_has_two_ends_and_a_drawing_makes_walls():
    """The chain the chat needs: read a drawing, build a model from what was read.

    A LINE came out of the walker with one point - the second end was read into x2/y2 and never
    put where a reader looks - so `geometry_to_model` paired nothing and a drawing of 22 lines
    produced zero walls. And the two tools disagreed on the field name: the inspect answer says
    `points`, the builder read `pts`, so every caller had to rename it by hand.
    """
    from continuum_mcp.programs.autodesk.tools.server import geometry_to_model

    sample = (Path(__file__).resolve().parents[1]
              / "continuum_mcp" / "programs" / "autodesk" / "examples" / "sample_plan.dxf")
    got = dxf_geometry(str(sample))
    lines = [e for e in got["entities"] if e.get("type") == "LINE"]
    assert lines, "the sample has lines"
    for line in lines:
        assert len(line.get("points") or []) == 2, line

    # No renaming between the two: the reader's own answer goes straight into the builder.
    model = geometry_to_model(entities=got["entities"])
    assert model["summary"]["walls"] > 0, model["summary"]
    assert model["summary"]["openings"] > 0, model["summary"]


# The name of an element is the file's own handle, and inside a block it is the block's name
# and then the child's. Dropping group 5 made every entity anonymous, so a shape could not be
# followed from the file to the screen; composing the name at four different sites is how two
# readers ended up naming the same shape two ways. These tests hold both to one name.
_HANDLED = ["0", "SECTION", "2", "HEADER", "9", "$INSUNITS", "70", "4", "0", "ENDSEC",
            "0", "SECTION", "2", "BLOCKS",
            "0", "BLOCK", "8", "0", "2", "PART", "70", "0", "10", "0", "20", "0", "30", "0",
            "3", "PART",
            "0", "LINE", "5", "AA1", "8", "0", "10", "0", "20", "0", "11", "500", "21", "0",
            "0", "LINE", "5", "AA2", "8", "0", "10", "0", "20", "300", "11", "500", "21", "300",
            "0", "ENDBLK", "8", "0",
            "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES",
            "0", "INSERT", "5", "C1", "8", "L", "2", "PART", "10", "0", "20", "0",
            "0", "INSERT", "5", "C2", "8", "L", "2", "PART", "10", "4000", "20", "0",
            "0", "LINE", "5", "M1", "8", "L", "10", "0", "20", "900", "11", "4000", "21", "900",
            "0", "LINE", "5", "M2", "8", "L", "10", "0", "20", "1200", "11", "4000", "21", "1200",
            "0", "LINE", "5", "M3", "8", "L", "10", "0", "20", "1500", "11", "4000", "21", "1500",
            "0", "LINE", "5", "M4", "8", "L", "10", "0", "20", "1800", "11", "4000", "21", "1800",
            "0", "LINE", "5", "M5", "8", "L", "10", "0", "20", "2100", "11", "4000", "21", "2100",
            "0", "ENDSEC", "0", "EOF"]


def _handled(tmp_path) -> Path:
    path = tmp_path / "handled.dxf"
    path.write_text("\n".join(_HANDLED) + "\n", encoding="utf-8")
    return path


def test_every_entity_keeps_the_handle_the_file_wrote(tmp_path):
    from continuum_mcp.programs.autodesk.tools.dxf import _pairs

    path = _handled(tmp_path)
    written = {v.strip() for c, v in _pairs(path.read_text(encoding="utf-8")) if c == "5"}
    read = read_dxf(str(path))
    entities = read["entities"]
    assert entities, "the drawing has entities"
    anonymous = [e for e in entities if not e.get("handle")]
    assert not anonymous, f"every entity carries the file's own handle, not {anonymous}"
    # Ten of them, read against the raw file: a handle here is the same string the file wrote.
    sample = entities[:10]
    assert len(sample) == 10, len(entities)
    for entity in sample:
        for part in str(entity["handle"]).split("/"):
            assert part in written, f"{part} is not a handle the file wrote"

    handles = [e["handle"] for e in entities]
    assert len(handles) == len(set(handles)), handles
    # The child of a block is named by the block it was placed from: two placements of one
    # block give two names, and neither of them is the child's handle on its own.
    assert "C1/AA1" in handles, handles
    assert "C2/AA1" in handles, handles
    assert "M1" in handles, handles


def test_the_two_readers_give_the_same_block_entity_the_same_name(tmp_path):
    from continuum_mcp.reader import build_model

    path = _handled(tmp_path)
    analyzed = {e["handle"] for e in read_dxf(str(path))["entities"] if "/" in str(e.get("handle"))}
    model, reader, _plan = build_model(str(path), keep=True)
    drawn = {str(p.get("handle")) for p in reader.prims if p.get("type") != "hatch_line"}
    missing = analyzed - drawn
    assert not missing, f"the analyzer names these inside blocks and the reader does not: {missing}"
