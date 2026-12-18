"""Minimal legacy-lifecycle MCP server over newline-delimited JSON-RPC stdio.

This increment implements the MCP protocol skeleton plus lightweight tool discovery:
initialize, notifications/initialized, ping, discover, tools/list, and tools/call.
It uses Python's standard library only.
"""
from __future__ import annotations

import json
import logging
import sys
from typing import Any, Callable

PROTOCOL_VERSION = "2025-11-25"
MAX_MESSAGE_BYTES = 1024 * 1024  # 1 MiB, excluding the line terminator.
SUPPORTED_PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
from . import __version__ as _PRODUCT_VERSION

SERVER_INFO = {
    "name": "continuum-unified-autodesk-mcp",
    "version": _PRODUCT_VERSION,
    "title": "CONTINUUM Unified Autodesk MCP Server",
}

PING_TOOL = {
    "name": "ping",
    "title": "Ping",
    "description": "اختبار اتصال بسيط للتأكد من أن خادم CONTINUUM يستقبل وينفذ استدعاءات الأدوات.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "message": {"type": "string", "description": "Optional text to echo back."}
        },
        "additionalProperties": False,
    },
}

APS_AUTH_STATUS_TOOL = {
    "name": "aps_auth_status",
    "title": "APS authentication status",
    "description": (
        "Report cached Autodesk Platform Services authentication metadata only. "
        "Never returns the access token and does not initiate authentication."
    ),
    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
}

DISCOVER_TOOL = {
    "name": "discover",
    "title": "Discover tools",
    "description": (
        "Find tools by case-insensitive substring in name, title, or description. "
        "Returns names, titles, and descriptions only—never schemas. Use tools/list "
        "for full schemas. Limit defaults to 20 and is capped at 100."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Optional case-insensitive substring filter."},
            "limit": {"type": "integer", "minimum": 1, "default": 20,
                      "description": "Maximum results (default 20; values above 100 are clamped to 100)."},
            "include_categories": {"type": "boolean", "default": False,
                      "description": "When true, add the category for each returned tool while preserving the default legacy response."},
        },
        "additionalProperties": False,
    },
}


