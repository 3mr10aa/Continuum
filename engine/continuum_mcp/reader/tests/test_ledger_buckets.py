# SPDX-License-Identifier: GPL-3.0-or-later
"""The ledger's buckets divide the primitives, and unread has one definition."""
from __future__ import annotations

from pathlib import Path

import pytest

import struct

from continuum_mcp.reader import build_model
from continuum_mcp.reader.drawing import UNNAMED_RECORDS, entity_type_census
from continuum_mcp.programs.unified.dxf_reader import BINARY_DXF_SENTINEL

DRAWING = Path("/downloads/26-3-fb5024a9.dxf")
MUSEUM = Path("/downloads/museum-1-ascii-81b8247a.dxf")
BINARY_MUSEUM = Path("/downloads/museum-1-binary-457d2bd8.dxf")


@pytest.mark.needs_drawing("26-3")
def test_the_named_buckets_add_up_to_the_primitives():
    """Every primitive is in exactly one bucket: not two, not none.

    On museum-1 the file-record buckets were added into the same map as the primitive buckets, so
    the map summed to 2,440 more than the primitives it was supposed to divide, and `unread` read
    zero in the same output.
    """
    ledger = build_model(str(DRAWING))["ledger"]
    assert ledger["buckets_divide_the_primitives"] is True
    assert sum(ledger["named"].values()) == ledger["primitives"] == ledger["named_total"]


@pytest.mark.needs_drawing("26-3")
def test_unread_is_one_number_with_two_named_parts():
    ledger = build_model(str(DRAWING))["ledger"]
    assert ledger["unread_total"] == (ledger["unread_primitives"]
                                      + ledger["unread_file_records"])
    assert ledger["unread_definition"]


@pytest.mark.needs_drawing("museum")
def test_a_vertex_is_read_with_the_polyline_that_holds_it():
    """museum-1 carries 2,376 VERTEX records: one point each of a polyline that was read. Counting
    them unread put 2,376 failures in a drawing whose polylines were read in full."""
    ledger = build_model(str(MUSEUM))["ledger"]
    assert "VERTEX" not in ledger["unread_types"], ledger["unread_types"]
    assert ledger["buckets_divide_the_primitives"] is True


def binary_dxf(records):
    """A binary DXF holding exactly these groups, one-byte codes, in the order given.

    Written here rather than kept as a file: a fixture that lives in the repository as a blob is
    a sample somebody can edit without the test saying so, and this one has to stay one byte off
    in a known place to mean anything.
    """
    out = bytearray(BINARY_DXF_SENTINEL)
    for code, value in records:
        out.append(code)
        if isinstance(value, str):
            out += value.encode("utf-8") + b"\x00"
        else:
            out += struct.pack("<d", float(value))
    return bytes(out)


def test_a_type_name_that_is_a_number_is_not_a_type(tmp_path):
    """A DXF type name is never a number. On the binary museum the census read group codes where
    names belong and reported types called "10" and "100".

    The file is built here: one LINE, and one record whose name is a group code instead of a
    type. A numeric name must not become a type the drawing contains - it goes in the bucket
    that says a group code was read where a name belongs.
    """
    path = tmp_path / "a-name-that-is-a-number.dxf"
    path.write_bytes(binary_dxf([
        (0, "SECTION"), (2, "ENTITIES"),
        (0, "LINE"), (10, 0.0), (20, 0.0), (11, 100.0), (21, 100.0),
        (0, "100"),          # a group code where a type name belongs
        (0, "ENDSEC"), (0, "EOF"),
    ]))
    census = entity_type_census(path)
    assert "LINE" in census, census
    assert not any(name.isdigit() for name in census), census
    assert UNNAMED_RECORDS in census, census
