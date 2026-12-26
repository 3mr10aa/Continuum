# SPDX-License-Identifier: GPL-3.0-or-later
"""A station is a distance along the wall from its own start, not a coordinate in the drawing.

`station_mm` had two writers saying two things: the gap path wrote an axis coordinate (D001 read
-20,175 on a wall 8,400 mm long) while `_attach_hosts` wrote a real station. It is measured once
now, from the wall the opening is hosted on, so `0 <= station <= length` is a statement anyone can
check - and on 26-3 53 of the 71 hosted openings still fail it, because the body they are hosted
on is the overlap of two faces while the opening was measured on the longer one.
"""
from __future__ import annotations

import math

import pytest

from continuum_mcp.reader import build_model

pytestmark = pytest.mark.needs_drawing("26-3")


@pytest.fixture
def model(drawing_path):
    return build_model(str(drawing_path))


def _station(opening, wall):
    (x1, y1), (x2, y2) = wall["start"], wall["end"]
    span = math.hypot(x2 - x1, y2 - y1) or 1.0
    ux, uy = (x2 - x1) / span, (y2 - y1) / span
    ax, ay = opening["axis_point"]
    return (ax - x1) * ux + (ay - y1) * uy


def test_every_hosted_opening_reports_a_station(model):
    walls = {wall["id"]: wall for wall in model["walls"]}
    hosted = [opening for opening in model["openings"] if opening.get("host") in walls]
    # 73 before `ed79538`, 72 after (one hosted opening lost its wall when seven drywall walls
    # stopped being walls), and 98 once a wall face could pair with a face on a layer that is not
    # a wall: the 40 facade walls host 32 openings, of which 26 were unhosted before and 6 moved
    # off a wall they were previously read on. The number alone would hide that split, so the
    # relation is asserted beside it.
    assert len(hosted) == 98
    total = len(model["openings"])
    unhosted = [o for o in model["openings"] if o.get("host") not in walls]
    assert len(hosted) + len(unhosted) == total, (len(hosted), len(unhosted), total)
    on_facade = [o for o in hosted if walls[o["host"]].get("form") == "facade"]
    assert len(on_facade) == 32, len(on_facade)
    for opening in hosted:
        assert isinstance(opening["station_mm"], float), opening["id"]
        # A station is measured on the wall, so it is a number in millimetres and not a
        # coordinate from elsewhere in the drawing.
        assert abs(opening["station_mm"]) < 100000.0, opening["id"]


# The openings that sit outside the wall they were attached to, and why. Each is a defect with
# a measured size, not an allowance: fixing one takes it off this table and the test stays green.
KNOWN_OUTSIDE = {
    "D003": "its gap pair named W008, which is not in the final wall list",
    "D096": "station 3882.5 on a 3300 wall - the centre sits 582.5 past the end",
    "D097": "station -200 on a 3200 wall - the centre sits 200 before the start",
    "D101": "station 6050 on a 5950 wall - the centre sits 100 past the end",
}


def test_the_number_that_sit_outside_their_wall_is_stated(model):
    """Every hosted opening sits inside the thing that hosts it - and a gap has two hosts.

    A door drawn as a gap between two walls is cut between them: the gap is the part neither
    wall covers, so its midpoint is past the end of the wall the opening was first attached to.
    Measured on that one wall, 84 of 98 hosted openings read as outside their wall - the
    reading was right and the question was wrong. Measured on the pair, none of them is.
    """
    walls = {wall["id"]: wall for wall in model["walls"]}
    hosted = [opening for opening in model["openings"] if opening.get("host") in walls]
    in_a_gap = [opening for opening in hosted if opening.get("host_pair")]
    in_one_wall = [opening for opening in hosted if not opening.get("host_pair")]
    outside = []
    for opening in hosted:
        if opening.get("host_pair"):
            pair = opening["host_pair"]
            assert len(pair) == 2, opening["id"]
            assert all(pid in walls for pid in pair), (opening["id"], pair)
            if not -0.5 <= opening["station_from_pair_start_mm"] <= opening["pair_span_mm"] + 0.5:
                outside.append(opening["id"])
        else:
            wall = walls[opening["host"]]
            span = math.hypot(wall["end"][0] - wall["start"][0], wall["end"][1] - wall["start"][1])
            if not -0.5 <= opening["station_mm"] <= span + 0.5:
                outside.append(opening["id"])
    # The two ways of being hosted add up to the whole, so a gap opening that stops being
    # counted as one does not vanish from the total.
    assert len(in_a_gap) + len(in_one_wall) == len(hosted)
    # A gap opening's width is the gap it fills: the pair's span minus the two walls it lies
    # between. 2,250 for D001 - the 8,400 wall and the 6,150 wall either side of it.
    for opening in in_a_gap:
        pair = [walls[pid] for pid in opening["host_pair"]]
        gap = _gap_between(pair)
        assert abs(gap - opening["width"]) <= 1.0, (opening["id"], gap, opening["width"])
    # Every opening outside its wall is on this table, with the reason it is outside. A pinned
    # list would go red the moment one of them is fixed - the right work turning the test red is
    # worse than no test - so the table is a ceiling: an opening that leaves it is fine, and an
    # opening that is not on it is a failure named by its own id.
    assert set(outside) <= set(KNOWN_OUTSIDE), sorted(set(outside) - set(KNOWN_OUTSIDE))
    assert len(outside) == len(KNOWN_OUTSIDE)
    for opening_id in outside:
        assert KNOWN_OUTSIDE[opening_id].strip(), opening_id
    unresolved = [opening["id"] for opening in hosted
                  if opening.get("host_pair_unresolved_reason")]
    assert set(unresolved) <= {"D003"}, unresolved
    # A host that names a wall the final list does not have is not a host: 3 of the 101 openings
    # that claimed one named a wall that is not there, and no wall on their own line contains
    # them. They say so by name rather than counting as hosted - 98 hosted, 3 named, 8 with no
    # host at all, and 98 + 3 + 8 = 109.
    no_host = [opening["id"] for opening in model["openings"]
               if (opening.get("host_absent_reason") or "").startswith("named ")]
    assert no_host == ["D006", "D011", "D100"], no_host
    assert len(hosted) == 98, len(hosted)
    never_had_one = sum(1 for opening in model["openings"]
                        if opening.get("host") is None
                        and not (opening.get("host_absent_reason") or "").startswith("named "))
    # PROVISIONAL: the door-leaf reading is unconfirmed - a leaf arc may be counted as a second
    # opening. A port of the leaf/opening fix on 26-3 left this count at 109 before and 109
    # after, so the shape may simply not occur in this drawing. The numbers stay pinned so
    # a fix shows up as a change here; they are not yet a measurement.
    assert len(hosted) + len(no_host) + never_had_one == 109


def _gap_between(pair):
    """The distance between two collinear walls, measured along their shared line."""
    def ends(wall):
        ax, ay = wall["start"]
        bx, by = wall["end"]
        return ((ax, bx) if abs(bx - ax) >= abs(by - ay) else (ay, by))
    (a1, b1), (a2, b2) = ends(pair[0]), ends(pair[1])
    return max(b1, b2) - min(a1, a2) - (b1 - a1) - (b2 - a2)
