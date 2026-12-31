# SPDX-License-Identifier: GPL-3.0-or-later
"""A damaged record is named and dropped; the rest of the drawing is still read.

26-3 - the corpus's own dirty file - does not load in ezdxf at all: `DXFStructureError: Invalid
sort handle code 331, expected 5`, raised strictly and again by the recovery reader. The damaged
record is a SORTENTSTABLE (the draw-order table) carrying 1,456 entity handles and 686 sort
handles: 770 of them have no sort handle after them, and ezdxf stops the whole load on the first
one it meets.

Draw order is not geometry. The record is dropped by name, with the counts that show how damaged
it was, and the file's 9,093 primitives are read. Two rules keep that from becoming a silent
butcher: a table record whose handle is missing is dropped and named, and a DIMSTYLE is not such a
record - its handle is code 105 rather than 5, and treating that as damage took 603 dimension
styles with it before it was noticed.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from continuum_mcp.reader import ezdxf_convert


def _drawing(record: str) -> str:
    return (
        "0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n"
        "0\nSECTION\n2\nTABLES\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n"
        "0\nLINE\n5\nA1\n8\nWALL\n10\n0.0\n20\n0.0\n11\n5000.0\n21\n0.0\n"
        "0\nENDSEC\n"
        "0\nSECTION\n2\nOBJECTS\n" + record + "0\nENDSEC\n"
        "0\nEOF\n"
    )


def test_a_sort_table_with_missing_handles_is_named_and_dropped(tmp_path):
    record = ("0\nSORTENTSTABLE\n5\n98D9\n100\nAcDbSortentsTable\n"
              "331\nB3DC1\n331\nB6232\n5\nB58E0\n331\nB9B5F\n")
    path = tmp_path / "damaged.dxf"
    path.write_text(_drawing(record), encoding="utf-8")
    before = Path(path).read_bytes()
    rebuilt, damage = ezdxf_convert._salvage(path)
    assert Path(path).read_bytes() == before, "the file itself is never touched"
    assert "SORTENTSTABLE" not in rebuilt
    assert len(damage) == 1
    entry = damage[0]
    assert entry["record"] == "SORTENTSTABLE"
    assert entry["section"] == "OBJECTS"
    # The record's own handle (code 5 after the type) counts as a sort handle in this tally, so
    # three entity handles and two 5s is one pair missing - and the entry says which.
    assert "3 entity handles" in entry["found"]
    assert "1 missing" in entry["found"]
    assert "draw order" in entry["loss"]


def test_a_dimstyle_handle_at_code_105_is_not_damage(tmp_path):
    """DIMSTYLE writes its handle as 105. Treating that as damage dropped 603 of them in 26-3."""
    record = "0\nDIMSTYLE\n105\n5CF6D\n2\nSTANDARD\n70\n0\n"
    path = tmp_path / "dimstyle.dxf"
    path.write_text(_drawing(record), encoding="utf-8")
    _rebuilt, damage = ezdxf_convert._salvage(path)
    assert damage == []


@pytest.mark.needs_drawing("26-3")
def test_the_dirty_drawing_reads_what_it_can_and_says_where_it_is_torn(drawing_path):
    read = ezdxf_convert.read_with_ezdxf(drawing_path)
    assert len(read["entities"]) > 9000, len(read["entities"])
    assert [d["record"] for d in read["damage"]] == ["SORTENTSTABLE"]
    assert "770 missing" in read["damage"][0]["found"]
    assert read["counts"]["types"]["line"] > 4000
