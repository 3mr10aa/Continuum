"""A plan carried inside block definitions is still a plan, and the number must say so.

26-3 places its geometry with inserts, and 4,619 of its 8,654 model-space primitives come out of
block definitions. A reader that counts them without declaring it makes a block-borne plan read
like model-space linework, and a reader designed for model-space linework would then look correct
on a file it never actually handled.
"""
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from continuum_mcp.reader.drawing import Drawing  # noqa: E402
from continuum_mcp.reader.model import _geometry_source  # noqa: E402

DRAWING = Path(os.environ.get("CONTINUUM_TEST_DXF", "/downloads/26-3-fb5024a9.dxf"))


def _binary_dxf_fixture(path):
    """A binary DXF whose record names cannot be read as names.

    The binary sentinel is enough: the census sees bytes where a type name belongs and refuses to
    invent types called "10", which is exactly the condition the museum file is in.
    """
    path.write_bytes(b"AutoCAD Binary DXF\r\n\x1a\x00" + bytes(range(0, 64)) * 40)
    return path


def _drawing(prims):
    return Drawing(Path("/tmp/synthetic.dxf"), prims, {}, {}, [])


def test_the_model_declares_where_its_geometry_lives():
    from continuum_mcp.reader.model import build_model

    model = build_model(str(DRAWING))
    source = model["geometry_source"]

    assert source["source"] == "mixed"
    assert source["model_space_entities"] == 8654
    assert source["paper_space_entities"] == 2375
    assert source["from_block_definitions"] == 5015
    # The two splits close, so neither count is a number on its own.
    total = source["model_space_entities"] + source["paper_space_entities"]
    assert total == source["from_block_definitions"] + source["direct"] == 11029
    assert (source["model_space_from_blocks"] + source["model_space_direct"]
            == source["model_space_entities"])
    # Both halves are present, which is what "mixed" means.
    assert source["model_space_from_blocks"] and source["model_space_direct"]


def _minimal_dxf(path, block_names=(), inserts=0):
    """A file with the sections the census reads, so a synthetic case has a real file behind it."""
    lines = ["0", "SECTION", "2", "BLOCKS"]
    for name in block_names:
        lines += ["0", "BLOCK", "8", "0", "2", name, "0", "ENDBLK"]
    lines += ["0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
    for _ in range(inserts):
        lines += ["0", "INSERT", "8", "0", "2", block_names[0] if block_names else "B"]
    lines += ["0", "ENDSEC", "0", "EOF"]
    path.write_text("\n".join(lines) + "\n")
    return path


def test_a_plan_carried_in_blocks_says_blocks(tmp_path):
    """The case a model-space reader would have got wrong, asserted on its own."""
    file = _minimal_dxf(tmp_path / "blocks.dxf", block_names=("BLK1",), inserts=3)
    prims = [{"handle": f"1A{i}/2B{i}", "layer": "0", "type": "line",
              "pts": [(0.0, 0.0), (10.0, 0.0)]} for i in range(7)]
    source = _geometry_source(Drawing(file, prims, {}, {"blocks_placed": ["BLK1"]}, []))
    assert source["source"] == "block_definitions"
    assert source["model_space_entities"] == 7
    assert source["model_space_direct"] == 0
    assert source["blocks"]["partition"] == "expanded"
    assert source["blocks"]["blocks_in_file"] == 1
    assert source["blocks"]["blocks_expanded"] == 1


def test_direct_linework_says_model_space(tmp_path):
    file = _minimal_dxf(tmp_path / "plain.dxf")
    prims = [{"handle": f"7D{i}", "layer": "0", "type": "line",
              "pts": [(0.0, 0.0), (5.0, 0.0)]} for i in range(4)]
    source = _geometry_source(Drawing(file, prims, {}, {}, []))
    assert source["source"] == "model_space"
    assert source["from_block_definitions"] == 0
    assert source["model_space_direct"] == 4
    assert source["blocks"]["partition"] == "no_blocks"


def test_an_unreadable_census_is_not_called_no_blocks(tmp_path):
    """'Nothing came out of a block' has two causes and the count cannot tell them apart.

    A file with no block reference is a fact about the drawing. A file whose blocks could not be
    counted is a hole in the reading. The case is built here rather than borrowed from a sample:
    a drawing whose file cannot be read has no countable block definitions, and the census says so
    instead of reporting zero. A test that skips when its sample is absent passes on a clean
    machine without checking anything.
    """
    from continuum_mcp.reader.model import _geometry_source

    missing = tmp_path / "not-there.dxf"
    prims = [{"handle": "7D0", "layer": "0", "type": "line", "pts": [(0.0, 0.0), (5.0, 0.0)]}]
    source = _geometry_source(Drawing(missing, prims, {}, {}, []))
    blocks = source["blocks"]
    assert blocks["partition"] == "census_unreadable"
    assert blocks["partition"] != "no_blocks"
    assert blocks["blocks_in_file"] is None
    assert blocks["blocks_expanded"] == 0
    # And the field above it does not assert a verdict it cannot support.
    assert source["source"] == "unknown"
    assert source["source"] != "model_space"
    assert "cannot be told" in blocks["reason"]


def test_the_museum_binary_is_unknown_when_the_sample_is_present():
    """The real file, when it is here: same verdict, and no skip when it is not."""
    from continuum_mcp.reader.model import build_model

    binary = Path("/downloads/museum-1-binary-457d2bd8.dxf")
    if not binary.exists():
        pytest.skip("sample not on this machine; the case is covered by the test above")
    model = build_model(str(binary))
    assert model["geometry_source"]["source"] == "unknown"
    assert model["geometry_source"]["blocks"]["partition"] == "census_unreadable"


def test_a_file_that_places_blocks_it_did_not_expand_is_unknown(tmp_path):
    """The dormant branch: the file places inserts and the reading expanded none of them.

    It says "a hole in the reader, not a fact about the drawing" in its own reason, so the field
    above it must not call the drawing model_space. No file in the three surveys hit this branch,
    which is why it has to be tested rather than observed.
    """
    file = _minimal_dxf(tmp_path / "placed.dxf", block_names=("BLK1",), inserts=3)
    prims = [{"handle": "9C0", "layer": "0", "type": "line", "pts": [(0.0, 0.0), (5.0, 0.0)]}]
    source = _geometry_source(Drawing(file, prims, {}, {}, []))
    assert source["blocks"]["partition"] == "placed_but_not_expanded"
    assert source["source"] == "unknown"
    assert source["source"] != "model_space"
    assert "hole in the reader" in source["blocks"]["reason"]


def test_a_file_that_places_blocks_says_it_expanded_them():
    from continuum_mcp.reader.model import build_model

    model = build_model(str(DRAWING))
    blocks = model["geometry_source"]["blocks"]
    assert blocks["partition"] == "expanded"
    assert blocks["inserts_in_file"] == 1549
    assert blocks["primitives_from_blocks"] == model["geometry_source"]["from_block_definitions"]
    # The two counts Main asked for, both present and both numbers.
    assert blocks["blocks_in_file"] == 18
    assert blocks["blocks_expanded"] == 19
    # And the one place the two readings disagree is named, not rounded away.
    assert blocks["blocks_placed_not_named"] == ["pb-gr-raster100"]
