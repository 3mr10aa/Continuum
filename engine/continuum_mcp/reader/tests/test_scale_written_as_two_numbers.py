# SPDX-License-Identifier: GPL-3.0-or-later
"""A scale written as two numbers on one line, and the two cases that tell it from a guess.

08-.dwg writes its scale as "1" and "100" as separate texts under "مقياس الرسم", twice, and the
field said the sheet has no scale. 26-3 writes two different scales and the field must keep saying
it has two. The three cases here are the rule: a pair beside the words that name it is a scale, a
pair with no such words is not, and two different scales are still two answers.
"""
from __future__ import annotations

from pathlib import Path

from continuum_mcp.reader.drawing import Drawing
from continuum_mcp.reader.identity import identity


def _sheet(prims: list) -> Drawing:
    layers = {"BORDER": {"role": "frame"}, "0": {"role": "other"},
              "P-KT-TEXT": {"role": "frame"}}
    return Drawing(Path("sheet.dxf"), prims, layers, {}, [])


def _text(text: str, at: tuple, layer: str = "BORDER", height: float = 182.3) -> dict:
    return {"type": "text", "text": text, "layer": layer, "insertion_pt": list(at),
            "pts": [list(at)], "height": height}


# The words that name a scale, as 08-.dwg carries them: an Arabic keyboard on an English layout.
_LABEL = "lrdhS HgvsL"


def test_two_numbers_on_one_line_beside_the_words_that_name_a_scale_are_one_scale():
    drawing = _sheet([_text(_LABEL, (0.0, 830.0)),
                      _text("1", (-876.0, 198.4)),
                      _text("100", (-1470.0, 224.1))])
    read = identity(drawing)
    assert read["scale"] == "1:100", read["scale_candidates"]
    assert read["scale_ambiguous"] is False
    assert read["scale_source"]["written_as"] == "two adjacent numbers"


def test_the_same_two_numbers_with_no_scale_words_are_not_a_scale():
    drawing = _sheet([_text("1", (-876.0, 198.4)),
                      _text("100", (-1470.0, 224.1))])
    read = identity(drawing)
    assert read["scale"] is None
    assert read["scale_candidates"] == []


def test_two_different_scales_written_as_text_are_still_two_answers():
    drawing = _sheet([_text("1 : 1", (0.0, 0.0), "P-KT-TEXT"),
                      _text("1:100", (1000.0, 0.0), "P-KT-TEXT")])
    read = identity(drawing)
    assert read["scale"] is None
    assert read["scale_ambiguous"] is True
    assert {c["scale"] for c in read["scale_candidates"]} == {"1:1", "1:100"}


def test_a_pair_far_from_the_words_that_name_a_scale_is_not_a_scale():
    """The distance is the guard, and it needs its own case: without one, removing it changes
    nothing in the tests, and a check that passes when its subject is removed is not a check.

    A sheet carries dimension numbers and a scale label somewhere else; the two are not one scale.
    """
    drawing = _sheet([_text(_LABEL, (0.0, 0.0)),
                      _text("1", (200000.0, 400000.0)),
                      _text("100", (200594.0, 400026.0))])
    read = identity(drawing)
    assert read["scale"] is None
    assert read["scale_candidates"] == []


def test_one_label_read_four_times_is_one_label():
    """A title block's scale arrived four times because the block is placed four times. The count
    beside the scale said four were written; it says one now, and the answer does not change."""
    prim = _text("1:100", (0.0, 0.0), "P-KT-TEXT")
    drawing = _sheet([prim, dict(prim), dict(prim), dict(prim)])
    read = identity(drawing)
    assert read["scale"] == "1:100"
    assert len(read["scale_candidates"]) == 1, read["scale_candidates"]
