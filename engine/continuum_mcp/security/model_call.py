"""One real model call through a locally stored key, recorded with no secret in it.

The key is read from the encrypted store at call time, sent in the Authorization
header, and never returned, logged or echoed. The run log gets the model name, the
latency, the token counts and the HTTP status - never the key.
"""
from __future__ import annotations
import json, time

# A connection that never opened is not the model's answer: it is the network
# saying nothing. The failure is intermittent - one message lands, the next comes
# back as ConnectError - so the same request is tried again before the person is
# told anything. Only errors raised before a reply starts are retried, and only
# these kinds: a 4xx is an answer, and repeating it would just spend the key.
RETRY_ATTEMPTS = 3
RETRY_BASE_SECONDS = 0.4

def _transient(exc: Exception) -> bool:
    """Whether this is the network failing to connect, not a provider answering."""
    import httpx
    return isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout,
                            httpx.ReadTimeout, httpx.WriteError,
                            httpx.RemoteProtocolError, httpx.NetworkError))


class ModelCallError(RuntimeError):
    """A call that did not come back answered. Carries the status so a caller can record it."""

    def __init__(self, message, *, status=None, provider=None, model=None):
        super().__init__(message)
        self.status, self.provider, self.model = status, provider, model


def answered_call(result: dict) -> bool:
    """Whether a call came back with a completion, not merely with a status below 400.

    The bug this exists to prevent: a 302 from a moved endpoint, or a CDN block page returned with
    200, arrived as "no error" and was recorded as a working key. A call is answered only when the
    response is 2xx AND carries at least one choice AND that choice has non-empty text or a
    tool-call payload.
    """
    if not isinstance(result, dict):
        return False
    status = result.get("status")
    try:
        ok_status = 200 <= int(status) < 300
    except (TypeError, ValueError):
        return False
    if not ok_status:
        return False
    calls = result.get("tool_calls")
    if isinstance(calls, list) and any(
            isinstance(call, dict) and (call.get("id") or call.get("name") or call.get("arguments")
                                        or (call.get("function") or {}).get("name")
                                        or (call.get("function") or {}).get("arguments"))
            for call in calls):
        return True
    if int(result.get("choices") or 0) < 1:
        return False
    return bool((result.get("text") or "").strip())


