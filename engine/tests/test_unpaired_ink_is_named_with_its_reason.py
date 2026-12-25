"""A line on a wall layer that became no wall is named, with the reason it did not.

The pairing rule leaves lines out. Before this, they vanished: the wall count said nothing about
them and nothing else named them, so a rule that drops real ink looked exactly like a clean
reading. Every line on a wall layer is now accounted for - in a body, or in `unpaired_ink` with
the reason - and the reasons add up to the count.
"""
from pathlib import Path

from continuum_mcp.core_geometry import read_drawing

CANONICAL = Path("/downloads/26-3.dwg")


def _ink():
    return read_drawing(str(CANONICAL))["counts"]["unpaired_ink"]


def test_the_reasons_add_up_to_the_count():
    ink = _ink()
    # 906 until the layer's own caps widened its thickness list: seven segments that had no
    # partner at the old list's thicknesses now pair, so the ink that became no wall is 899.
    assert ink["count"] == 899, ink["count"]
    assert sum(ink["by_reason"].values()) == ink["count"], ink["by_reason"]
    assert sum(ink["by_layer"].values()) == ink["count"], ink["by_layer"]
    # Three reasons and no fourth: a line too short to be a wall, a line with no parallel partner
    # at its layer's thickness, and a line whose partner another body took.
    assert len(ink["by_reason"]) == 3, ink["by_reason"]
    assert ink["by_reason"]["shorter than the shortest wall (450 mm)"] == 758, ink["by_reason"]


def test_every_named_line_carries_its_layer_its_length_and_its_reason():
    ink = _ink()
    assert ink["named"], ink
    # Every line with no parallel partner and every line whose partner another body took is named;
    # the short ones are a detail and twenty of them are enough to say what they look like.
    assert len(ink["named"]) == 161, len(ink["named"])
    reasons = [entry["reason"] for entry in ink["named"]]
    assert reasons.count("no parallel line at this layer's thickness") == 104, reasons.count(
        "no parallel line at this layer's thickness")
    for entry in ink["named"]:
        assert entry["prim"] and entry["layer"] and entry["reason"], entry
        assert entry["length_mm"] > 0, entry
        assert entry["reason"] in ink["by_reason"], entry