class ProtocolError(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class MCPServer:
    def __init__(self, auth_client: Any = None) -> None:
        self.initialize_received = False
        self.initialized = False
        self.negotiated_version: str | None = None
        if auth_client is None:
            from .aps_auth import ApsAuthClient
            auth_client = ApsAuthClient()
        self._auth_client = auth_client
        self._tools: dict[str, tuple[dict[str, Any], Callable[[dict[str, Any]], dict[str, Any]]]] = {
            "ping": (PING_TOOL, self._ping),
            "discover": (DISCOVER_TOOL, self._discover),
            "aps_auth_status": (APS_AUTH_STATUS_TOOL, self._aps_auth_status),
        }

    @staticmethod
    def _ping(arguments: dict[str, Any]) -> dict[str, Any]:
        message = arguments.get("message", "pong")
        return {
            "content": [{"type": "text", "text": f"CONTINUUM MCP pong: {message}"}],
            "isError": False,
        }

    def _aps_auth_status(self, _arguments: dict[str, Any]) -> dict[str, Any]:
        status = self._auth_client.status()
        return {
            "content": [{"type": "text", "text": json.dumps(status, separators=(",", ":"))}],
            "isError": False,
        }

    @staticmethod
    def _clamp_discover_limit(limit: int) -> int:
        return min(limit, 100)

    def _discover(self, arguments: dict[str, Any]) -> dict[str, Any]:
        query = arguments.get("query", "")
        needle = query.casefold()
        limit = self._clamp_discover_limit(arguments.get("limit", 20))
        matches: list[dict[str, str]] = []
        for tool, _handler in self._tools.values():
            searchable = "\n".join((tool.get("name", ""), tool.get("title", ""),
                                      tool.get("description", ""))).casefold()
            if not needle or needle in searchable:
                matches.append({
                    "name": tool["name"],
                    "title": tool.get("title", tool["name"]),
                    "description": tool.get("description", ""),
                })
        selected = matches[:limit]
        response = {"tools": selected, "total": len(matches)}
        if arguments.get("include_categories") is True:
            categories = {"ping": "core", "discover": "core", "aps_auth_status": "aps",
                "workspace_list": "workspace", "workspace_read": "workspace", "workspace_write": "workspace",
                "knowledge_ingest": "knowledge", "knowledge_search": "knowledge",
                "knowledge_search_images": "knowledge", "knowledge_search_by_image": "knowledge",
                "web_search": "web", "web_fetch": "web", "web_ingest": "web",
                "agent_run": "agent", "agent_execute_plan": "agent"}
            for item in selected:
                item["category"] = categories.get(item["name"], "core")
            response["tool_categories"] = [{"name": item["name"], "category": item["category"]}
                                            for item in selected]
        return {
            "content": [{"type": "text", "text": json.dumps(response, ensure_ascii=False, separators=(",", ":"))}],
            "isError": False,
        }

    @staticmethod
    def _response(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    @staticmethod
    def _error(request_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
        error: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            error["data"] = data
        return {"jsonrpc": "2.0", "id": request_id, "error": error}

    def handle(self, message: Any) -> dict[str, Any] | None:
        if not isinstance(message, dict):
            return self._error(None, -32600, "Invalid Request")
        if message.get("jsonrpc") != "2.0":
            return self._error(message.get("id"), -32600, "Invalid Request: jsonrpc must be '2.0'")
        method = message.get("method")
        if not isinstance(method, str):
            return self._error(message.get("id"), -32600, "Invalid Request: method must be a string")

        is_notification = "id" not in message
        request_id = message.get("id")
        if is_notification:
            if method == "notifications/initialized":
                if self.initialize_received:
                    self.initialized = True
                return None
            # JSON-RPC notifications never receive a response.
            return None

        if method == "initialize":
            return self._initialize(request_id, message.get("params", {}))
        if method == "ping":
            return self._response(request_id, {})
        if not self.initialized:
            return self._error(request_id, -32002, "Server not initialized")
        if method == "tools/list":
            return self._response(request_id, {"tools": [entry[0] for entry in self._tools.values()]})
        if method == "tools/call":
            return self._call_tool(request_id, message.get("params", {}))
        return self._error(request_id, -32601, f"Method not found: {method}")

    def _initialize(self, request_id: Any, params: Any) -> dict[str, Any]:
        if self.initialize_received:
            return self._error(request_id, -32600, "Already initialized")
        if not isinstance(params, dict):
            return self._error(request_id, -32602, "Invalid params")
        requested = params.get("protocolVersion")
        if not isinstance(requested, str):
            return self._error(request_id, -32602, "protocolVersion is required")
        if requested not in SUPPORTED_PROTOCOL_VERSIONS:
            return self._error(
                request_id,
                -32602,
                "Unsupported protocol version",
                {"supported": list(SUPPORTED_PROTOCOL_VERSIONS), "requested": requested},
            )
        negotiated = requested
        self.negotiated_version = negotiated
        self.initialize_received = True
        return self._response(request_id, {
            "protocolVersion": negotiated,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
            "instructions": (
                "CONTINUUM Unified Autodesk MCP Server base protocol skeleton. "
                "The ping and discover tools are implemented. Autodesk operations are not yet advertised."
            ),
        })

    @staticmethod
    def _validate_arguments(schema: dict[str, Any], arguments: dict[str, Any]) -> str | None:
        """Validate tool arguments against the JSON-Schema subset used by this server."""
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        for property_name in required:
            if property_name not in arguments:
                return f"Missing required property '{property_name}'"
        if schema.get("additionalProperties", True) is False:
            for property_name in arguments:
                if property_name not in properties:
                    return f"Unknown property '{property_name}'; expected no additional properties"
        type_map = {
            "object": dict,
            "string": str,
            "integer": int,
            "number": (int, float),
            "boolean": bool,
            "array": list,
            "null": type(None),
        }
        for property_name, value in arguments.items():
            property_schema = properties.get(property_name)
            if property_schema is None:
                continue
            expected = property_schema.get("type")
            if expected is None:
                continue
            python_type = type_map.get(expected)
            if python_type is None:
                return f"Unsupported schema type '{expected}' for property '{property_name}'"
            # bool subclasses int in Python; JSON Schema does not treat booleans as numbers.
            valid = isinstance(value, python_type)
            if expected == "integer":
                valid = isinstance(value, int) and not isinstance(value, bool)
            elif expected == "number":
                valid = isinstance(value, (int, float)) and not isinstance(value, bool)
            if not valid:
                return f"Invalid property '{property_name}': expected {expected}"
            if expected in ("integer", "number") and "minimum" in property_schema:
                if value < property_schema["minimum"]:
                    return f"Invalid property '{property_name}': must be >= {property_schema['minimum']}"
        return None

    def _call_tool(self, request_id: Any, params: Any) -> dict[str, Any]:
        if not isinstance(params, dict):
            return self._error(request_id, -32602, "Invalid params")
        name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(name, str) or not isinstance(arguments, dict):
            return self._error(request_id, -32602, "name must be a string and arguments must be an object")
        entry = self._tools.get(name)
        if entry is None:
            return self._error(request_id, -32602, f"Unknown tool: {name}")
        schema_error = self._validate_arguments(entry[0].get("inputSchema", {}), arguments)
        if schema_error is not None:
            return self._error(request_id, -32602, schema_error)
        try:
            result = entry[1](arguments)
        except Exception as exc:  # Keep unexpected tool errors inside the JSON-RPC boundary.
            logging.exception("Tool execution failed: %s", name)
            return self._response(request_id, {
                "content": [{"type": "text", "text": f"Tool execution failed: {type(exc).__name__}"}],
                "isError": True,
            })
        return self._response(request_id, result)


class _Utf8Sink:
    """A text sink that puts UTF-8 on the wire even when the console cannot.

    A Windows console is cp1252 by default, and the first Arabic character in a response raised
    UnicodeEncodeError inside the transport - the answer was lost and the stdio server died with
    it. Where the stream can be reconfigured it is (see `force_utf8`); this is the case where it
    cannot, and the transport stays alive instead of dying: the line goes out as UTF-8 bytes when
    there is a byte stream behind it, and otherwise as JSON's own backslash-u escapes, which
    decode back to the same text.
    """

    def __init__(self, stream):
        self.stream = stream

    def write(self, text):
        buffer = getattr(self.stream, "buffer", None)
        if buffer is not None:
            buffer.write(text.encode("utf-8"))
            buffer.flush()
            return len(text)
        self.stream.write(text.encode("ascii", "backslashreplace").decode("ascii"))
        return len(text)

    def flush(self):
        flush = getattr(self.stream, "flush", None)
        if flush is not None:
            flush()


class _Utf8Source:
    """The same for reading: a request written in UTF-8 is decoded as UTF-8, not as cp1252."""

    def __init__(self, stream):
        self.stream = stream

    def readline(self, limit=-1):
        buffer = getattr(self.stream, "buffer", None)
        if buffer is None:
            return self.stream.readline(limit)
        raw = buffer.readline(limit if limit is not None and limit > 0 else -1)
        return raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw


def force_utf8(streams=None) -> list:
    """Put the transport's streams in UTF-8 before the first message, and say what refused.

    The product answers in Arabic. On a Windows console whose code page is not UTF-8, writing
    `ensure_ascii=False` JSON to a cp1252 stream raised UnicodeEncodeError on the first Arabic
    character: the response never left and the stdio server died. Escaping to ASCII would avoid the
    crash and break every non-Latin answer that works today, so the stream is changed, not the
    text.

    Returns the names of the streams that could not be reconfigured - the caller decides what to
    do with them, and `run_stdio` wraps them rather than dying.
    """
    pairs = streams or (("stdin", sys.stdin), ("stdout", sys.stdout), ("stderr", sys.stderr))
    failed = []
    for name, stream in pairs:
        if stream is None:
            continue
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            failed.append(name)
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError, AttributeError):
            failed.append(name)
    return failed


def _configure_logging() -> None:
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(levelname)s %(message)s")


def run_stdio(input_stream: Any = None, output_stream: Any = None) -> int:
    """Run newline-delimited JSON-RPC. Each inbound JSON payload is limited to 1 MiB."""
    source, sink = input_stream, output_stream
    if source is None or sink is None:
        # Before the first message, not per write: the transport decides how it speaks once.
        failed = force_utf8()
        if source is None:
            source = sys.stdin if "stdin" not in failed else _Utf8Source(sys.stdin)
        if sink is None:
            sink = sys.stdout if "stdout" not in failed else _Utf8Sink(sys.stdout)
    server = MCPServer()
    while True:
        # Read at most the limit plus two terminator bytes. If the line is longer,
        # drain its remainder so the next message can still be processed.
        raw_line = source.readline(MAX_MESSAGE_BYTES + 2)
        if raw_line == "":
            break
        has_terminator = raw_line.endswith("\n")
        payload = raw_line[:-1] if has_terminator else raw_line
        if payload.endswith("\r"):
            payload = payload[:-1]
        oversized = len(payload.encode("utf-8")) > MAX_MESSAGE_BYTES
        if oversized or (not has_terminator and len(raw_line) >= MAX_MESSAGE_BYTES + 2):
            while not has_terminator:
                remainder = source.readline(MAX_MESSAGE_BYTES + 2)
                if remainder == "":
                    break
                has_terminator = remainder.endswith("\n")
            logging.error("Rejected inbound message exceeding %d bytes", MAX_MESSAGE_BYTES)
            response = MCPServer._error(None, -32600, "Request message exceeds maximum size")
        else:
            line = payload.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError as exc:
                response = MCPServer._error(None, -32700, "Parse error", {"detail": exc.msg})
            else:
                response = server.handle(message)
        if response is not None:
            sink.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n")
            sink.flush()
    return 0

def main() -> int:
    # The console entry the shell launches: stderr is reconfigured here too, so a log line with
    # Arabic in it cannot take the server down before it has read a single request.
    force_utf8()
    _configure_logging()
    return run_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
