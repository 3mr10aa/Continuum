"""A clear width says which rule read it, and an opening with none says why.

26-3's 109 openings all carried `clear_width_mm: null` beside a `width` the file states. The gap
openings are built by `_openings_from_gaps` and never pass through `_attach_hosts`, which is the
only place that set the field - so the value was absent on every opening of the drawing while the
number it should hold sat in the field beside it. An absent value written as a measured one.

The rule, stated with the number: a gap between two wall bodies IS the passage a person walks
through, and nothing else is drawn in it; a symbol inside a wall states its own extent and no more;
a symbol with no wall states no opening at all, so it has no clear width and says why.
"""

import pytest

pytestmark = pytest.mark.needs_drawing("26-3")


def build_model(path):
    from continuum_mcp.reader.model import build_model as _build

    return _build(str(path))


def _openings(drawing_path):
    return build_model(drawing_path)["openings"]


def test_every_opening_names_the_rule_that_read_its_clear_width(drawing_path):
    openings = _openings(drawing_path)
    assert len(openings) == 109
    assert all(opening.get("clear_width_source") for opening in openings), (
        "an opening with neither a width nor a reason is a number nobody can check")
    with_width = [o for o in openings if o.get("clear_width_mm") is not None]
    without = [o for o in openings if o.get("clear_width_mm") is None]
    assert len(with_width) == 101
    assert len(without) == 8
    # A clear width is the opening's own width, not a number made up for the field.
    assert all(o["clear_width_mm"] == o["width"] for o in with_width)
    # The eight with no wall state why, and none of them carries a width.
    assert all(o["clear_width_source"].startswith("none:") for o in without)
    assert all(o["opening_source"] == "symbol_without_a_wall" for o in without)


def test_the_gap_openings_are_the_ones_the_walls_bound(drawing_path):
    openings = _openings(drawing_path)
    gaps = [o for o in openings if o.get("opening_source") == "gap_between_walls"]
    assert len(gaps) == 83
    assert all(o["clear_width_source"] == "the gap between the two wall bodies" for o in gaps)
    # A clear width outside what a door is stays in the count and is named: five of 26-3's gap
    # openings read under 600 mm and two over 3,000 mm, and a total that swallowed them would be
    # counting a passage nobody can walk through as a door.
    counts = build_model(str(drawing_path))["counts"]
    outside = counts["clear_width_outside_a_door"]
    assert outside["count"] == 7
    assert len(outside["narrower_than_600_mm"]) == 5
    assert len(outside["wider_than_3000_mm"]) == 2
    # Every one of the seven is named by the two walls it sits between and by its own handle.
    for named in outside["narrower_than_600_mm"] + outside["wider_than_3000_mm"]:
        assert named["handles"], "a width outside what a door is, and no handle to find it by"
        assert named["gap_between"] or named["host"], "a width with nothing it was measured between"
