# SPDX-License-Identifier: GPL-3.0-or-later
"""One door to many programs: a client for other MCP servers, deny-by-default.

Each downstream server (Revit, AutoCAD, Tekla, ETABS, Blender ...) is a command
in a JSON file the PERSON writes. A downstream tool can be called only if the
person listed it in `allow_tools`, or set `trust_read_only_hints` for that app and
the server itself marks the tool read-only. The model cannot widen this.
"""
from __future__ import annotations

import itertools
import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path

from .version import PRODUCT_VERSION

PASS_ENV = ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "LANG")


class GatewayError(RuntimeError):
    pass


class StdioMCPClient:
    """Newline-delimited JSON-RPC over a child process (MCP stdio transport)."""

    def __init__(self, command, env=None, cwd=None, timeout=60.0):
        self.timeout = timeout
        base = {k: os.environ[k] for k in PASS_ENV if k in os.environ}  # no secrets by default
        try:
            self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL, env={**base, **(env or {})}, cwd=cwd)
        except OSError as exc:
            raise GatewayError(f"cannot start {command[0]!r}: {exc}") from exc
        self._ids = itertools.count(1)
        self._inbox = queue.Queue()
        self._lock = threading.Lock()
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()
        self.server_info = self.request("initialize", {
            "protocolVersion": "2025-11-25", "capabilities": {},
            "clientInfo": {"name": "unified-bim-gateway", "version": PRODUCT_VERSION}}).get("serverInfo", {})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _read(self):
        for line in self.process.stdout:
            try:
                self._inbox.put(json.loads(line.decode("utf-8")))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue  # a server that logs on stdout
        self._inbox.put(None)

    def _send(self, message):
        try:
            self.process.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
            self.process.stdin.flush()
        except (OSError, ValueError) as exc:
            raise GatewayError("the server closed its input") from exc

    def request(self, method, params=None):
        with self._lock:
            number = next(self._ids)
            self._send({"jsonrpc": "2.0", "id": number, "method": method, "params": params or {}})
            deadline = time.monotonic() + self.timeout
            while True:
                try:
                    message = self._inbox.get(timeout=max(0.0, deadline - time.monotonic()))
                except queue.Empty:
                    raise GatewayError(f"{method}: no answer in {self.timeout:.0f} s") from None
                if message is None:
                    raise GatewayError(f"{method}: the server exited")
                if "method" in message:
                    if "id" in message:  # server-to-client request: not supported
                        self._send({"jsonrpc": "2.0", "id": message["id"],
                                    "error": {"code": -32601, "message": "not supported"}})
                    continue
                if message.get("id") != number:
                    continue  # late answer to an earlier, timed-out call
                if "error" in message:
                    raise GatewayError(f"{method}: {message['error'].get('message')}")
                return message.get("result", {})

    def list_tools(self):
        tools, cursor = [], None
        for _ in range(100):
            page = self.request("tools/list", {"cursor": cursor} if cursor else {})
            tools += page.get("tools", [])
            cursor = page.get("nextCursor")
            if not cursor:
                break
        return tools

    def close(self):
        try:
            self.process.stdin.close()  # a well-behaved server exits on end of input
        except OSError:
            pass
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self._reader.join(timeout=2)
        try:
            self.process.stdout.close()
        except OSError:
            pass


class Hub:
    def __init__(self, config_path=None):
        self.apps = {}
        if config_path and Path(config_path).exists():
            self.apps = json.loads(Path(config_path).read_text(encoding="utf-8")).get("apps", {})
        self._clients = {}

    def _client(self, app):
        entry = self.apps.get(app)
        if not entry:
            raise GatewayError(f"unknown app {app!r}")
        if not entry.get("enabled", False):
            raise GatewayError(f"app {app!r} is disabled in the apps file")
        client = self._clients.get(app)
        if client is None or client.process.poll() is not None:
            client = self._clients[app] = StdioMCPClient(entry["command"], entry.get("env"), entry.get("cwd"),
                                                         float(entry.get("timeout", 60)))
        return client

    def allowed(self, app, tool: dict) -> bool:
        entry = self.apps[app]
        if tool["name"] in entry.get("allow_tools", []):
            return True
        return bool(entry.get("trust_read_only_hints") and (tool.get("annotations") or {}).get("readOnlyHint"))

    def list_apps(self) -> list:
        return [{"app": name, "enabled": bool(e.get("enabled")), "description": e.get("description", ""),
                 "status": e.get("status", "")} for name, e in self.apps.items()]

    def tools(self, app: str, query: str = "") -> list:
        out = []
        for tool in self._client(app).list_tools():
            text = (tool["name"] + " " + tool.get("description", "")).lower()
            if all(word in text for word in query.lower().split()):
                out.append({"name": tool["name"], "description": tool.get("description", "")[:300],
                            "inputSchema": tool.get("inputSchema", {}), "allowed": self.allowed(app, tool)})
        return out

    def call(self, app: str, tool: str, arguments: dict) -> dict:
        client = self._client(app)
        found = next((t for t in client.list_tools() if t["name"] == tool), None)
        if found is None:
            raise GatewayError(f"{app} has no tool {tool!r}")
        if not self.allowed(app, found):
            raise GatewayError(f"{app}.{tool} is not allowed. Add it to allow_tools in the apps file "
                               "if you want it to run.")
        return client.request("tools/call", {"name": tool, "arguments": arguments or {}})

    def close(self):
        for client in self._clients.values():
            client.close()
        self._clients.clear()
