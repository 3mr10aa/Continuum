"""The columns match the file's own INSERT records, element by element.

The reference is the drawing, counted with nothing from the reader: DXF is a stream of (group code,
value) pairs, and a column is an INSERT whose block name holds "column", at its own 10/20 insertion
point. The reader's columns are compared against those points in millimetres.

Hausdorff distance 0.000 mm, 99 of 99 within a millimetre, and the block name agrees on all 99. That
is what makes the official line's 13 the number that needs explaining rather than the reader's 99.
"""

import math

import pytest

pytestmark = pytest.mark.needs_drawing("26-3")


def _pairs(path):
    with open(path, "r", errors="ignore") as handle:
        lines = [line.rstrip("\r\n") for line in handle]
    for index in range(0, len(lines) - 1, 2):
        yield lines[index].strip(), lines[index + 1].strip()


def _records(path):
    record = {}
    for code, value in _pairs(path):
        if code == "0":
            if record:
                yield record
            record = {"0": value}
        else:
            record.setdefault(code, value)
    if record:
        yield record


@pytest.fixture
def reference(drawing_path):
    """The file's own column INSERTs, in millimetres, as (x, y, block)."""
    return [(float(r.get("10", 0)) * 1000.0, float(r.get("20", 0)) * 1000.0, r.get("2", ""))
            for r in _records(str(drawing_path))
            if r.get("0") == "INSERT" and "column" in r.get("2", "").lower()]


@pytest.fixture
def modelled(drawing_path):
    from continuum_mcp.reader.model import build_model

    return [(c["center"][0], c["center"][1], c.get("block") or "")
            for c in build_model(str(drawing_path))["columns"]]


def _nearest(point, others):
    return min(math.hypot(point[0] - o[0], point[1] - o[1]) for o in others)


def test_the_two_sets_are_the_same_size(reference, modelled):
    assert len(reference) == 99
    assert len(modelled) == 99


def test_the_hausdorff_distance_is_zero_millimetres(reference, modelled):
    there = [_nearest(point, reference) for point in modelled]
    back = [_nearest(reference_point, modelled) for reference_point in reference]
    assert max(there + back) == pytest.approx(0.0, abs=1e-6)
    assert sum(1 for d in there if d <= 1.0) == 99


def test_each_column_is_the_block_the_file_places(reference, modelled):
    """Position and block name together: a column at the right point with the wrong size is wrong."""
    unmatched = [m for m in modelled
                 if not any(abs(m[0] - r[0]) <= 1.0 and abs(m[1] - r[1]) <= 1.0 and m[2] == r[2]
                            for r in reference)]
    assert unmatched == []
