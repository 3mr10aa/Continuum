# SPDX-License-Identifier: GPL-3.0-or-later
"""A DXF whose entities were written into the BLOCKS section is named as malformed.

`eval-04.dxf` - 5.6 MB, written by LibreDWG 0.13.3 - has an ENTITIES section that holds nothing
and 510 entities sitting in the BLOCKS section ahead of the first BLOCK record. The reader refused
it with "no readable entities (is this an ASCII DXF?)", which sends whoever reads the log looking
for an encoding problem that is not there. It now says what the file is: malformed, with the count
of entities that belong to no model space.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[4]))          # engine/

from continuum_mcp.programs.unified.dxf_reader import Unreadable, read_dxf  # noqa: E402

MALFORMED = """  0
SECTION
  2
BLOCKS
  0
LINE
  8
0
 10
0.0
 20
0.0
 11
1.0
 21
1.0
  0
LINE
  8
0
 10
2.0
 20
2.0
 11
3.0
 21
3.0
  0
ENDSEC
  0
SECTION
  2
ENTITIES
  0
ENDSEC
  0
EOF
"""


def test_entities_inside_the_blocks_section_are_named_as_a_malformed_file(tmp_path):
    path = tmp_path / "malformed.dxf"
    path.write_text(MALFORMED, encoding="utf-8")
    with pytest.raises(Unreadable) as refused:
        read_dxf(path, unitless_mm=1.0)
    message = str(refused.value)
    assert "2 entities are written straight into the BLOCKS section" in message, message
    assert "malformed" in message
    assert "is this an ASCII DXF" not in message, \
        "the reader still blames the encoding for a file whose structure is broken"


def test_a_well_formed_file_is_not_accused(tmp_path):
    """The same two lines, in ENTITIES where they belong, are read."""
    path = tmp_path / "well-formed.dxf"
    path.write_text(MALFORMED.replace("  2\nBLOCKS", "  2\nBLOCKS\n  0\nENDSEC\n  0\nSECTION\n  2\nX")
                    .replace("  2\nENTITIES\n  0\nENDSEC",
                             "  2\nENTITIES\n  0\nLINE\n  8\n0\n 10\n0.0\n 20\n0.0\n 11\n1.0\n 21\n1.0\n  0\nENDSEC"),
                    encoding="utf-8")
    data = read_dxf(path, unitless_mm=1.0)
    assert data["entities"], "a well-formed file with one line in ENTITIES read as empty"
