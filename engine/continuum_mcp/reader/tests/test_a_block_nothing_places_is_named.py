"""A block definition nothing places is recorded, not silently absent.

eval2-12 is 7.2 MB with 753 block definitions holding 15,811 entities and no INSERT in its
entity section at all. Its model space is a furniture and elevation sheet; the rest of the file
is a symbol library. The reading said `0 walls, complete: false` and nothing else, so a person
looking at it could not tell a library from a drawing whose walls were lost. The reader already
knew - inserts_placed: 0, unused_records: 2,336 - and the ledger never said it.
"""

import os

import ezdxf


def _drawing(tmp_path, name, placed):
    path = os.path.join(str(tmp_path), name + ".dxf")
    document = ezdxf.new("R2000", setup=False)
    document.header["$INSUNITS"] = 4
    block = document.blocks.new("LIBRARY_ROOM")
    block.add_line((0, 0), (6000, 0))
    block.add_line((6000, 0), (6000, 4000))
    if placed:
        document.modelspace().add_blockref("LIBRARY_ROOM", (0, 0))
    document.saveas(path)
    return path


def test_a_definition_nothing_places_is_named_with_its_entities(tmp_path):
    from continuum_mcp.reader import build_model

    model = build_model(_drawing(tmp_path, "library", placed=False))
    blocks = model["ledger"].get("blocks") or {}
    assert blocks.get("definitions", 0) >= 1, blocks
    assert blocks.get("inserts_placed") == 0, blocks
    assert blocks.get("definition_entities", 0) >= 2, blocks
    assert "content_not_placed" in blocks, (
        "a definition carrying entities that nothing places has to say so; the ledger said "
        f"{blocks}")


def test_a_definition_the_drawing_places_is_not_called_unplaced(tmp_path):
    from continuum_mcp.reader import build_model

    model = build_model(_drawing(tmp_path, "placed", placed=True))
    blocks = model["ledger"].get("blocks") or {}
    assert blocks.get("inserts_placed", 0) >= 1, blocks
    assert "content_not_placed" not in blocks, blocks
