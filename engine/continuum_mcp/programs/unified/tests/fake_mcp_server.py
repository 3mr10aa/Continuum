# SPDX-License-Identifier: GPL-3.0-or-later
"""A stand-in for another program's MCP server (stdio), used only by the tests."""
import json
import os
import sys

TOOLS = [
    {"name": "read_walls", "description": "Read walls", "inputSchema": {"type": "object", "properties": {}},
     "annotations": {"readOnlyHint": True}},
    {"name": "delete_everything", "description": "Delete the model", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "move_wall", "description": "Move a wall", "inputSchema": {"type": "object",
     "properties": {"id": {"type": "string"}}, "required": ["id"]}},
]

for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    method, params = message["method"], message.get("params") or {}
    if method == "initialize":
        result = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
                  "serverInfo": {"name": "fake-app", "version": "1"}}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        name = params["name"]
        # reports whether a secret from the parent environment leaked into this child
        result = {"content": [{"type": "text", "text": json.dumps(
            {"called": name, "arguments": params.get("arguments"),
             "secret_visible": "UNIFIED_TEST_SECRET" in os.environ})}]}
    else:
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": message["id"],
                                     "error": {"code": -32601, "message": "no"}}) + "\n")
        sys.stdout.flush()
        continue
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}) + "\n")
    sys.stdout.flush()
