"""A model that collapses repeats itself, and the person should not have to read it.

qwen3-0.6b answered correctly twice and then looped: one sentence seven times and then "لا لا
لا". The path was working; the model had run out. The stream stops at the loop and the answer up
to that point stands, which is what these cases pin down.
"""
from __future__ import annotations

from continuum_mcp.http_api import repeated_span_cut


def test_a_sentence_repeated_is_cut_to_one():
    sentence = "الخرسانة المسلحة فيها حديد. "
    cut = repeated_span_cut(sentence * 4)
    assert cut is not None
    assert sentence * 4 > sentence * 3           # the loop was there
    assert (sentence * 4)[:cut] == sentence      # one copy is what stands


def test_the_seven_fold_loop_he_photographed():
    loop = "مرحبا! كيف يمكنني مساعدتك اليوم؟ " * 7
    cut = repeated_span_cut(loop)
    assert cut is not None
    assert cut < len(loop)


def test_ordinary_text_is_left_alone():
    plain = "الخرسانة المسلحة فيها حديد، والعادية لأ. الفرق في الشد."
    assert repeated_span_cut(plain) is None


def test_a_short_triple_is_a_sentence_not_a_loop():
    assert repeated_span_cut("لا لا لا") is None


def test_english_loop_is_caught_too():
    loop = "I can help you with that. " * 5
    assert repeated_span_cut(loop) is not None
