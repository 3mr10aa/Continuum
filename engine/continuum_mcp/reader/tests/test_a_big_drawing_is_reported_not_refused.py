"""A drawing past the entity guard is reported, not turned away.

The guard protects memory, not the format. Refusing the file meant a real city map was refused
with nothing read, and the memory it was protecting against is now bounded by running the read
with a cap. So the read continues, the payload says how far past the guard it went, and what stops
a read is memory - named, with the file and the phase.
"""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

DRAWING = Path(os.environ.get("CONTINUUM_TEST_DXF", "/downloads/26-3-fb5024a9.dxf"))


def test_a_drawing_past_the_guard_is_read_and_says_so(monkeypatch):
    from continuum_mcp.programs.unified import dxf_reader

    monkeypatch.setattr(dxf_reader, "MAX_ENTITIES", 1000)
    read = dxf_reader.read_dxf(str(DRAWING))
    guard = read["entity_guard"]
    assert guard["limit"] == 1000
    assert guard["over"] is True
    assert guard["entities_at_the_guard"] == 1000
    # And the drawing was read: a refusal would have left nothing to count.
    assert len(read["entities"]) > 1000


def test_a_drawing_under_the_guard_says_it_is_under(monkeypatch):
    from continuum_mcp.programs.unified import dxf_reader

    monkeypatch.setattr(dxf_reader, "MAX_ENTITIES", 10_000_000)
    read = dxf_reader.read_dxf(str(DRAWING))
    assert read["entity_guard"]["over"] is False
    assert read["entity_guard"]["entities_at_the_guard"] is None