def unanswered_status(result: dict):
    """The status to record when nothing was answered: the real one, or None (unreachable)."""
    status = (result or {}).get("status")
    try:
        status = int(status)
    except (TypeError, ValueError):
        return None
    return status if status >= 400 else None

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
        attempt = 0
        while True:
            attempt += 1
            status, body, error = None, {}, None
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    response = client.post(url, headers=headers, json={"model": model, "messages": messages})
                    status = response.status_code
                    try: body = response.json()
                    except Exception: body = {"raw": response.text[:400]}
                    if status >= 400:
                        error = f"HTTP {status}"
                break
            except Exception as exc:
                if _transient(exc) and attempt < RETRY_ATTEMPTS:
                    # Recorded, so the log shows the retry instead of a gap.
                    self.runlog.append({"event": "model_call_retry", "provider": provider,
                                        "model": model, "purpose": purpose, "attempt": attempt,
                                        "error": type(exc).__name__})
                    time.sleep(RETRY_BASE_SECONDS * (2 ** (attempt - 1)))
                    continue
                error = f"{type(exc).__name__}"
                break
        latency_ms = round((time.time() - started) * 1000)
        usage = (body or {}).get("usage") or {}
        text = ""
        try:
            text = body["choices"][0]["message"]["content"] or ""
        except Exception:
            text = ""
        if not isinstance(text, str):   # a tool-call reply carries null content
            text = ""
        choices = body.get("choices") if isinstance(body, dict) else None
        choices_count = len(choices) if isinstance(choices, list) else 0
        tool_calls = []
        try:
            tool_calls = choices[0]["message"].get("tool_calls") or []
        except Exception:
            tool_calls = []
        result = {"provider": provider, "model": model, "latency_ms": latency_ms,
                  "usage": usage, "text": text, "status": status,
                  "choices": choices_count, "tool_calls": tool_calls}
        answered = answered_call(result)
        record = {
            "event": "model_call",
            "answered": answered,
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
            raise ModelCallError(f"{provider}/{model} failed: {error}", status=status,
                                 provider=provider, model=model)
        result["answered"] = answered
        return result

    def stream(self, *, provider: str, base_url: str, model: str, messages: list,
               api_key: str | None = None, path: str = "/chat/completions",
               extra_headers: dict | None = None, purpose: str = "", keyless: bool = False):
        """Yield ("delta", text) as each piece arrives, then ("finish", outcome).

        A real stream, not a reply cut into pieces afterwards: the person sees the first words
        while the model is still generating. The finish payload carries the same fields the
        non-streaming path returns, so the caller judges "answered" the same way in both.
        """
        import httpx
        headers = {"Content-Type": "application/json"}
        if not keyless:
            key = api_key if api_key is not None else self.keystore.load(provider)
            headers["Authorization"] = f"Bearer {key}"
        if extra_headers:
            headers.update(extra_headers)
        url = base_url.rstrip("/") + path
        started = time.time()
        attempt = 0
        while True:
            attempt += 1
            status, pieces, finish_reason, usage, tool_calls = None, [], "", {}, []
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    with client.stream("POST", url, headers=headers,
                                       json={"model": model, "messages": messages, "stream": True}) as response:
                        status = response.status_code
                        if status >= 400:
                            self.runlog.append({"event": "model_call", "answered": False,
                                                "provider": provider, "model": model,
                                                "purpose": purpose, "status": status,
                                                "error": f"HTTP {status}", "reply_chars": 0})
                            raise ModelCallError(f"{provider}/{model} failed: HTTP {status}",
                                                 status=status, provider=provider, model=model)
                        ctype = (response.headers.get("content-type") or "").lower()
                        if "event-stream" not in ctype:
                            # A provider that answers with one JSON body does not stream. Read it as a
                            # normal completion rather than finding no deltas and calling it empty.
                            body = json.loads(response.read() or b"{}")
                            try:
                                text_value = body["choices"][0]["message"]["content"] or ""
                            except Exception:
                                text_value = ""
                            choices = body.get("choices") if isinstance(body, dict) else None
                            outcome = {"provider": provider, "model": model, "latency_ms": None,
                                       "usage": (body or {}).get("usage") or {}, "text": text_value,
                                       "status": status,
                                       "choices": len(choices) if isinstance(choices, list) else 0,
                                       "tool_calls": (choices[0]["message"].get("tool_calls") if choices else []) or [],
                                       "finish_reason": (choices[0].get("finish_reason") if choices else "") or ""}
                            outcome["latency_ms"] = round((time.time() - started) * 1000)
                            outcome["answered"] = answered_call(outcome)
                            self.runlog.append({"event": "model_call", "answered": outcome["answered"],
                                                "provider": provider, "model": model, "purpose": purpose,
                                                "status": status, "latency_ms": outcome["latency_ms"],
                                                "reply_chars": len(outcome["text"]), "error": None})
                            yield ("finish", outcome)
                            return
                        for line in response.iter_lines():
                            if not line:
                                continue
                            line = line.strip()
                            if line.startswith("data:"):
                                line = line[5:].strip()
                            else:
                                continue
                            if line == "[DONE]":
                                break
                            try:
                                obj = json.loads(line)
                            except ValueError:
                                continue
                            if obj.get("usage"):
                                usage = obj["usage"]
                            choices = obj.get("choices") or []
                            if not choices:
                                continue
                            choice = choices[0] or {}
                            delta = choice.get("delta") or {}
                            piece = delta.get("content")
                            if isinstance(piece, str) and piece:
                                pieces.append(piece)
                                yield ("delta", piece)
                            if delta.get("tool_calls"):
                                tool_calls.extend(delta["tool_calls"])
                            if choice.get("finish_reason"):
                                finish_reason = choice["finish_reason"]
            except ModelCallError:
                raise
            except Exception as exc:
                # Nothing has been handed to the reader yet, so the whole stream can
                # be asked for again. Once a piece has gone out it cannot be taken
                # back, and a retry would print the answer twice.
                if _transient(exc) and attempt < RETRY_ATTEMPTS and not pieces and status is None:
                    self.runlog.append({"event": "model_call_retry", "provider": provider,
                                        "model": model, "purpose": purpose, "attempt": attempt,
                                        "error": type(exc).__name__})
                    time.sleep(RETRY_BASE_SECONDS * (2 ** (attempt - 1)))
                    continue
                self.runlog.append({"event": "model_call", "answered": False, "provider": provider,
                                    "model": model, "purpose": purpose, "status": status,
                                    "error": type(exc).__name__, "reply_chars": 0})
                raise ModelCallError(f"{provider}/{model} stream failed: {type(exc).__name__}",
                                     status=status, provider=provider, model=model) from exc
            break
        text = "".join(pieces)
        latency_ms = round((time.time() - started) * 1000)
        outcome = {"provider": provider, "model": model, "latency_ms": latency_ms, "usage": usage,
                   "text": text, "status": status, "choices": 1 if (text or tool_calls) else 0,
                   "tool_calls": tool_calls, "finish_reason": finish_reason}
        outcome["answered"] = answered_call(outcome)
        self.runlog.append({"event": "model_call", "answered": outcome["answered"],
                            "provider": provider, "model": model, "purpose": purpose,
                            "status": status, "latency_ms": latency_ms,
                            "reply_chars": len(text), "finish_reason": finish_reason,
                            "prompt_tokens": usage.get("prompt_tokens"),
                            "completion_tokens": usage.get("completion_tokens"),
                            "total_tokens": usage.get("total_tokens"), "error": None})
        yield ("finish", outcome)
