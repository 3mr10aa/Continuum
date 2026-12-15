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
    # Two independent fields: ours is the manual's own version, the other is the
    # compatibility value the specification's own examples carry.
    assert manual["manual_version"] == "1.1.0"
    assert manual["utcp_version"] == "1.0.1"
    for tool in manual["tools"]:
        assert set(tool) == {"name", "description", "inputs", "tool_call_template"}
        assert tool["name"]
        assert isinstance(tool["inputs"], dict) and tool["inputs"].get("type") == "object"
        template = tool["tool_call_template"]
        assert template["call_template_type"] == "mcp"
        # 1.1's secure default: without this a client filters every one of these tools out.
        assert template["allowed_communication_protocols"] == ["mcp"]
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


def test_a_gated_tool_never_loses_its_gate_sentence():
    """The description is the only thing standing between a model and an unapproved write.

    This walks the registry itself, decides from each tool's own source whether the tool
    can refuse, and requires the manual to say so for exactly those tools. A gate added to
    a tool without the sentence, or a sentence left on a tool that cannot refuse, both fail.
    """
    import inspect

    markers = ("ask_or_continue(", "require_approval(", "PermissionDenied", "ApprovalRequired")
    sentence = "Refuses when"
    manual = {tool["name"]: tool for tool in utcp_manual()["tools"]}
    gated, plain = [], []
    for tool in tool_registry()._tool_manager.list_tools():
        fn = getattr(tool, "fn", None)
        try:
            source = inspect.getsource(fn) if fn is not None else ""
        except (OSError, TypeError):
            source = ""
        if any(marker in source for marker in markers):
            gated.append(tool.name)
        else:
            plain.append(tool.name)
    assert gated, "no tool in the registry carries a gate, which cannot be true"
    missing = [name for name in gated if sentence not in manual[name]["description"]]
    assert not missing, f"gated tools whose description does not say they can refuse: {missing}"
    stray = [name for name in plain if sentence in manual[name]["description"]]
    assert not stray, f"tools that cannot refuse still claim they can: {stray}"
