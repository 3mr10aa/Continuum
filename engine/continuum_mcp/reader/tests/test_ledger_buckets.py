# SPDX-License-Identifier: GPL-3.0-or-later
"""The ledger's buckets divide the primitives, and unread has one definition."""
from __future__ import annotations

import os

from pathlib import Path

import pytest

from continuum_mcp.reader import build_model

from .corpus import require

DRAWING = require("26-3")
# The museum drawing is not in ci/drawings/corpus.json yet, so it is declared here by the
# variable that holds its folder and named in the skip, rather than written as a path on the
# disk of whoever wrote this test.
def museum(variable: str, filename: str) -> Path:
    folder = os.environ.get(variable)
    path = Path(folder) / filename if folder else None
    if path is None or not path.is_file():
        pytest.skip(f"the {filename} drawing is not on this machine: set {variable} to the folder "
                    f"that holds it")
    return path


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
    ledger = build_model(str(museum("CONTINUUM_MUSEUM_ASCII", "museum-1-ascii-81b8247a.dxf")))["ledger"]
    assert "VERTEX" not in ledger["unread_types"], ledger["unread_types"]
    assert ledger["buckets_divide_the_primitives"] is True


def test_a_type_name_that_is_a_number_is_not_a_type():
    """A DXF type name is never a number. On the binary museum the census read group codes where
    names belong and reported types called "10" and "100"."""
    ledger = build_model(str(museum("CONTINUUM_MUSEUM_BINARY", "museum-1-binary-457d2bd8.dxf")))["ledger"]
    names = list(ledger["unread_types"]) + list(ledger["record_types"])
    assert not any(name.isdigit() for name in names), names
    assert any(name.startswith("<a group code") for name in names), names
