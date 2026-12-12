"""Self-learning memory: every failure and every verified fix is stored as a lesson.
Agents query lessons before retrying, so the same mistake is not repeated.
Store: JSONL at $AUTODESK_MCP_HOME/lessons.jsonl (default ~/.autodesk_mcp).
A lesson only becomes 'verified' when a fix was confirmed against the real software.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path


def _path() -> Path:
    home = Path(os.environ.get("AUTODESK_MCP_HOME", Path.home() / ".autodesk_mcp"))
    home.mkdir(parents=True, exist_ok=True)
    return home / "lessons.jsonl"


def record(topic: str, problem: str, fix: str = "", verified: bool = False,
           product: str = "", tags: list[str] | None = None) -> dict:
    item = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "topic": topic,
            "product": product, "problem": problem, "fix": fix, "verified": verified,
            "tags": tags or []}
    with _path().open("a", encoding="utf-8") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")
    return item


def query(text: str = "", product: str = "", verified_only=False, limit=20) -> list[dict]:
    p = _path()
    if not p.exists():
        return []
    words = [w for w in re.findall(r"\w+", text.lower()) if len(w) > 2]
    scored = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            it = json.loads(line)
        except ValueError:
            continue
        if product and it.get("product") not in ("", product):
            continue
        if verified_only and not it.get("verified"):
            continue
        hay = json.dumps(it, ensure_ascii=False).lower()
        score = sum(hay.count(w) for w in words) if words else 1
        if score:
            scored.append((score + (2 if it.get("verified") else 0), it))
    scored.sort(key=lambda s: (-s[0], s[1]["ts"]), reverse=False)
    return [it for _, it in scored[:limit]]


def auto_record(tool: str, args: dict, exc: Exception):
    try:
        safe = {k: (v if len(str(v)) < 200 else str(v)[:200] + "…") for k, v in args.items()}
        record(topic=f"tool:{tool}", problem=f"{type(exc).__name__}: {str(exc)[:1500]} | args={safe}",
               tags=["auto"])
    except Exception:
        pass
