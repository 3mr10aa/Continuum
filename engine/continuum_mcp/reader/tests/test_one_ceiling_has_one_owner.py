# SPDX-License-Identifier: GPL-3.0-or-later
"""One ceiling, one owner, and a refusal that says which.

There were three ceilings on the size of a drawing: 12 MB for a DXF in `drawing.py`, 6 MB for a
DWG beside it, and 200 MB inside the parser in `programs/unified/dxf_reader.py`. Three answers to
one question, and the largest of them guarded nothing: a 14 MB DXF was refused at the door and
would have been parsed if it had got past it. A file refused by one number and accepted by another
is not guarded, it is argued with.

What has to hold now:
  * the parsed-DXF ceiling is declared once, in `reader/limits.py`, with the measurement behind it;
  * the DXF guard and the parser are the same number, so neither can refuse what the other takes;
  * the DWG guard is that number divided by the smallest DWG-to-DXF expansion measured, not a
    second opinion;
  * the parser has no ceiling of its own: a caller that wants one passes it, and the reader passes
    the declared one;
  * and the text classifier reads every text, because the first 4,000 dropped the rest in silence.
"""
from __future__ import annotations

import pytest

from continuum_mcp.reader import drawing, limits
from continuum_mcp.reader.classify_plan import classify as classify_drawing
from continuum_mcp.programs.unified import dxf_reader


def test_the_dxf_guard_is_the_declared_ceiling():
    assert drawing.DXF_MAX_BYTES == limits.MAX_PARSED_BYTES
    assert limits.MAX_PARSED_MB == limits.MAX_PARSED_BYTES / (1024 * 1024)


def test_the_dwg_guard_is_the_declared_ceiling_over_the_measured_expansion():
    assert drawing.DWG_MAX_BYTES == int(limits.MAX_PARSED_BYTES / limits.DWG_EXPANSION_LOWEST_MEASURED)
    assert limits.DWG_EXPANSION_LOWEST_MEASURED == 2.3


def test_the_parser_has_no_ceiling_of_its_own():
    """A second ceiling in the parser is a second answer; it is gone, and a caller passes one."""
    assert dxf_reader.MAX_BYTES is None


def test_the_parser_refuses_above_the_ceiling_it_is_given(tmp_path):
    path = tmp_path / "over.dxf"
    path.write_text("0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n" + "\n" * 4096)
    with pytest.raises(dxf_reader.Unreadable) as caught:
        dxf_reader.read_dxf(str(path), max_bytes=1024)
    assert "MB" in str(caught.value)


class _Stub:
    def __init__(self, prims, layers):
        self.prims = prims
        self.layers = layers


def test_the_classifier_reads_the_last_text_as_well_as_the_first():
    """4,001 texts, and the only one that names a plan is the last.

    The cap was `texts[:4000]`, so this drawing classified on everything except the word that
    said what it was. It is the smallest reproduction of a defect whose size depends on the file.
    """
    prims = [{"type": "text", "text": f"note {index}", "layer": "A-TEXT"} for index in range(4000)]
    prims.append({"type": "text", "text": "GROUND FLOOR PLAN", "layer": "A-TEXT"})
    prims += [{"type": "line", "layer": "A-WALL"} for _ in range(30)]
    result = classify_drawing(_Stub(prims, {"A-TEXT": {}, "A-WALL": {}}),
                               {"counts": {"walls": 30, "openings": 0, "rooms": 0, "stairs": 0}})
    assert result["texts_read"] == 4001
    assert result["texts_dropped"] == 0
    assert any("title word(s) naming a plan" in line for line in result["evidence"]), result["evidence"]


def test_every_ceiling_the_reader_applies_is_declared_in_one_place():
    """Six ceilings, one file, each with the counter that fires when it does.

    The byte ceilings were three answers to one question and the parser's own caps (entities,
    block depth, hatch lines) were a fourth, fifth and sixth that nobody could list. They are all
    in limits.CAPS now, and the parser reads its three from there.
    """
    assert set(limits.CAPS) == {"parsed_bytes", "dwg_input_bytes", "entities", "block_depth",
                               "hatch_lines_per_hatch", "hatch_lines_per_drawing"}
    assert dxf_reader.MAX_ENTITIES == limits.MAX_ENTITIES
    assert dxf_reader.MAX_DEPTH == limits.MAX_DEPTH
    assert dxf_reader.HATCH_LINES_PER_HATCH == limits.HATCH_LINES_PER_HATCH
    assert dxf_reader.HATCH_LINE_BUDGET == limits.HATCH_LINE_BUDGET
    for name, entry in limits.CAPS.items():
        assert entry["counter"], name
        assert "value" in entry and "unit" in entry, name
