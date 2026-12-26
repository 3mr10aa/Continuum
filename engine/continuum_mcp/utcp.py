"""The same tool registry, published as a UTCP manual.

UTCP's value here is that one description of a tool can be reached over any transport with
no wrapper server in front of it. So this is a publication layer and nothing else: the
tools come from the registry the MCP server itself is built from - `list_tools()` on the
same FastMCP object - so there is no second list to drift from the first and no tool that
exists on one surface and not the other.

Published to the 1.1 rules, read from the specification's own pages rather than from
memory. 1.1's real change is a secure-by-default protocol boundary: a manual's call
templates may only invoke tools of a protocol they explicitly allow, so every template here
declares `allowed_communication_protocols: ["mcp"]`. Without it a client reading an
HTTP-discovered manual filters every one of these tools out and the manual is honest and
useless at the same time.

Two independent version fields, and they mean different things. `manual_version` is this
provider's own version of its manual and its tool definitions - ours is 1.1.0, because
this is the 1.1 shape. `utcp_version` is a compatibility value carried for the client, and
the 1.1 documentation's own examples still print "1.0.1"; it is not derived from the
documentation label, so it stays at the value those examples use.

The call template is `mcp` over stdio, because that is what these tools actually are: the
engine's own MCP server, started by the client, with no HTTP wrapper invented to make the
picture look native.

A tool that refuses in some contexts says so in its description. A manual that quietly
leaves out the awkward tools teaches a client that they do not exist, and the client then
plans around a tool it could have used.
"""
from __future__ import annotations

import inspect
import re
from typing import Any, Iterable

MANUAL_VERSION = "1.1.0"
UTCP_VERSION = "1.0.1"

# The sentences a refusal is written with in this tree. A tool whose own code carries one
# of them refuses without approval or without a grant, and its description says so.
_REFUSAL_MARKERS = (
    "ask_or_continue(",
    "require_approval(",
    "PermissionDenied",
    "ApprovalRequired",
)


def _refuses(tool: Any) -> bool:
    """Whether this tool can refuse a call, read from the tool's own code."""
    fn = getattr(tool, "fn", None)
    if fn is None:
        return False
    try:
        source = inspect.getsource(fn)
    except (OSError, TypeError):
        return False
    return any(marker in source for marker in _REFUSAL_MARKERS)


def _inputs(tool: Any) -> dict:
    """The tool's input schema as the registry already publishes it."""
    parameters = getattr(tool, "parameters", None)
    if isinstance(parameters, dict) and parameters:
        return parameters
    schema = getattr(tool, "schema", None)
    if callable(schema):
        try:
            built = schema()
            if isinstance(built, dict) and isinstance(built.get("inputSchema"), dict):
                return built["inputSchema"]
        except Exception:  # noqa: BLE001 - a schema that will not build is not a manual
            pass
    return {"type": "object", "properties": {}}


def call_template(server_name: str = "continuum", command: str = "python",
                  args: Iterable[str] = ("-m", "continuum_mcp"),
                  cwd: str | None = None) -> dict:
    """How a client reaches these tools: the engine's own MCP server over stdio."""
    server: dict[str, Any] = {"command": command, "args": list(args)}
    if cwd:
        server["cwd"] = cwd
    return {
        "call_template_type": "mcp",
        # 1.1's secure default: a template may only invoke tools of a protocol it names.
        # These tools are MCP tools, so the template names mcp and nothing else.
        "allowed_communication_protocols": ["mcp"],
        "config": {"mcpServers": {server_name: server}},
    }


# What a tool needs before it can answer, read from the tool's own body. Three kinds, and the
# rule is written here rather than kept in a list beside the registry: a body that calls the
# desktop bridge needs AutoCAD or Civil 3D with AgbimBridge on this machine; one that calls
# `aps()` needs Autodesk Platform Services credentials; the rest run on what is already here.
#
# A wrapper that hands off to the Autodesk program (`dispatch('name', ...)`) is followed one
# level down to the tool that does the work, because the wrapper's own body says nothing about
# what the work needs. A tool whose body cannot be read is `unknown` and counted, never dropped.
_REQ_LOCAL, _REQ_BRIDGE, _REQ_CLOUD, _REQ_UNKNOWN = "local", "bridge", "cloud_key", "unknown"
_REQ_WHY = {
    _REQ_BRIDGE: "needs AutoCAD or Civil 3D with AgbimBridge running on this machine",
    _REQ_CLOUD: "needs Autodesk Platform Services credentials",
    _REQ_LOCAL: "",
    _REQ_UNKNOWN: "the tool's own body could not be read, so what it needs is not stated",
}


def _autodesk_bodies() -> dict:
    try:
        from .programs.autodesk.gate import _server
        return {name: inspect.getsource(tool.fn) for name, tool in _server.mcp.tools.items()}
    except Exception:  # noqa: BLE001 - a build without the Autodesk program
        return {}


def _requirement(source: str, bodies: dict, depth: int = 0) -> str:
    if "_local.call" in source:
        return _REQ_BRIDGE
    if re.search(r"\baps\(\)", source):
        return _REQ_CLOUD
    match = re.search(r"dispatch\(['\"]([a-z0-9_]+)['\"]", source)
    if match and depth < 2:
        inner = bodies.get(match.group(1), "")
        if inner:
            return _requirement(inner, bodies, depth + 1)
    return _REQ_LOCAL


def _source_of(tool: Any) -> str:
    try:
        return inspect.getsourcefile(getattr(tool, "fn", None)) or ""
    except Exception:  # noqa: BLE001
        return ""


def manual(tools: Iterable[Any], cwd: str | None = None, command: str = "python") -> dict:
    """The manual, built from the registry itself."""
    template = call_template(command=command, cwd=cwd)
    bodies = _autodesk_bodies()
    entries = []
    for tool in tools:
        name = getattr(tool, "name", "") or ""
        if not name:
            continue
        description = getattr(tool, "description", "") or ""
        if _refuses(tool):
            description = (description + " " if description else "") + (
                "Refuses when it has no approval or grant for this action, and says which "
                "one is missing; it does not act partially."
            )
        try:
            body = inspect.getsource(getattr(tool, "fn", None))
            requirement = _requirement(body, bodies)
        except Exception:  # noqa: BLE001 - a tool whose body is not on disk
            requirement = _REQ_UNKNOWN
        # The requirement goes in the description, not in a field of its own: a UTCP 1.1 entry
        # is exactly {name, description, inputs, tool_call_template}, and a client that checks
        # the shape is right to reject anything else. The description is where a reader looks
        # for what a tool is for, so what it needs belongs in the same sentence.
        if _REQ_WHY[requirement]:
            description = (description + " " if description else "") + (
                "Not ready on its own: " + _REQ_WHY[requirement] + ".")
        entries.append({
            "name": name,
            "description": description,
            "inputs": _inputs(tool),
            "tool_call_template": template,
        })
    entries.sort(key=lambda item: item["name"])
    return {"manual_version": MANUAL_VERSION, "utcp_version": UTCP_VERSION, "tools": entries}
