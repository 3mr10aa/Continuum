"""Every number on the drawing header names the set it counts.

Three different sets reach one screen: what the model accepted, what the file declares, and what
a second recogniser offered and this one refused. example_2000 printed 0, 2 and 24 walls on one
page with nothing saying which was which, and a reader takes one of them and builds on it. The
labels are the fix, so they are pinned here: the header clause and the refusal clause each have
to say whose number they are.
"""
from pathlib import Path

CORE = Path(__file__).resolve().parents[2] / "shell-slint" / "src" / "core" / "mod.rs"


def test_the_wall_count_says_it_is_the_model_s():
    text = CORE.read_text(encoding="utf-8")
    # The sentence was split into segments on 25 December (the units work), so the two counts
    # are two format strings now, and each one still names the set it counts.
    assert '"{} حائط في الموديل{}"' in text, (
        "the header prints a wall count without saying it is the model's own")
    assert '"{drawn_openings} من {} فتحة في الموديل"' in text, (
        "the header prints an opening count without saying it is the model's own")


def test_a_refused_candidate_says_it_is_a_different_set():
    text = CORE.read_text(encoding="utf-8")
    assert "اترفضت (مجموعة تانية، مش اللي في الموديل)" in text, (
        "a refused candidate count is printed beside the model's own with nothing separating them")
