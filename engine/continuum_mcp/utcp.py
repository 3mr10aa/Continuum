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


def manual(tools: Iterable[Any], cwd: str | None = None, command: str = "python") -> dict:
    """The manual, built from the registry itself."""
    template = call_template(command=command, cwd=cwd)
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
        entries.append({
            "name": name,
            "description": description,
            "inputs": _inputs(tool),
            "tool_call_template": template,
        })
    entries.sort(key=lambda item: item["name"])
    return {"manual_version": MANUAL_VERSION, "utcp_version": UTCP_VERSION, "tools": entries}
