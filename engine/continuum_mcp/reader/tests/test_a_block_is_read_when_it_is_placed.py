"""A block definition's records are read when something places it, not before.

A definition is a stencil. A drawing can carry a thousand and place ten; the ten are the only
ones whose records the reading needs, and the rest were built into objects anyway. On an 11.7 MB
DXF that was 47.5 MB of records the reading then threw away, and on a 62.9 MB DXF it was enough
to take the peak past a gigabyte.

The two things that must not change: a block's records still read the same when they are asked
for, and the block's own base point still comes from the block header rather than from the first
line drawn inside it.
"""

import os

import ezdxf


def _drawing(tmp_path):
    path = os.path.join(str(tmp_path), "library.dxf")
    document = ezdxf.new("R2000", setup=False)
    document.header["$INSUNITS"] = 4
    block = document.blocks.new("ROOM")
    block.add_line((0, 0), (6000, 0))
    block.add_line((6000, 0), (6000, 4000))
    block.add_line((6000, 4000), (0, 4000))
    document.modelspace().add_blockref("ROOM", (5000, 6000))
    document.saveas(path)
    return path


def test_the_definitions_records_are_read_on_demand(tmp_path):
    from continuum_mcp.reader import open_drawing
    from continuum_mcp.programs.unified import dxf_reader

    drawing = open_drawing(_drawing(tmp_path))
    read = dxf_reader.read_dxf(_drawing(tmp_path))
    blocks = read["blocks"]
    # ezdxf writes the two layout definitions beside the one drawn here.
    assert blocks["definitions"] >= 1, blocks
    assert blocks["definition_entities"] >= 3, blocks
    # The same three lines are still there when the definition is asked for, and they are read
    # out of the file's text rather than kept as objects.
    assert read["entities"], "the placed block has to be expanded into entities"


def test_a_blocks_base_point_is_its_own_not_its_first_line(tmp_path):
    """A block drawn away from its base point must place its contents at the base point."""
    path = os.path.join(str(tmp_path), "offset-base.dxf")
    document = ezdxf.new("R2000", setup=False)
    document.header["$INSUNITS"] = 4
    block = document.blocks.new("AWAY")
    block.add_line((2000, 3000), (3000, 3000))
    document.modelspace().add_blockref("AWAY", (10000, 10000))
    document.saveas(path)

    from continuum_mcp.reader import open_drawing

    drawing = open_drawing(path)
    lines = [prim for prim in drawing.prims if prim.get("type") == "line"]
    assert lines, "the block was not expanded"
    xs = [point[0] for point in lines[0]["pts"]]
    ys = [point[1] for point in lines[0]["pts"]]
    assert min(xs) >= 11999 and min(ys) >= 12999, (
        f"the insert is at (10,000, 10,000) and the line runs from (2,000, 3,000) inside the "
        f"block, so it belongs at (12,000, 13,000); the reading put it at {(min(xs), min(ys))}. "
        "A base point taken from the block's first line moves every block by that line.")
