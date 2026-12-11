"""Minimal, dependency-free MCP server over stdio (JSON-RPC 2.0, newline-delimited).

Implements: initialize, notifications/initialized, ping, tools/list, tools/call.
Kept stdlib-only on purpose so the server runs anywhere Python 3.10+ exists,
independent of MCP SDK version churn.
"""
from __future__ import annotations

import json
import sys
import traceback
from dataclasses import dataclass
from typing import Any, Callable

SUPPORTED_VERSIONS = ["2025-06-18", "2025-03-26", "2024-11-05"]


@dataclass
class Tool:
    name: str
    description: str
    schema: dict
    fn: Callable[..., Any]
    group: str = "misc"


class ToolError(Exception):
    """Raised by tools for expected, user-facing failures."""


class MCPServer:
    def __init__(self, name: str, version: str):
        self.name, self.version = name, version
        self.tools: dict[str, Tool] = {}
        self.audit_tools: set[str] = set()

    def tool(self, name: str, description: str, properties: dict | None = None,
             required: list[str] | None = None, group: str = "misc"):
        schema = {"type": "object", "properties": properties or {},
                  "required": required or [], "additionalProperties": False}

        def deco(fn):
            if name in self.tools:
                raise ValueError(f"duplicate tool {name}")
            self.tools[name] = Tool(name, description, schema, fn, group)
            return fn
        return deco

    # ---- dispatch -------------------------------------------------------
    def handle(self, msg: dict) -> dict | None:
        method, mid = msg.get("method"), msg.get("id")
        params = msg.get("params") or {}
        if mid is None:  # notification
            return None
        try:
            if method == "initialize":
                req = params.get("protocolVersion")
                ver = req if req in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0]
                result = {"protocolVersion": ver,
                          "capabilities": {"tools": {"listChanged": False}},
                          "serverInfo": {"name": self.name, "version": self.version},
                          "instructions": self.instructions()}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": [{"name": t.name, "description": t.description,
                                     "inputSchema": t.schema} for t in self.tools.values()]}
            elif method == "tools/call":
                result = self.call_tool(params.get("name"), params.get("arguments") or {})
            else:
                return _err(mid, -32601, f"Method not found: {method}")
            return {"jsonrpc": "2.0", "id": mid, "result": result}
        except Exception as e:  # protocol-level failure
            return _err(mid, -32603, f"{type(e).__name__}: {e}")

    def call_tool(self, name: str, args: dict) -> dict:
        tool = self.tools.get(name)
        if not tool:
            return _tool_result({"error": f"Unknown tool {name}"}, True)
        missing = [r for r in tool.schema["required"] if r not in args]
        if missing:
            return _tool_result({"error": f"Missing arguments: {missing}"}, True)
        audited = name in self.audit_tools
        try:
            res = tool.fn(**args)
            if audited:
                _audit(name, args, "ok", res)
            return _tool_result(res, False)
        except ToolError as e:
            if audited:
                _audit(name, args, "error", str(e))
            return _tool_result({"error": str(e)}, True)
        except Exception as e:
            from .lessons import auto_record
            auto_record(name, args, e)
            if audited:
                _audit(name, args, "error", f"{type(e).__name__}: {e}")
            return _tool_result({"error": f"{type(e).__name__}: {e}",
                                 "trace": traceback.format_exc(limit=4)}, True)

    def instructions(self) -> str:
        """Generated from the live registry so the tool index can never drift."""
        groups: dict[str, list[str]] = {}
        for t in self.tools.values():
            groups.setdefault(t.group, []).append(t.name)
        index = "\n".join(f"  {g}: {', '.join(n)}" for g, n in groups.items())
        return f"{INSTRUCTIONS}\nTools ({len(self.tools)}):\n{index}"

    def serve_stdio(self):
        # Force UTF-8 on every OS (Windows consoles default to cp1252 and break Arabic text)
        for s in (sys.stdin, sys.stdout):
            if hasattr(s, "reconfigure"):
                s.reconfigure(encoding="utf-8", newline="\n" if s is sys.stdout else None)
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                out = _err(None, -32700, "Parse error")
            else:
                out = self.handle(msg)
            if out is not None:
                sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
                sys.stdout.flush()


def _audit(tool: str, args: dict, outcome: str, result):
    """Append one line per write-tool call to $AUTODESK_MCP_HOME/audit.jsonl. Never raises."""
    import os, time
    from pathlib import Path
    try:
        home = Path(os.environ.get("AUTODESK_MCP_HOME", Path.home() / ".autodesk_mcp"))
        home.mkdir(parents=True, exist_ok=True)
        short = lambda v: v if len(json.dumps(v, default=str)) < 300 else "(omitted)"
        line = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "tool": tool, "outcome": outcome,
                "args": {k: short(v) for k, v in args.items()},
                "result": short(result) if not isinstance(result, dict) else
                {k: short(v) for k, v in result.items() if k in ("ok", "saved", "path", "rvt", "status", "run",
                                                                  "bytes", "verified_in_db", "error", "out_dxf")}}
        with (home / "audit.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
    except Exception:
        pass


def _err(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def _tool_result(data: Any, is_error: bool) -> dict:
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=2, default=str)
    res = {"content": [{"type": "text", "text": text}], "isError": is_error}
    if isinstance(data, dict):
        res["structuredContent"] = data
    return res


INSTRUCTIONS = """Unified Autodesk bridge. Loop: SENSE (read real data: dwg_extract, md_properties)
-> PLAN (canonical model: geometry_to_model) -> ACT (model_to_revit / da_* tools)
-> VERIFY (model_verify, then re-extract and compare). Never report success without a
VERIFY step. Record every failure/fix with lessons_record and consult lessons_query
before retrying. A human engineer approves all outputs; outputs are drafts."""
