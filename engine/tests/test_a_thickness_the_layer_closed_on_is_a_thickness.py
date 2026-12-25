"""A thickness the layer closes on is a thickness, even when the fixed list has never heard of it.

The fixed list is knowledge about what is built on a layer, and it stays. It is not the whole
truth about one drawing: 26-3 closes 500 mm partitions on `a_bu_drywall_s`, whose list is 120,
150, 200, 330 and 400, and a wall at a thickness the list does not have is a wall the reader
cannot see. Two 1,050 mm walls at the building's two ends were missing for exactly that reason.

So each layer's list is widened by the distances that layer closes on with a cap - a short line
whose two ends land on two faces of the same layer - when the layer closes on it at least three
times, and when it is a distance a wall can have (50 to 1,000 mm). Every widening is printed with
its layer, its thickness, how many times it closed and handles to look at; a distance outside the
band is counted apart as `thickness_out_of_band` instead of being dropped.
"""
from pathlib import Path

from continuum_mcp.core_geometry import read_drawing

CANONICAL = Path("/downloads/26-3.dwg")


def _payload():
    return read_drawing(str(CANONICAL))


def test_the_wall_at_a_thickness_the_list_did_not_have_is_a_wall_now():
    payload = _payload()
    ends = [(w["start"], w["end"], w["thickness"]) for w in payload["model"]["walls"]
            if w["layer"] == "a_bu_drywall_s" and abs(w["thickness"] - 500.0) < 0.5]
    assert len(ends) == 2, ends
    drawn = sorted((min(a[0], b[0]), max(a[0], b[0]), a[1]) for a, b, _t in ends)
    assert drawn == [(37300.0, 38350.0, 12550.0), (-38350.0, -37300.0, 12550.0)] or \
        drawn == [(-38350.0, -37300.0, 12550.0), (37300.0, 38350.0, 12550.0)], drawn


def test_every_widening_names_its_layer_its_thickness_its_count_and_a_handle():
    payload = _payload()
    expansions = payload["counts"]["thickness_expansions"]
    assert expansions, "the fixed list is never widened on this drawing"
    for entry in expansions:
        assert entry["times_closed"] >= 3, entry
        assert 50.0 <= entry["thickness_mm"] <= 1000.0, entry
        assert entry["sample_handles"], entry
        band = payload["counts"]["thickness_bands"][entry["layer"]]["values_mm"]
        assert any(abs(entry["thickness_mm"] - value) < 0.5 for value in band), (entry, band)
    named = {(e["layer"], e["thickness_mm"]) for e in expansions}
    assert ("a_bu_drywall_s", 500.0) in named, sorted(named)


def test_a_distance_a_wall_cannot_have_is_named_apart_and_never_becomes_one():
    payload = _payload()
    counts = payload["counts"]
    out = counts["thickness_out_of_band"]
    assert out, "nothing was measured outside the band on this drawing"
    # A 25 mm shelf and an 8,400 mm room are both distances a layer closes on; neither is a wall.
    for entry in out:
        assert not (50.0 <= entry["thickness_mm"] <= 1000.0), entry
        band = counts["thickness_bands"][entry["layer"]]["values_mm"]
        assert all(abs(entry["thickness_mm"] - value) > 0.5 for value in band), (entry, band)
