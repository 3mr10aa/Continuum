"""An attribute value is placed where the file puts it, once.

A block's ATTRIB children carry their own position in the coordinates of the space the INSERT
is placed in - the file writes the attribute's world position. The reader applied the insert's
own matrix to that position as well, so every attribute value landed twice its distance from
the origin: on 26-3, the text `E438E/A1` reading +18.00 was drawn at (38224.7, 38326.7) while
its own INSERT stayed at (18987.7, 19130.8). Seventy-six of the drawing's 208 block texts moved.

The parent transform still applies: an INSERT nested inside a block has its attributes in that
block's coordinates, and the parent matrix is what takes them to the world.
"""

import os

import ezdxf


def _drawing(tmp_path):
    path = os.path.join(str(tmp_path), "attribute.dxf")
    document = ezdxf.new("R2000", setup=False)
    document.header["$INSUNITS"] = 4
    block = document.blocks.new("E438E")
    block.add_line((0, 0), (1000, 0))
    block.add_text("+18.00", height=100, dxfattribs={"insert": (100, 200)})
    block.add_attdef("T", insert=(100, 300), height=100)
    reference = document.modelspace().add_blockref("E438E", (5000, 6000))
    reference.add_auto_attribs({"T": "+18.00"})
    document.saveas(path)
    return path


def test_an_attribute_lands_once_where_the_file_puts_it(tmp_path):
    from continuum_mcp.reader import open_drawing

    drawing = open_drawing(_drawing(tmp_path))
    attributes = [prim for prim in drawing.prims
                  if prim.get("type") == "text" and prim.get("attrib_tag") == "T"]
    assert len(attributes) == 1, f"one attribute was written, the reading found {len(attributes)}"
    placed = attributes[0]["pts"][0]
    assert abs(placed[0] - 5100.0) < 1.0 and abs(placed[1] - 6300.0) < 1.0, (
        "the insert is at (5,000, 6,000) and the attribute's own position is (100, 300) from "
        f"the block's origin, so it belongs at (5,100, 6,300); the reading put it at {placed}. "
        "At twice that distance the insert's matrix was applied to a position that was "
        "already in the drawing's coordinates.")


def test_the_block_text_beside_it_is_unmoved(tmp_path):
    """The guard: the attribute fix must not move the ordinary block text with it."""
    from continuum_mcp.reader import open_drawing

    drawing = open_drawing(_drawing(tmp_path))
    texts = [prim for prim in drawing.prims
             if prim.get("type") == "text" and not prim.get("attrib_tag")]
    assert len(texts) == 1
    placed = texts[0]["pts"][0]
    assert abs(placed[0] - 5100.0) < 1.0 and abs(placed[1] - 6200.0) < 1.0, placed
