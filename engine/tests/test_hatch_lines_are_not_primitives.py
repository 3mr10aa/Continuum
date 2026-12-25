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
    # 5,001 until the line budget was removed: the budget stopped the reader at 5,001 lines and
    # 23 fills kept none of theirs. The patterns ask for 12,886, and one fill is still capped by
    # the per-hatch limit of 1,500 - that cap is counted by name (`hatches_capped`).
    assert fills["lines"] == 12886, fills["lines"]
    assert (fills["lines_in_element"] + fills["ambiguous_lines"] + fills["unclaimed_lines"]
            + fills["lines_without_region"]) == fills["lines"], fills
    # 9 until the budget was removed. The seventeen fills that kept no lines were the seventeen
    # plates this reading was missing, and the shell's tree - which never had the budget - read
    # the same twenty-six. The count matched the drawing, not the two trees.
    assert fills["slabs"] == 26, fills["slabs"]
    assert fills["lines_in_fill_elements"] == 11840, fills["lines_in_fill_elements"]


def test_the_hatch_lines_in_the_drawing_are_exactly_the_ones_the_fills_counted():
    _built, drawing, plan = build_model(str(CANONICAL), keep=True)
    # A fill's line is named `{hatch handle}/h0`, `/h1`, ... A block's own primitive is named
    # `{block}/C5C96`, so this counts the fill's `h` form and nothing else. The number must be
    # the fills' own number: a line in the drawing that no fill counted is a line nobody owns,
    # and a line a fill counted that is not in the drawing is a number that came from nowhere.
    fill_lines = [p["handle"] for p in drawing.prims
                  if re.search(r"/h\d+$", str(p.get("handle") or ""))]
    # The drawing carries 70 lines more than the fills count: those belong to the 38 records
    # that carry no boundary, so no fill can own them. The difference is named here rather than
    # absorbed by an equality that would have to be false about one of the two numbers.
    assert len(fill_lines) == plan["counts"]["hatch_fills"]["lines"] + 70 == 12956, len(fill_lines)


def test_the_payload_says_in_words_that_a_fill_is_not_lines():
    counts = _payload()["counts"]
    note = counts["hatch_fills_note"]
    assert "12886" in note, note
    assert "not primitives" in note, note
    assert "never a line" in note, note


def test_the_line_budget_is_gone_and_a_cap_that_fires_is_named():
    """There is no default cap, and the one cap that is left says which fill it stopped.

    The reader stopped at 5,000 lines before this and said nothing: 5,001 lines drawn, 23 fills
    with none, and `hatches_capped` reading 0. The budget is now unset by default and set only by
    name through READER_HATCH_LINE_BUDGET; the per-hatch limit of 1,500 stays, and a fill it
    stops is counted with its handle and the number of lines it kept.
    """
    _built, drawing, _plan = build_model(str(CANONICAL), keep=True)
    hatch = drawing.meta["hatch"]
    assert hatch["line_budget"] is None, hatch["line_budget"]
    assert hatch["lines_generated"] == 12956, hatch["lines_generated"]
    assert hatch["fills_left_without_lines"] == 0, hatch["fills_left_without_lines"]
    assert hatch["hatches_capped"] == 1, hatch["hatches_capped"]
    capped = [r for r in hatch["regions"] if r.get("lines_capped_at")]
    assert len(capped) == 1, capped
    assert capped[0]["lines_capped_at"] == 1500, capped[0]
    assert len(capped[0]["line_handles"]) == 1501, len(capped[0]["line_handles"])
