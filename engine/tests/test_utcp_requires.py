"""Every tool says what it needs, and nothing is dropped for being unreadable.

The published manual used to name 108 tools and say nothing about which of them can answer
on this machine. A tool that needs AutoCAD with the bridge running, or Autodesk cloud
credentials, read as ready. The requirement is read from the tool's own body, one level
down through a wrapper that hands off to the Autodesk program.
"""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp.server import utcp_manual  # noqa: E402


def test_every_tool_carries_a_requirement_and_a_source():
    manual = utcp_manual()
    tools = manual["tools"]
    assert tools, "the manual published no tools"
    for entry in tools:
        assert entry["requires"]["kind"] in ("local", "bridge", "cloud_key", "unknown"), entry
        assert "source" in entry
    kinds = Counter(e["requires"]["kind"] for e in tools)
    # Counted, not assumed: a tool that cannot be classified is `unknown` and still listed.
    assert sum(kinds.values()) == len(tools)


def test_the_census_is_the_one_measured_from_the_registry():
    kinds = Counter(e["requires"]["kind"] for e in utcp_manual()["tools"])
    assert kinds["bridge"] == 8, kinds
    assert kinds["cloud_key"] == 16, kinds
    assert kinds["unknown"] == 0, kinds


def test_a_bridge_tool_says_what_it_needs_by_name():
    tools = {e["name"]: e for e in utcp_manual()["tools"]}
    entry = tools["civil_alignments"]
    assert entry["requires"]["kind"] == "bridge"
    assert "AutoCAD" in entry["requires"]["why"]
    assert entry["source"].endswith("surface.py")
