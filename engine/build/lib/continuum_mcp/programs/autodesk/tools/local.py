"""Client for the desktop bridge (desktop_bridge/AgbimBridge) running inside a live
AutoCAD or Civil 3D session on the engineer's Windows machine.
Env: AGBIM_BRIDGE_URL (default http://127.0.0.1:41780).
Token (MANDATORY, the bridge rejects requests without it): AGBIM_BRIDGE_TOKEN, otherwise read
from the file the bridge writes at startup: %LOCALAPPDATA%\\Agbim\\bridge.token."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path


class BridgeError(Exception):
    pass


def token_file() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Agbim" / "bridge.token"


def token() -> str:
    t = os.environ.get("AGBIM_BRIDGE_TOKEN")
    if t:
        return t
    f = token_file()
    if f.exists():
        return f.read_text(encoding="utf-8").strip()
    raise BridgeError(f"no bridge token: set AGBIM_BRIDGE_TOKEN or start AutoCAD with AgbimBridge "
                      f"(it writes {f}). See RUNBOOK.md section 4.")


def check_output_name(name: str) -> str:
    """Mirror of the bridge's Guard.OutputPath, so bad names fail before reaching AutoCAD."""
    if not name or Path(name).name != name or "/" in name or "\\" in name or ".." in name:
        raise BridgeError("name must be a bare file name, e.g. 'plan_v2.dwg' (saved in the bridge output root)")
    if not name.lower().endswith(".dwg"):
        raise BridgeError("only .dwg output")
    return name


def call(route: str, body: dict | None = None, timeout: float = 600) -> dict:
    base = os.environ.get("AGBIM_BRIDGE_URL", "http://127.0.0.1:41780").rstrip("/")
    data = json.dumps(body or {}).encode("utf-8")
    h = {"Content-Type": "application/json; charset=utf-8"}
    h["X-Agbim-Token"] = token()
    req = urllib.request.Request(base + route, data=data, headers=h, method="POST")
    # bypass any HTTP proxy for the local bridge
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise BridgeError(f"bridge {route} HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:800]}")
    except (urllib.error.URLError, OSError) as e:
        raise BridgeError(f"bridge not reachable at {base} ({e}). Is AutoCAD/Civil 3D open with "
                          f"AgbimBridge.dll NETLOADed? See RUNBOOK.md section 4.")
