"""One HATCH record is one region: its boundary and the lines it generated.

The decoder names every line a hatch generated `{handle}/h0..n`, every boundary `{handle}/b0..n`,
and records the record itself in `hatch.regions`. The region is grouped by that handle, so a
boundary and a line that came from different records cannot be joined: the handle is the record.

The fixture draws three records: two with a boundary and a pattern, and one that states no
boundary at all. The third is not an area - it is a fill with nothing to be the fill of - and it
is counted, because one of them is a fact and a hundred are a number, and silence is neither.
"""
from pathlib import Path

from continuum_mcp.core_geometry import read_drawing

FIXTURE = Path(__file__).parent / "fixtures" / "two_hatch_records.dxf"


def _payload():
    return read_drawing(str(FIXTURE))


def test_one_record_is_one_body_that_owns_its_lines():
    areas = _payload()["model"]["concrete_areas"]
    assert len(areas) == 2, [(a["id"], a["hatch"]) for a in areas]
    for area in areas:
        assert area["hatch"], area
        assert area["hatch_prims"], area["id"]
        assert area["kind"] is None and area["kind_reason"], area


def test_two_records_are_never_joined():
    areas = _payload()["model"]["concrete_areas"]
    assert len({a["hatch"] for a in areas}) == len(areas), [a["hatch"] for a in areas]
    seen = set()
    for area in areas:
        owned = set(area["hatch_prims"]) | set(area["prims"])
        assert not (owned & seen), f"{area['id']} shares primitives with another record"
        seen |= owned


def test_a_record_without_a_boundary_is_counted_not_silent():
    records = _payload()["model"]["hatch_records"]
    assert records["records"] == 3, records
    assert records["without_a_boundary"] == 1, records
    assert records["with_a_boundary"] == 2, records
    assert records["areas_read"] == 2, records
