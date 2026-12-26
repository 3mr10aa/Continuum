"""A zero is a measurement. An unstated value is not a zero.

This is the defect that keeps coming back in this tree in new places: a count that was never taken
written as 0, a width that was never read written as 0, an area rounded into 0.0. Each one was
fixed by hand where it was found, and a new one appeared somewhere else. The guard walks the whole
payload and fails on any number that is zero while its own source says the value was never stated.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from continuum_mcp.reader.model import build_model, zeroes_without_a_source  # noqa: E402

DRAWING = Path(os.environ.get("CONTINUUM_TEST_DXF", "/downloads/26-3-fb5024a9.dxf"))


def test_the_guard_fires_on_a_zero_that_was_never_measured():
    """The mutation: without this the guard is a check that has never been seen to fail."""
    payload = {"walls": 0, "walls_source": "unstated",
               "openings": 0, "openings_source": "observed"}
    found = zeroes_without_a_source(payload)
    assert len(found) == 1, found
    assert found[0]["path"] == "/walls"
    assert found[0]["because"] == ["walls_source=unstated"]


def test_no_number_in_the_model_is_a_zero_for_an_unstated_value():
    model = build_model(str(DRAWING))
    found = zeroes_without_a_source(model)
    assert found == [], found
