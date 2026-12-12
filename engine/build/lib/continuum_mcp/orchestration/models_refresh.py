"""Item 6 refresh: a provider's model list comes from that provider's own /models endpoint.

A catalogue listing is not an access list. Measured example: a Groq key returned 404
for llama-3.1-8b-instant, a model the bundled catalogue advertises. So the local
catalogue records what the provider actually returned, when, and with which key id -
and keeps the documented list only as a claim to diff against.
"""
from __future__ import annotations
import json, os, time
from pathlib import Path

class ModelCatalog:
    def __init__(self, path: Path):
        self.path = Path(path)

    def _read(self) -> dict:
        if not self.path.exists(): return {}
        try: return json.loads(self.path.read_text(encoding="utf-8"))
        except Exception: return {}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def get(self, provider: str) -> dict:
        return self._read().get(provider, {})

    def all(self) -> dict:
        return self._read()

    def refresh(self, provider: str, api_base: str, *, api_key: str | None = None, keyless: bool = False,
                documented: list | None = None, timeout: float = 30.0) -> dict:
        import httpx
        headers = {"Accept": "application/json"}
        if not keyless:
            if not api_key: raise ValueError("api_key is required unless keyless")
            headers["Authorization"] = f"Bearer {api_key}"
        url = api_base.rstrip("/") + "/models"
        with httpx.Client(timeout=timeout) as client:
            response = client.get(url, headers=headers)
        status = response.status_code
        live, error = [], None
        if status >= 400:
            error = f"HTTP {status}"
        else:
            try:
                payload = response.json()
                rows = payload.get("data") if isinstance(payload, dict) else payload
                live = sorted({str(r.get("id")) for r in rows or [] if isinstance(r, dict) and r.get("id")})
            except Exception:
                error = "response was not a JSON model list"
        documented = documented or []
        entry = {
            "provider": provider, "api_base": api_base, "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "status": status, "error": error, "live_models": live, "live_count": len(live),
            "documented_count": len(documented),
            "documented_but_not_live": sorted(set(documented) - set(live)),
            "live_but_not_documented": sorted(set(live) - set(documented)),
            "source": "provider /models endpoint",
        }
        data = self._read()
        previous = (data.get(provider) or {}).get("live_models") or []
        if error and previous:
            entry["live_models"] = previous
            entry["live_count"] = len(previous)
            entry["stale"] = True
            entry["note"] = "refresh failed; the last successful list is kept and marked stale"
        else:
            entry["stale"] = False
        data[provider] = entry
        self._write(data)
        return entry
