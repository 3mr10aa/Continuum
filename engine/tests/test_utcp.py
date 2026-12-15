"""The UTCP manual is the MCP registry, published - not a second list beside it."""
import json

import pytest

from continuum_mcp import server as server_module
from continuum_mcp import utcp
from continuum_mcp.server import tool_registry, utcp_manual


@pytest.fixture(autouse=True)
def real_registry(monkeypatch):
    """A real FastMCP, whatever a test earlier in the run left behind.

    One of the suite's tests swaps FastMCP for a stand-in that has no tool manager, and it
    stays swapped. Without this, these tests would assert against the stand-in rather than
    against the registry the product actually publishes.
    """
    from mcp.server.fastmcp import FastMCP as RealFastMCP
    monkeypatch.setattr(server_module, "FastMCP", RealFastMCP, raising=False)
    monkeypatch.setattr(server_module, "_REGISTRY", None)
    yield


def _registry_names():
    return {t.name for t in tool_registry()._tool_manager.list_tools()}


def test_every_tool_in_the_registry_is_in_the_manual():
    manual = utcp_manual()
    names = [tool["name"] for tool in manual["tools"]]
    assert len(names) == len(set(names)), "a tool appears twice"
    assert set(names) == _registry_names(), "the manual and the registry disagree about which tools exist"


def test_the_manual_carries_the_1_0_manual_fields():
    manual = utcp_manual()
    assert manual["manual_version"] == "1.0.0"
    assert manual["utcp_version"] == "1.0.1"
    for tool in manual["tools"]:
        assert set(tool) == {"name", "description", "inputs", "tool_call_template"}
        assert tool["name"]
        assert isinstance(tool["inputs"], dict) and tool["inputs"].get("type") == "object"
        template = tool["tool_call_template"]
        assert template["call_template_type"] == "mcp"
        server = template["config"]["mcpServers"]["continuum"]
        assert server["command"] and server["args"] == ["-m", "continuum_mcp"]
        assert server["cwd"], "a client cannot start the server without a directory"


def test_a_tool_that_refuses_says_so_in_its_description():
    manual = utcp_manual()
    refusing = [t for t in manual["tools"] if "Refuses when" in t["description"]]
    assert refusing, "no tool in the registry documents that it can refuse, which cannot be true"
    # and the ones that do not refuse are not decorated with it
    plain = [t for t in manual["tools"] if "Refuses when" not in t["description"]]
    assert plain, "every tool claims to refuse, which cannot be true either"


def test_the_manual_is_json_and_stable():
    first = json.dumps(utcp_manual(), sort_keys=True)
    second = json.dumps(utcp_manual(), sort_keys=True)
    assert first == second, "two reads of the manual differ"
