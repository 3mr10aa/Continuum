"""Why two protocol tests see process.stdout as None on Windows.

tests/test_protocol.py runs the server with subprocess.run(..., input=<str>, text=True,
capture_output=True) and, on Windows, gets a CompletedProcess with returncode 0, stderr "" and
stdout None. That is not a shape subprocess.run produces for that call. This script asks the
question the traceback cannot: the same call four ways, printing the type and the repr of what
comes back, so the difference between the shapes names the cause.

It reads nothing from the engine and changes nothing. Run it from the repository root:

    python tools/windows-audit/stdio_probe.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "engine"

MESSAGES = [
    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-11-25", "capabilities": {},
        "clientInfo": {"name": "stdio-probe", "version": "1.0"}}},
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
        "name": "ping", "arguments": {"message": "subprocess-ok"}}},
]
PAYLOAD = "".join(json.dumps(item) + "\n" for item in MESSAGES)


def one(label: str, payload, **kwargs) -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT)
    try:
        process = subprocess.run([sys.executable, str(ROOT / "server.py")], input=payload,
                                 cwd=str(ROOT), env=env, timeout=30, **kwargs)
    except Exception as exc:                       # noqa: BLE001 - the shape is the answer
        return {"case": label, "raised": f"{type(exc).__name__}: {exc}"}
    return {
        "case": label,
        "kwargs": {k: (v if not isinstance(v, int) else v) for k, v in kwargs.items() if k != "input"},
        "returncode": process.returncode,
        "process_repr": repr(process),
        "stdout_type": type(process.stdout).__name__,
        "stdout_repr": repr(process.stdout)[:300],
        "stderr_type": type(process.stderr).__name__,
        "stderr_repr": repr(process.stderr)[:300],
    }


def main() -> int:
    print("platform:", sys.platform, "python:", sys.version.split()[0])
    print("PYTHONIOENCODING:", os.environ.get("PYTHONIOENCODING"))
    print("PYTHONUTF8:", os.environ.get("PYTHONUTF8"))
    print("PYTHONLEGACYWINDOWSSTDIO:", os.environ.get("PYTHONLEGACYWINDOWSSTDIO"))
    print("stdout encoding here:", getattr(sys.stdout, "encoding", None))
    print()
    cases = [
        one("text+capture_output (the failing call)", PAYLOAD, text=True, capture_output=True),
        one("text, explicit pipes", PAYLOAD, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE),
        one("bytes input, capture_output", PAYLOAD.encode("utf-8"), capture_output=True),
        one("text, input as bytes", PAYLOAD.encode("utf-8"), text=True, capture_output=True),
        one("text, no capture (inherits this console)", PAYLOAD, text=True),
    ]
    print(json.dumps(cases, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
