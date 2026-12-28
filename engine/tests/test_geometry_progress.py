"""A read says what it is doing, in order, and the last thing it said survives a crash.

A drawing of 25,000 primitives takes 71 to 120 seconds to read on the machine this is built on.
The page used to wait for that in silence behind one number, so a slow read and a hung one looked
the same - and the frame step failed twice with nothing on the screen to say where the read had
stopped. The read now publishes a stage and a count as it crosses each boundary, and the page
polls the record while its own request is still open.

What is pinned here is the order and the content, not the timing: `open` (or `convert`), `read`
with a count that grows, `walls` with the element count, `model`. A stage that arrives out of
order would make a page show the wrong thing at the wrong moment, which is worse than nothing.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

FIXTURES = Path(os.environ.get("CONTINUUM_DXF_FIXTURES", "/downloads"))
DRAWING = FIXTURES / "26-3-fb5024a9.dxf"
pytestmark = pytest.mark.skipif(
    not DRAWING.is_file(),
    reason="26-3 is not in the repository: put 26-3-fb5024a9.dxf in the fixtures folder, or set "
           "CONTINUUM_DXF_FIXTURES to the folder that holds it")


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("CONTINUUM_DATA_DIR", str(tmp_path))
    return tmp_path


def test_the_record_round_trips_and_an_unknown_request_says_so(data_dir):
    from continuum_mcp import progress

    progress.publish("r1", "read", count=2000, note="records")
    got = progress.read("r1")
    assert got["stage"] == "read" and got["count"] == 2000 and got["note"] == "records"
    missing = progress.read("never-sent")
    assert missing["stage"] == "unknown"
    assert "has not reported" in missing["note"]


def test_a_read_publishes_its_stages_in_order(data_dir):
    from continuum_mcp import progress
    from continuum_mcp.core_geometry import read_drawing

    seen = []
    original = progress.publish

    def watch(request, stage, count=None, total=None, note=""):
        if request == "r2":
            seen.append((stage, count))
        return original(request, stage, count=count, total=total, note=note)

    progress.publish = watch
    try:
        answer = read_drawing(str(DRAWING), request="r2")
    finally:
        progress.publish = original
    stages = [stage for stage, _count in seen]
    assert stages[0] == "open", stages
    assert "read" in stages and "walls" in stages and stages[-1] == "model", stages
    # The counts are the read's own numbers, not a progress bar: the record count grows and the
    # last one is the element count the answer carries.
    reads = [count for stage, count in seen if stage == "read"]
    assert reads == sorted(reads), reads
    walls = [count for stage, count in seen if stage == "walls"]
    assert walls and walls[-1] == answer["counts"]["walls"], (walls, answer["counts"]["walls"])
