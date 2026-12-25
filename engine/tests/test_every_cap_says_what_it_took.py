"""Every cap in the reading says what it took, or it is not a cap.

A cap that stops work and reports nothing makes a partial count look complete. On 26-3 that
happened twice in one day: a 5,000-line hatch budget that hid seventeen plates, and a list cut at
twenty names while fifty-four walls carried the number. The rule from here is one line: a cap is
allowed, silence is not.

This test holds the places a cap or a slice can hide a number: the depth cap on block expansion,
the thickness bounds the band refuses, the buckets the coverage ledger publishes, and the names
of the walls an opening reached past.
"""
from pathlib import Path

from continuum_mcp.core_geometry import read_drawing
from continuum_mcp.reader import build_model

CANONICAL = Path("/downloads/26-3.dwg")


def _payload():
    return read_drawing(str(CANONICAL))


def test_the_depth_cap_says_how_deep_the_reading_went_and_what_it_left():
    _built, drawing, _plan = build_model(str(CANONICAL), keep=True)
    expansion = drawing.meta["expansion"]
    assert expansion["depth_cap"] == 8, expansion
    assert expansion["max_depth"] == 2, expansion
    assert expansion["inserts_not_expanded_at_the_depth_cap"] == 0, expansion
    assert "inserts_not_expanded_handles" in expansion, expansion


def test_the_coverage_buckets_are_all_published_and_add_up():
    counts = _payload()["counts"]
    # 75 -> 76 when the facade walls arrived: a face that became a wall leaves one bucket and
    # lands in another, so the ledger gains a bucket and stays a partition.
    assert counts["unmodelled_by_buckets"] == 76, counts["unmodelled_by_buckets"]
    assert len(counts["unmodelled_by"]) == 76, len(counts["unmodelled_by"])
    assert sum(counts["unmodelled_by"].values()) == counts["unmodelled"], counts["unmodelled"]


def test_every_wall_that_carries_the_number_is_named():
    counts = _payload()["counts"]
    # 55 -> 83 when a facade wall stopped being a panel: the wall runs the primary face's whole
    # extent, so an opening that used to land inside the neighbouring panel now lands past this
    # wall's end. The count moving with the rule is expected; what the test protects is that every
    # wall it counts is named, so the two numbers are asserted against each other as well as
    # against the reading.
    named = counts["walls_with_openings_beyond_their_end_named"]
    assert counts["walls_with_openings_beyond_their_end"] == len(named), counts
    assert len(named) == 83, len(named)


def test_the_thicknesses_the_bounds_refused_are_listed_with_their_gaps():
    bands = _payload()["counts"]["thickness_bands"]
    dropped = [(layer, entry["thickness_mm"], entry["gaps"])
               for layer, band in bands.items()
               for entry in band.get("dropped_outside_the_wall_bounds") or []]
    assert len(dropped) == 10, dropped
    assert ("a_bu_drywall_s", 35.0, 18) in dropped, dropped
    assert ("a_bu_concrete_s", 2260.0, 13) in dropped, dropped
