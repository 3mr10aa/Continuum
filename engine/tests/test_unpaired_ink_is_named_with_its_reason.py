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
    # 906, then 899 when the layer's own caps widened its thickness list, then 787 segments, and
    # 460 primitives now. Two causes, both named: a facade wall is built from a face on a wall
    # layer and a partner on another layer, so it is no body, and reading only the bodies counted
    # 112 of those faces as ink that became nothing; and a polyline splits into several segments,
    # so counting segments counted one primitive many times. A primitive is one owner.
    assert ink["count"] == 460, ink["count"]
    assert ink["segments"] == 787, ink["segments"]
    assert sum(ink["by_reason"].values()) == ink["count"], ink["by_reason"]
    assert sum(ink["by_layer"].values()) == ink["count"], ink["by_layer"]
    # Four reasons, each a different answer to "why is this line not a wall": too short to be a
    # wall, no parallel line at the thickness, a parallel line that is itself on no wall, and a
    # parallel line another wall took. The last three were one sentence, and only one of them
    # was true for a given line.
    assert len(ink["by_reason"]) == 4, ink["by_reason"]
    assert ink["by_reason"]["shorter than the shortest wall (450 mm)"] == 360, ink["by_reason"]
    assert ink["by_reason"]["a parallel line exists but another wall took it"] == 14, ink["by_reason"]
    assert ink["by_reason"]["a parallel line at the layer thickness is part of no wall"] == 19, ink["by_reason"]


def test_one_primitive_is_named_once():
    ink = _ink()
    # A polyline on a wall layer splits into several segments. Counting segments counted one
    # primitive many times - 758 entries for 400 primitives - and a primitive that is a wall's
    # face was listed beside the wall that owns it.
    handles = [entry["handle"] for entry in ink["named"]]
    assert len(handles) == len(set(handles)), "a handle is named more than once"
    assert ink["segments"] >= ink["count"], ink
    # The list stops after the first twenty short primitives, and it says so: what it leaves out
    # is counted beside it, because a list that stops at twenty and says nothing reads exactly
    # like a list of twenty.
    assert ink["named_count"] == len(ink["named"]), ink
    assert ink["named_count"] + ink["not_named"] == ink["count"], ink
    assert sum(entry["segments"] for entry in ink["named"]) <= ink["segments"], ink


def test_every_named_line_carries_its_layer_its_length_and_its_reason():
    ink = _ink()
    assert ink["named"], ink
    # Every line with no parallel partner and every line whose partner another body took is named;
    # the short ones are a detail and twenty of them are enough to say what they look like.
    assert len(ink["named"]) == 120, len(ink["named"])
    kinds = [entry["reason_kind"] for entry in ink["named"]]
    assert kinds.count("no parallel line at this layer's thickness") == 67, kinds.count(
        "no parallel line at this layer's thickness")
    for entry in ink["named"]:
        assert entry["prim"] and entry["layer"] and entry["reason"], entry
        assert entry["length_mm"] > 0, entry
        assert entry["segments"] >= 1, entry
        assert entry["handle"], entry
        assert entry["reason_kind"] in ink["by_reason"], entry
    # A named line whose reason is about a partner names that partner, and the partner's length
    # travels with it: "another wall took it" without saying which line is not a reason.
    for entry in ink["named"]:
        if entry["reason_kind"] not in ("no parallel line at this layer's thickness",
                                        "shorter than the shortest wall (450 mm)"):
            assert entry.get("partner"), entry
            assert entry.get("partner_length_mm") is not None, entry
