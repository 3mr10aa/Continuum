"""One real model call through a locally stored key, recorded with no secret in it.

The key is read from the encrypted store at call time, sent in the Authorization
header, and never returned, logged or echoed. The run log gets the model name, the
latency, the token counts and the HTTP status - never the key.
"""
from __future__ import annotations
import json, time

class ModelCallError(RuntimeError): pass

class ModelCaller:
    def __init__(self, keystore, runlog, *, timeout: float = 60.0):
        self.keystore, self.runlog, self.timeout = keystore, runlog, timeout

    def call(self, *, provider: str, base_url: str, model: str, messages: list,
             api_key: str | None = None, path: str = "/chat/completions",
             extra_headers: dict | None = None, purpose: str = "", keyless: bool = False) -> dict:
        import httpx
        headers = {"Content-Type": "application/json"}
        if not keyless:
            key = api_key if api_key is not None else self.keystore.load(provider)
            headers["Authorization"] = f"Bearer {key}"
        if extra_headers:
            headers.update(extra_headers)
        url = base_url.rstrip("/") + path
        started = time.time()
        status, body, error = None, {}, None
        try:
            with httpx.Client(timeout=self.timeout) as client:
                response = client.post(url, headers=headers, json={"model": model, "messages": messages})
                status = response.status_code
                try: body = response.json()
                except Exception: body = {"raw": response.text[:400]}
                if status >= 400:
                    error = f"HTTP {status}"
        except Exception as exc:
            error = f"{type(exc).__name__}"
        latency_ms = round((time.time() - started) * 1000)
        usage = (body or {}).get("usage") or {}
        text = ""
        try:
            text = body["choices"][0]["message"]["content"]
        except Exception:
            text = ""
        record = {
            "event": "model_call",
            "provider": provider,
            "model": model,
            "purpose": purpose,
            "status": status,
            "latency_ms": latency_ms,
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "total_tokens": usage.get("total_tokens"),
            "error": error,
            "reply_chars": len(text or ""),
        }
        self.runlog.append(record)
        if error:
            raise ModelCallError(f"{provider}/{model} failed: {error}")
        return {"provider": provider, "model": model, "latency_ms": latency_ms,
                "usage": usage, "text": text, "status": status}
