"""A fill's lines stay inside the fill, and the drawing's primitive count never carries them.

A hatch is a representation of a filled area, not a set of drawn lines. Counting its lines as
primitives inflates the drawing's own count and gives the picker a hundred lines where a person
sees one floor. The shell's tree materialises them: 8,077 primitives on `a_bu_concrete_xxx-u1`
that this reading does not have, and every one of them is a fill's line.

They are not dropped, either: the fill's record carries them, counted, and the payload says so in
a sentence beside the number.
"""
import re
from pathlib import Path

from continuum_mcp.core_geometry import read_drawing
from continuum_mcp.reader import build_model

CANONICAL = Path("/downloads/26-3.dwg")


def _payload():
    return read_drawing(str(CANONICAL))


def test_the_fill_lines_are_counted_and_the_count_is_a_partition():
    fills = _payload()["counts"]["hatch_fills"]
    assert fills["lines"] == 5001, fills["lines"]
    assert (fills["lines_in_element"] + fills["ambiguous_lines"] + fills["unclaimed_lines"]
            + fills["lines_without_region"]) == fills["lines"], fills
    assert fills["slabs"] == 9, fills["slabs"]
    assert fills["lines_in_fill_elements"] == 4508, fills["lines_in_fill_elements"]


def test_the_hatch_lines_in_the_drawing_are_exactly_the_ones_the_fills_counted():
    _built, drawing, plan = build_model(str(CANONICAL), keep=True)
    # A fill's line is named `{hatch handle}/h0`, `/h1`, ... A block's own primitive is named
    # `{block}/C5C96`, so this counts the fill's `h` form and nothing else. The number must be
    # the fills' own number: a line in the drawing that no fill counted is a line nobody owns,
    # and a line a fill counted that is not in the drawing is a number that came from nowhere.
    fill_lines = [p["handle"] for p in drawing.prims
                  if re.search(r"/h\d+$", str(p.get("handle") or ""))]
    assert len(fill_lines) == plan["counts"]["hatch_fills"]["lines"] == 5001, len(fill_lines)


def test_the_payload_says_in_words_that_a_fill_is_not_lines():
    counts = _payload()["counts"]
    note = counts["hatch_fills_note"]
    assert "5001" in note, note
    assert "not primitives" in note, note
    assert "never a line" in note, note


def test_the_line_budget_is_named_instead_of_silently_spent():
    """The reader stops generating a fill's lines at a budget, and says so by name.

    It stopped at 5,001 lines on this drawing and 23 patterned fills after that had none - the
    same 23 the shell's tree fills with 8,077 lines. Before this, `hatches_capped` read 0 and
    nothing in the payload said a cap had been hit: a partial count that looked complete.
    """
    _built, drawing, _plan = build_model(str(CANONICAL), keep=True)
    hatch = drawing.meta["hatch"]
    assert hatch["line_budget"] == 5000, hatch["line_budget"]
    assert hatch["lines_generated"] == 5001, hatch["lines_generated"]
    assert hatch["fills_left_without_lines"] == 23, hatch["fills_left_without_lines"]
    without = [r for r in hatch["regions"]
               if r.get("pattern") and not r.get("solid") and r.get("loops")
               and not r.get("line_handles")]
    assert len(without) == hatch["fills_left_without_lines"], len(without)
    for region in without:
        assert region.get("lines_not_generated"), region.get("handle")
