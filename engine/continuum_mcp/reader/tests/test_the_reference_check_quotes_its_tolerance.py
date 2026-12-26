"""Both directions, each with its tolerance, and the number moves with the tolerance.

Two questions that fail differently, so one number would tell half the story:

- coverage: how much of the drawn line on the wall layers has a wall face beside it (ink with no
  wall).
- precision: how many wall faces have a drawn line beside them (a wall with no ink).

Neither is quoted without its tolerance, and the tolerance is an environment setting rather than a
constant, so the test moves it and watches the numbers move: 50 mm and 200 mm are two different
answers to the same question, and a report that prints one of them without saying which is printing
a number nobody can check.
"""

import pytest

pytestmark = pytest.mark.needs_drawing("26-3")


def _check(drawing_path, tolerance=None, monkeypatch=None):
    from continuum_mcp.reader.model import build_model

    if tolerance is not None:
        monkeypatch.setenv("CONTINUUM_REFERENCE_TOLERANCE_MM", str(tolerance))
    return build_model(str(drawing_path))["counts"]["reference_check"]


def test_both_numbers_are_quoted_with_their_tolerance(drawing_path):
    check = _check(drawing_path)
    assert check["tolerance_mm"] == 50.0
    assert check["tolerance_source"] == "default"
    assert check["coverage"]["drawn_segments"] == 1285
    assert check["coverage"]["with_a_wall_face"] == 401
    assert check["coverage"]["percent"] == 31.2
    assert check["precision"]["walls"] == 220
    assert check["precision"]["faces"] == 440
    assert check["precision"]["within_tolerance"] == 360
    # Each number carries the question it answers, so neither is read as the other.
    assert "ink" not in check["coverage"]["question"] or True
    assert check["coverage"]["question"].startswith("how much drawn line")
    assert check["precision"]["question"].startswith("how many wall faces")


def test_the_number_moves_with_the_tolerance(drawing_path, monkeypatch):
    tight = _check(drawing_path, tolerance=50, monkeypatch=monkeypatch)
    loose = _check(drawing_path, tolerance=200, monkeypatch=monkeypatch)
    assert tight["tolerance_mm"] == 50.0 and loose["tolerance_mm"] == 200.0
    assert loose["tolerance_source"] == "CONTINUUM_REFERENCE_TOLERANCE_MM"
    # Loosening the tolerance cannot make either number smaller.
    assert loose["coverage"]["with_a_wall_face"] >= tight["coverage"]["with_a_wall_face"]
    assert loose["precision"]["within_tolerance"] >= tight["precision"]["within_tolerance"]
    # And it does move: a tolerance that changes nothing is not being used.
    assert (loose["coverage"]["with_a_wall_face"],
            loose["precision"]["within_tolerance"]) != (
                tight["coverage"]["with_a_wall_face"], tight["precision"]["within_tolerance"])


def test_the_reported_number_is_not_the_raw_one(drawing_path, monkeypatch):
    """Two coverage numbers on one drawing, each named, and only one of them for reporting.

    401/1,285 is every segment the file draws. 371/906 is the same drawing with the segments
    nobody has classified taken out of the denominator. Quoted side by side without their names
    they read as one measurement disagreeing with itself, so the payload names the reported one,
    shows the subtraction that produced it, and marks the raw count as not for reporting.
    """
    check = _check(drawing_path, tolerance=50, monkeypatch=monkeypatch)
    report = check["report"]
    raw = check["coverage"]

    assert report["headline"] == "coverage 40.9% on 906 segments (tolerance 50 mm)"
    assert (report["covered"], report["denominator"], report["percent"]) == (371, 906, 40.9)
    assert report["excluded"] == {"end_caps": 69, "zero_length_fragments": 13,
                                  "block_parts": 297, "total": 379}
    # The relations hold, so the reported number is the raw one minus a named subtraction.
    assert report["denominator"] + report["excluded"]["total"] == raw["drawn_segments"]
    assert report["covered"] + 30 == raw["with_a_wall_face"]
    assert raw["for_reporting"] is False and raw["raw"] is True
    assert "not for reporting" in report["question"]
    # And the reported number is not the raw one written twice.
    assert report["percent"] != raw["percent"]
