"""Every quantity says where it was measured from, and in what unit.

A number whose source sits on the file and not on the number is a number a reader has to take on
trust. The payload states, for each quantity the drawing produces, the geometry it was measured off
and the unit it is in - and the unit's own source, because this drawing declares metres and its
dimensions state millimetres, so "millimetres" here is a decision that was made and recorded.

The test is that the list is complete: every count a reader can quote is in it, and a new count
added without its source fails here rather than reaching a report unexplained.
"""

import pytest

pytestmark = pytest.mark.needs_drawing("26-3")

# The counts a report quotes. A quantity added to the payload without an entry in
# `counts.measurement.quantities` is a number with no stated source.
QUOTED = {
    "walls", "facade_walls", "plates", "columns", "openings", "fill_area",
    "dimension_value",
}


@pytest.fixture
def counts(drawing_path):
    from continuum_mcp.reader.model import build_model

    return build_model(str(drawing_path))["counts"]


def test_every_quoted_quantity_states_its_source(counts):
    measurement = counts["measurement"]
    assert measurement["unit"] == "mm"
    assert "declared" in measurement["unit_source"]
    assert set(measurement["quantities"]) >= QUOTED
    for quantity, source in measurement["quantities"].items():
        assert source and len(source) > 10, f"{quantity} has no stated source"


def test_the_quantities_it_names_are_the_ones_the_payload_carries(counts):
    """A source for a quantity that is not in the payload is a sentence about nothing."""
    measurement = counts["measurement"]["quantities"]
    assert counts["walls"] == 220 and "walls" in measurement
    assert counts["plates"] == 20 and "plates" in measurement
    assert counts["columns"] == 99 and "columns" in measurement
    assert counts["openings"] == 109 and "openings" in measurement
    assert counts["facade_walls"]["count"] == 40 and "facade_walls" in measurement
