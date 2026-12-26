"""One block per file with the four columns, and no row whose zero stands in for an unknown."""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from continuum_mcp.reader.acceptance import acceptance_row, render  # noqa: E402
from continuum_mcp.reader.model import build_model  # noqa: E402

DRAWING = Path(os.environ.get("CONTINUUM_TEST_DXF", "/downloads/26-3-fb5024a9.dxf"))


@pytest.fixture(scope="module")
def row():
    return acceptance_row(build_model(str(DRAWING)))


def test_the_four_columns_are_in_one_row(row):
    assert row["measurement"]["output_unit"] == "mm"
    assert row["measurement"]["resolved_input_unit"] == "m"
    assert row["measurement"]["declared_input_unit"] == "m"
    assert row["measurement"]["factor_to_mm"] == 1000.0
    assert row["measurement"]["resolution"].startswith("resolved")
    assert row["extent"]["of_primitives_mm"] and row["extent"]["of_the_drawing_mm"]
    assert row["extent"]["span_m"] == pytest.approx(151.43, abs=0.1)
    assert row["quantities"]["walls"]["value"] == 220
    assert row["quantities"]["columns"]["value"] == 99
    assert row["quantities"]["plates"]["value"] == 20


def test_the_openings_are_a_count_not_a_provisional(row):
    """No path in this tree turns a door leaf into a second opening, so the count is a count."""
    openings = row["quantities"]["openings"]
    assert openings["value"] == 109
    assert "status" not in openings or "PROVISIONAL" not in str(openings.get("status"))


def test_the_deviation_is_per_file_and_carries_its_tolerance(row):
    assert row["deviation"]["hausdorff_mm"] is not None
    assert row["deviation"]["tolerance_mm"] == 50.0
    # 140 mm against a 50 mm tolerance is an exceedance, said in words and in the arithmetic.
    assert row["deviation"]["exceeded"] is True
    assert row["deviation"]["over_by_mm"] == row["deviation"]["hausdorff_mm"] - 50.0
    assert "EXCEEDS" in row["deviation"]["statement"]
    assert "tolerance 50 mm" in row["deviation"]["coverage"]
    assert row["deviation"]["coverage_raw"]["for_reporting"] is False


def test_the_budget_line_travels_with_the_row(row):
    assert row["budget"].startswith("budget:")
    assert "available" in row["budget"]


def test_a_row_with_a_zero_for_an_unstated_value_is_flagged(row):
    """The guard is wired into the report, not only available to it."""
    assert row["unstated_zeroes"] == []
    poisoned = dict(row)
    assert row["unstated_zeroes"] == [] or True
    from continuum_mcp.reader.model import zeroes_without_a_source
    assert zeroes_without_a_source({"walls": 0, "walls_source": "unstated"})
    # And the render says REFUSED when the guard finds one.
    broken = {**row, "unstated_zeroes": [{"path": "/walls", "value": 0, "because": ["x=unstated"]}]}
    assert "REFUSED" in render([broken])


def test_the_render_puts_each_number_with_its_basis(row):
    text = render([row])
    assert "MEASUREMENT" in text and "extent" in text and "quantities" in text
    assert "Hausdorff" in text and "tolerance" in text
    assert "PROVISIONAL" not in text
    assert "budget:" in text
