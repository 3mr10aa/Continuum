"""Where a collapsing model's loop starts, and where it does not.

`repeated_span_cut` decides how much of an answer a person keeps. Two ways it can be wrong, and
both are visible: cut too eagerly and a normal answer loses its last sentence; cut too late and
the person reads the same paragraph until they close the window.

The review asked for boundary tests in English, Arabic and multibyte text, because the function
counts characters and Arabic and emoji are not one byte each.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.http_api import repeated_span_cut

SENTENCE = "The wall is 3.2 metres long and it carries no load. "
ARABIC = "الجدار طوله ٣٫٢ متر ومش شايل حمل. "


class RepeatedSpanCutTests(unittest.TestCase):
    def test_a_repeated_english_sentence_is_cut_where_it_starts(self):
        unit = SENTENCE.strip() + " "
        text = "Answer: " + unit * 4
        cut = repeated_span_cut(text)
        self.assertIsNotNone(cut)
        self.assertEqual(text[:cut], "Answer: " + unit)

    def test_a_repeated_arabic_sentence_is_cut_where_it_starts(self):
        unit = ARABIC.strip() + " "
        text = "الإجابة: " + unit * 4
        cut = repeated_span_cut(text)
        self.assertIsNotNone(cut)
        self.assertEqual(text[:cut], "الإجابة: " + unit)

    def test_multibyte_text_is_counted_in_characters_not_bytes(self):
        unit = "🧱" * 30 + " "
        text = "start " + unit * 3
        cut = repeated_span_cut(text)
        self.assertIsNotNone(cut, "an emoji loop was not seen")
        self.assertEqual(text[:cut], "start ")

    def test_an_ordinary_answer_is_left_alone(self):
        text = ("The plan shows three walls and one column. " * 2
                + "The column is 400 by 400 millimetres. " + "Nothing repeats here.")
        self.assertIsNone(repeated_span_cut(text))

    def test_a_short_word_repeated_is_a_sentence_not_a_loop(self):
        # "لا لا لا" is something a person writes; the minimum span is what separates the two.
        self.assertIsNone(repeated_span_cut("لا لا لا"))

    def test_a_loop_shorter_than_the_minimum_span_is_not_cut(self):
        unit = "x" * 10
        self.assertIsNone(repeated_span_cut(unit * 5, unit_min=24))

    def test_text_shorter_than_the_repeats_cannot_loop(self):
        self.assertIsNone(repeated_span_cut("short answer"))
        self.assertIsNone(repeated_span_cut(""))

    def test_the_cut_is_the_start_of_the_loop_not_the_end_of_the_text(self):
        unit = "ab" * 20 + " "
        text = "intro " + unit * 3
        cut = repeated_span_cut(text)
        self.assertEqual(cut, len("intro "))


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
