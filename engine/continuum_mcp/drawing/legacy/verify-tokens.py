"""Independent read of one run.log through the MCP server's own parser.

Usage:  python3 verify-tokens.py <path to run.log>

It imports the server module, so it parses the log with the same code the tools use, and prints
the status the parser reaches plus every coverage field it can see. Nothing is sent anywhere.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server

if len(sys.argv) != 2:
    raise SystemExit("usage: verify-tokens.py <run.log>")

path = os.path.abspath(sys.argv[1])
state = server.read_log(path)
summary = {key: value for key, value in state.items() if key != "events"}
print(json.dumps(summary, indent=1, sort_keys=True))
print("events:", len(state.get("events", [])))
for event in state.get("events", []):
    if event.get("status") in ("COMPLETE", "PAUSED", "FAILED", "coverage"):
        print("marker:", json.dumps(event, sort_keys=True))
