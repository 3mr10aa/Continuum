"""A plan with walls and no stated height still builds, and says where its height came from.

A drawing that opens in 2D and not in 3D is refused by the user outright. The height used when
the file states none is 3000 mm, and it is not silent: every element carries
`height_source: "default"`, and a height the caller gives is `declared`.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp.reader import build_model  # noqa: E402
from continuum_mcp.reader.model import DEFAULT_WALL_HEIGHT_MM  # noqa: E402

PLAN = ROOT / "continuum_mcp" / "reader" / "tests" / "data" / "room-no-openings.dxf"


def test_a_plan_with_no_stated_height_uses_the_named_default():
    model = build_model(PLAN)
    assert model["walls"], "the fixture has to carry walls for this to mean anything"
    assert model["wall_height"] == DEFAULT_WALL_HEIGHT_MM
    assert model["wall_height_source"] == "default"
    for wall in model["walls"]:
        assert wall["height"] == DEFAULT_WALL_HEIGHT_MM
        assert wall["height_source"] == "default"


def test_a_height_the_caller_states_is_declared_and_used_as_given():
    model = build_model(PLAN, wall_height=2700.0)
    assert model["wall_height"] == 2700.0
    assert model["wall_height_source"] == "declared"
    assert all(w["height_source"] == "declared" for w in model["walls"])
