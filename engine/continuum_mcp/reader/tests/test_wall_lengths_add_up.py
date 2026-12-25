# SPDX-License-Identifier: GPL-3.0-or-later
"""The wall-length rows add up to the total, and the total is summed by code.

On 25 December two people added the same column in their heads in the same hour and both got it
wrong: 1,231,064.3 was written where 1,325,464.3 belongs, because the doors of the interior row
were left out. A total that a person types is a defect waiting to happen, so this test fails the
moment the printed total and the rows it claims to cover disagree.
"""
from __future__ import annotations

from .corpus import require

DRAWING = require("26-3")


def test_the_two_totals_are_the_sum_of_the_rows():
    from continuum_mcp.reader import build_model

    model, _, _ = build_model(str(DRAWING), keep=True)
    w = model["wall_lengths"]
    solid = w["interior"]["solid"] + w["facade"]["solid"] + w["curved"]["through_openings"]
    through = (w["interior"]["through_openings"] + w["facade"]["through_openings"]
               + w["curved"]["through_openings"])
    assert abs(w["totals"]["solid"] - solid) < 0.05, f"solid total {w['totals']['solid']} != {solid}"
    assert abs(w["totals"]["through_openings"] - through) < 0.05, \
        f"through total {w['totals']['through_openings']} != {through}"


def test_every_row_says_what_its_own_openings_are():
    from continuum_mcp.reader import build_model

    model, _, _ = build_model(str(DRAWING), keep=True)
    for name in ("interior", "facade"):
        row = model["wall_lengths"][name]
        assert row["solid"] <= row["through_openings"] + 0.05, f"{name}: solid is longer than the wall"
        assert abs(row["solid"] + row["opening_length"] - row["through_openings"]) < 0.05, \
            f"{name}: solid + openings != through ({row})"
    facade = model["wall_lengths"]["facade"]
    assert abs(facade["extent"] - facade["solid"] - facade["opening_length"]
               - facade["corner_zone"]) < 0.05, "the facade parts do not add up to its extent"


def test_an_unmeasured_opening_is_not_a_zero_width_opening():
    """`None` summed as 0.0 is a value in the place of an absence.

    Eighteen doors on 26-3 carry a handle, a station and a host and no width. Subtracting zero
    for them leaves the wall looking complete: the length is claimed as solid when the opening in
    it was never measured. The wall is named instead.
    """
    from continuum_mcp.reader import build_model

    model, _, _ = build_model(str(DRAWING), keep=True)
    lengths = model["wall_lengths"]
    unmeasured = lengths["interior"]["openings_unmeasured"] + lengths["facade"]["openings_unmeasured"]
    if not unmeasured:
        return  # this drawing measured every opening; nothing to claim
    assert lengths["walls_short_of_measure"]["count"] > 0, \
        "openings with no measured width, and no wall named as short of measure"
    for wall in lengths["walls_short_of_measure"]["walls"]:
        assert isinstance(wall, str) and wall, "a wall is named by its id"
    for name in ("interior", "facade"):
        row = lengths[name]
        assert row["solid"] + row["opening_length"] <= row["through_openings"] + 0.05, \
            f"{name}: a solid length was claimed over an opening nobody measured"
