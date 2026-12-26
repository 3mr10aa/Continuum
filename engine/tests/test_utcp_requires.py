"""Every tool says what it needs, and nothing is dropped for being unreadable.

The published manual used to name 108 tools and say nothing about which of them can answer
on this machine. A tool that needs AutoCAD with the bridge running, or Autodesk cloud
credentials, read as ready. The requirement is read from the tool's own body, one level
down through a wrapper that hands off to the Autodesk program.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp.server import utcp_manual  # noqa: E402


def test_the_entry_shape_is_the_one_utcp_1_1_states():
    """The requirement rides in the description: a 1.1 entry has exactly four keys."""
    for entry in utcp_manual()["tools"]:
        assert set(entry) == {"name", "description", "inputs", "tool_call_template"}, entry


def test_the_census_is_the_one_measured_from_the_registry():
    tools = utcp_manual()["tools"]
    assert tools
    said = [e for e in tools if "Not ready on its own:" in e["description"]]
    # 8 bridge + 16 cloud: every one of them says so in its own description, and the 84 that
    # run here say nothing they do not need to.
    assert len(said) == 24, len(said)
    assert len(tools) == 108, len(tools)


def test_a_bridge_tool_says_what_it_needs_by_name():
    tools = {e["name"]: e for e in utcp_manual()["tools"]}
    entry = tools["civil_alignments"]
    assert "AutoCAD" in entry["description"]
    assert "Civil 3D" in entry["description"]


def test_a_local_tool_is_not_marked():
    tools = {e["name"]: e for e in utcp_manual()["tools"]}
    assert "Not ready on its own" not in tools["geometry_to_model"]["description"]
