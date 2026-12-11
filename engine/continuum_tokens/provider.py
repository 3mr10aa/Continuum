"""Provider layer for any OpenAI-compatible endpoint.

The module holds the key.  Every call is made here, server-side: the caller
passes a token id, never a value.  Nothing in this module returns a secret, and
every upstream body that ends up in an error is redacted first.

Two entry points:

* :meth:`OpenAICompatProvider.chat` returns a result or raises.
* :meth:`OpenAICompatProvider.chat_stream` always returns an event iterator;
  upstream failures arrive as a terminal ``error`` event, so a UI can treat a
  broken endpoint as ordinary traffic instead of an exception path.
"""

from __future__ import annotations

import http.client
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from .errors import (ProviderAuthError, ProviderHttpError, ProviderRateLimitError,
                     ProviderResponseError, ProviderStreamError, ProviderTimeout,
                     TokensError, ValidationError)

_LOG = logging.getLogger("continuum_tokens.provider")

_BEARER_RE = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{8,}")
_PREVIEW_CHARS = 300


# --------------------------------------------------------------------------
# small value types
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class ProviderConfig:
    base_url: str
    token_id: str
    timeout_s: float = 30.0
    max_response_bytes: int = 4 * 1024 * 1024
    user_agent: str = "continuum-tokens/1.0"


@dataclass(frozen=True)
class ModelInfo:
    id: str
    owned_by: str = ""
    created: int = 0


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class ChatResult:
    id: str
    model: str
    text: str
    tool_calls: tuple = ()
    finish_reason: str = ""
    usage: dict = field(default_factory=dict)
    reasoning: str = ""
    stop_reason: str = ""

    @property
    def is_empty(self):
        """True when the model produced no visible text and asked for no tool.

        A reasoning model that spent its whole budget thinking lands here with
        `reasoning` filled in and `stop_reason` saying why generation stopped,
        so an empty `text` is never the only thing the caller has.
        """
        return not self.text and not self.tool_calls


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: dict
    body: bytes


class StreamHandle:
    """An open streaming response, or a completed non-200 one."""

    __slots__ = ("status", "headers", "_response", "_body")

    def __init__(self, status, headers, body=b"", response=None):
        self.status = status
        self.headers = headers
        self._body = body
        self._response = response

    @property
    def body(self):
        return self._body

    def lines(self):
        if self._response is None:
            return
        for line in self._response:
            yield line

    def close(self):
        if self._response is not None:
            try:
                self._response.close()
            except Exception:
                pass
            self._response = None


# --------------------------------------------------------------------------
# transport
# --------------------------------------------------------------------------
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects.

    urllib copies request headers, including the bearer token, onto a redirect
    target.  A hostile endpoint could use that to collect the key, so a 3xx is
    treated as a failed call instead of being followed.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class UrllibTransport:
    """Standard-library HTTP. Swappable so tests can drive it directly."""

    def __init__(self, opener=None):
        self._opener = opener or urllib.request.build_opener(_NoRedirect())

    def request(self, method, url, headers, body, timeout_s, max_bytes):
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            response = self._opener.open(request, timeout=timeout_s)
        except urllib.error.HTTPError as exc:
            payload = b""
            try:
                payload = exc.read(max_bytes + 1)
            except Exception:
                pass
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
            return HttpResponse(exc.code, dict(exc.headers or {}), payload)
        except urllib.error.URLError as exc:
            self._raise_unreachable(exc, timeout_s)
        except TimeoutError:
            raise ProviderTimeout("the provider did not answer in time",
                                  details={"timeout_s": timeout_s}) from None
        except OSError as exc:
            raise ProviderResponseError("the connection to the provider failed",
                                        code="provider_unreachable",
                                        details={"error": type(exc).__name__}) from None
        with response:
            status = getattr(response, "status", None) or response.getcode()
            payload = response.read(max_bytes + 1)
            return HttpResponse(int(status), dict(response.headers or {}), payload)

    def open_stream(self, method, url, headers, body, timeout_s, max_bytes):
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            response = self._opener.open(request, timeout=timeout_s)
        except urllib.error.HTTPError as exc:
            payload = b""
            try:
                payload = exc.read(max_bytes + 1)
            except Exception:
                pass
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
            return StreamHandle(exc.code, dict(exc.headers or {}), body=payload)
        except urllib.error.URLError as exc:
            self._raise_unreachable(exc, timeout_s)
        except TimeoutError:
            raise ProviderTimeout("the provider did not answer in time",
                                  details={"timeout_s": timeout_s}) from None
        except OSError as exc:
            raise ProviderResponseError("the connection to the provider failed",
                                        code="provider_unreachable",
                                        details={"error": type(exc).__name__}) from None
        status = getattr(response, "status", None) or response.getcode()
        return StreamHandle(int(status), dict(response.headers or {}), response=response)

    @staticmethod
    def _raise_unreachable(exc, timeout_s):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, TimeoutError):
            raise ProviderTimeout("the provider did not answer in time",
                                  details={"timeout_s": timeout_s}) from None
        raise ProviderResponseError(
            "the provider could not be reached", code="provider_unreachable",
            details={"reason": type(reason).__name__ if reason is not None else "unknown"}) from None


# --------------------------------------------------------------------------
# provider
# --------------------------------------------------------------------------
class OpenAICompatProvider:
    """Talks to one OpenAI-compatible base URL with one stored key."""

    def __init__(self, store, config, *, transport=None, collector=None):
        if not hasattr(store, "_resolve_for_call"):
            raise ValidationError("store must be a TokenStore")
        if not isinstance(config, ProviderConfig):
            raise ValidationError("config must be a ProviderConfig")
        parsed = urllib.parse.urlsplit(config.base_url or "")
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValidationError("base_url must be an absolute http or https URL",
                                  details={"base_url": config.base_url})
        if not isinstance(config.token_id, str) or not config.token_id:
            raise ValidationError("token_id must be a non-empty string")
        if not isinstance(config.timeout_s, (int, float)) or config.timeout_s <= 0:
            raise ValidationError("timeout_s must be greater than zero")
        if not isinstance(config.max_response_bytes, int) or config.max_response_bytes < 128:
            raise ValidationError("max_response_bytes must be an integer of at least 128")
        if collector is not None and not (hasattr(collector, "record_call")
                                          and hasattr(collector, "record_reply")):
            raise ValidationError("collector must provide record_call and record_reply")
        self._store = store
        self._config = config
        self._transport = transport or UrllibTransport()
        self._collector = collector
        self._base = config.base_url.rstrip("/")

    # -- public surface ----------------------------------------------------
    def list_models(self):
        secret, generation = self._secret()
        response = self._transport.request(
            "GET", self._url("models"), self._headers(secret, accept="application/json"),
            None, self._config.timeout_s, self._config.max_response_bytes)
        _LOG.debug("provider GET models -> %s (token generation %s)", response.status, generation)
        self._raise_for_status(response, secret)
        payload = self._decode_json(response, secret)
        raw = payload.get("data")
        if not isinstance(raw, list):
            raise ProviderResponseError("the models response has no data list",
                                        details={"status": response.status})
        models = []
        for item in raw:
            if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]:
                created = item.get("created")
                models.append(ModelInfo(id=item["id"],
                                        owned_by=str(item.get("owned_by") or ""),
                                        created=int(created) if isinstance(created, int) else 0))
        return models

    def chat(self, messages, model, *, temperature=None, max_tokens=None,
             tools=None, tool_choice=None):
        self._validate_chat(messages, model)
        body = self._chat_payload(messages, model, stream=False, temperature=temperature,
                                  max_tokens=max_tokens, tools=tools, tool_choice=tool_choice)
        secret, generation = self._secret()
        started = time.perf_counter()
        response = None
        try:
            response = self._transport.request(
                "POST", self._url("chat/completions"),
                self._headers(secret, accept="application/json", json_body=True),
                body, self._config.timeout_s, self._config.max_response_bytes)
            _LOG.debug("provider POST chat/completions -> %s (token generation %s)",
                       response.status, generation)
            self._raise_for_status(response, secret)
            payload = self._decode_json(response, secret)
            choices = payload.get("choices")
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                raise ProviderResponseError("the chat response has no choices",
                                            details={"status": response.status})
        except TokensError as exc:
            self._collect_call(model=model, status=getattr(response, "status", None),
                               latency_s=time.perf_counter() - started, error=exc)
            raise
        latency = time.perf_counter() - started
        choice = choices[0]
        message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        text = message.get("content")
        if not isinstance(text, str):
            text = ""
        if text:
            text = _redact_text(text, secret)
        reasoning = _reasoning_text(message)
        if reasoning:
            reasoning = _redact_text(reasoning, secret)
        calls = []
        for item in message.get("tool_calls") or []:
            if not isinstance(item, dict):
                continue
            function = item.get("function") if isinstance(item.get("function"), dict) else {}
            calls.append(ToolCall(id=str(item.get("id") or ""),
                                  name=str(function.get("name") or ""),
                                  arguments=str(function.get("arguments") or "")))
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        finish = choice.get("finish_reason")
        finish = finish if isinstance(finish, str) else ""
        result = ChatResult(id=str(payload.get("id") or ""),
                            model=str(payload.get("model") or model),
                            text=text, tool_calls=tuple(calls),
                            finish_reason=finish, usage=dict(usage),
                            reasoning=reasoning, stop_reason=finish or "unknown")
        self._collect_call(model=result.model, status=response.status, latency_s=latency,
                           usage=result.usage, stop_reason=result.stop_reason)
        self._collect_reply(model=result.model, text=result.text, reasoning=result.reasoning,
                            tool_calls=result.tool_calls, stop_reason=result.stop_reason,
                            usage=result.usage)
        return result

    def chat_stream(self, messages, model, *, temperature=None, max_tokens=None,
                    tools=None, tool_choice=None):
        """Return an iterator of stream events. Never raises for upstream faults."""
        self._validate_chat(messages, model)
        body = self._chat_payload(messages, model, stream=True, temperature=temperature,
                                  max_tokens=max_tokens, tools=tools, tool_choice=tool_choice)
        secret, generation = self._secret()
        return self._events(body, model, secret, generation)

    # -- streaming internals ----------------------------------------------
    def _events(self, body, model, secret, generation):
        started = time.perf_counter()

        def fail(exc, status=None):
            self._collect_call(model=model, status=status,
                               latency_s=time.perf_counter() - started, stream=True, error=exc)
            return _error_event(exc)

        try:
            handle = self._transport.open_stream(
                "POST", self._url("chat/completions"),
                self._headers(secret, accept="text/event-stream", json_body=True),
                body, self._config.timeout_s, self._config.max_response_bytes)
        except TokensError as exc:
            yield _error_event(exc)
            return
        _LOG.debug("provider POST chat/completions stream -> %s (token generation %s)",
                   handle.status, generation)
        if handle.status < 200 or handle.status >= 300:
            try:
                self._raise_for_status(HttpResponse(handle.status, handle.headers, handle.body), secret)
            except TokensError as exc:
                yield fail(exc, status=handle.status)
                return
            yield fail(ProviderHttpError("the provider rejected the request",
                                         details={"status": handle.status}), status=handle.status)
            return

        text_parts = []
        reasoning_parts = []
        redactor = _Redactor(secret)
        calls = {}
        finish = ""
        usage = {}
        stream_id = ""
        terminated = False
        yield {"event": "start", "model": model, "id": None}
        try:
            for raw in handle.lines():
                line = raw.decode("utf-8", "replace").strip()
                if not line or line.startswith(":"):
                    continue
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    terminated = True
                    break
                try:
                    frame = json.loads(data)
                except Exception:
                    raise ProviderStreamError(
                        "a stream frame was not valid JSON", code="provider_stream_malformed",
                        details={"partial_text": "".join(text_parts)}) from None
                if not isinstance(frame, dict):
                    raise ProviderStreamError(
                        "a stream frame was not a JSON object", code="provider_stream_malformed",
                        details={"partial_text": "".join(text_parts)})
                if isinstance(frame.get("id"), str) and frame["id"]:
                    stream_id = frame["id"]
                if isinstance(frame.get("usage"), dict) and frame["usage"]:
                    usage = dict(frame["usage"])
                    yield {"event": "usage", "usage": usage}
                for choice in frame.get("choices") or []:
                    if not isinstance(choice, dict):
                        continue
                    delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
                    content = delta.get("content")
                    if isinstance(content, str) and content:
                        text_parts.append(content)
                        safe = redactor.feed(content)
                        if safe:
                            yield {"event": "text", "delta": safe}
                    thought = _reasoning_text(delta)
                    if thought:
                        reasoning_parts.append(thought)
                        yield {"event": "reasoning", "delta": thought}
                    for item in delta.get("tool_calls") or []:
                        if not isinstance(item, dict):
                            continue
                        try:
                            index = int(item.get("index") or 0)
                        except (TypeError, ValueError):
                            index = 0
                        slot = calls.setdefault(index, {"id": "", "name": "", "arguments": ""})
                        if item.get("id"):
                            slot["id"] = str(item["id"])
                        function = item.get("function") if isinstance(item.get("function"), dict) else {}
                        if function.get("name"):
                            slot["name"] += str(function["name"])
                        if function.get("arguments"):
                            slot["arguments"] += str(function["arguments"])
                        yield {"event": "tool_call_delta", "index": index,
                               "id": item.get("id"),
                               "name": function.get("name"),
                               "arguments_delta": str(function.get("arguments") or "")}
                    if choice.get("finish_reason"):
                        finish = str(choice["finish_reason"])
        except ProviderStreamError as exc:
            yield _error_event(exc)
            return
        except (OSError, http.client.HTTPException) as exc:
            yield fail(ProviderStreamError(
                "the stream was interrupted before it finished",
                code="provider_stream_interrupted",
                details={"error": type(exc).__name__, "partial_text": "".join(text_parts)}),
                status=handle.status)
            return
        finally:
            handle.close()

        tail = redactor.flush()
        if tail:
            yield {"event": "text", "delta": tail}
        final_text = _redact_text("".join(text_parts), secret)
        final_reasoning = _redact_text("".join(reasoning_parts), secret)
        final_stop = finish or "unknown"
        if not terminated and not finish:
            yield fail(ProviderStreamError(
                "the stream ended without a terminator", code="provider_stream_truncated",
                details={"partial_text": final_text}), status=handle.status)
            return
        final_calls = [{"id": calls[i]["id"], "name": calls[i]["name"],
                        "arguments": calls[i]["arguments"]} for i in sorted(calls)]
        self._collect_call(model=model, status=handle.status,
                           latency_s=time.perf_counter() - started, stream=True,
                           usage=usage, stop_reason=final_stop)
        self._collect_reply(model=model, text=final_text, reasoning=final_reasoning,
                            tool_calls=final_calls, stop_reason=final_stop, usage=usage)
        yield {
            "event": "done",
            "id": stream_id,
            "model": model,
            "text": final_text,
            "reasoning": final_reasoning,
            "stop_reason": final_stop,
            "tool_calls": final_calls,
            "finish_reason": finish,
            "usage": usage,
        }

    # -- the local collector ----------------------------------------------
    def _collect_call(self, *, model, status, latency_s, usage=None, stop_reason="",
                      stream=False, error=None):
        if self._collector is None:
            return
        self._collector.record_call(
            provider=self._base, model=str(model), status=status,
            latency_s=round(float(latency_s), 6), stream=bool(stream),
            usage=dict(usage or {}), stop_reason=stop_reason,
            error_code=str(getattr(error, "code", "") or "") if error is not None else "",
            error_message=str(error) if error is not None else "")

    def _collect_reply(self, *, model, text, reasoning="", tool_calls=(), stop_reason="",
                       usage=None):
        if self._collector is None:
            return
        serialised = []
        for call in tool_calls or ():
            if isinstance(call, dict):
                serialised.append({"id": str(call.get("id") or ""),
                                   "name": str(call.get("name") or ""),
                                   "arguments": str(call.get("arguments") or "")})
            else:
                serialised.append({"id": call.id, "name": call.name,
                                   "arguments": call.arguments})
        self._collector.record_reply(provider=self._base, model=str(model), text=text,
                                     reasoning=reasoning, tool_calls=serialised,
                                     stop_reason=stop_reason, usage=dict(usage or {}))

    # -- internals ---------------------------------------------------------
    def _secret(self):
        return self._store._resolve_for_call(self._config.token_id)

    def _url(self, path):
        return "%s/%s" % (self._base, path)

    def _headers(self, secret, *, accept, json_body=False):
        headers = {"Authorization": "Bearer " + secret,
                   "Accept": accept,
                   "User-Agent": self._config.user_agent}
        if json_body:
            headers["Content-Type"] = "application/json"
        return headers

    def _chat_payload(self, messages, model, *, stream, temperature, max_tokens,
                      tools, tool_choice):
        payload = {"model": model, "messages": list(messages), "stream": bool(stream)}
        if temperature is not None:
            payload["temperature"] = temperature
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if tools:
            payload["tools"] = list(tools)
            if tool_choice is not None:
                payload["tool_choice"] = tool_choice
        return json.dumps(payload).encode("utf-8")

    @staticmethod
    def _validate_chat(messages, model):
        if not isinstance(messages, (list, tuple)) or not messages:
            raise ValidationError("messages must be a non-empty list")
        for index, message in enumerate(messages):
            if not isinstance(message, dict) or not isinstance(message.get("role"), str) \
                    or not message["role"]:
                raise ValidationError("messages[%d] must be an object with a role" % index,
                                      details={"index": index})
        if not isinstance(model, str) or not model.strip():
            raise ValidationError("model must be a non-empty string")

    def _raise_for_status(self, response, secret):
        status = response.status
        if 200 <= status < 300:
            return
        details = {"status": status,
                   "body_preview": self._redact(response.body, secret)}
        if status == 401:
            raise ProviderAuthError("the provider rejected the credential", details=details)
        if status in (402, 403):
            raise ProviderHttpError(
                "the provider refused the request: the key may lack permission for this "
                "model, the account may be out of quota, or billing may not be set up",
                details=details)
        if status == 429:
            details["retry_after_s"] = _retry_after(response.headers)
            raise ProviderRateLimitError("the provider is rate limiting", details=details)
        if status == 413:
            raise ProviderHttpError(
                "the request was too large for the provider: shorten the message "
                "history, the tool definitions or the attached content",
                details=details)
        if status >= 500:
            raise ProviderHttpError("the provider returned a server error", details=details)
        raise ProviderHttpError("the provider rejected the request", details=details)

    def _decode_json(self, response, secret):
        if len(response.body) > self._config.max_response_bytes:
            raise ProviderResponseError("the provider response was too large",
                                        code="provider_response_too_large",
                                        details={"limit_bytes": self._config.max_response_bytes})
        try:
            payload = json.loads(response.body.decode("utf-8"))
        except Exception:
            raise ProviderResponseError("the provider did not return JSON",
                                        details={"status": response.status,
                                                 "body_preview": self._redact(response.body, secret)}) from None
        if not isinstance(payload, dict):
            raise ProviderResponseError("the provider returned JSON that is not an object",
                                        details={"status": response.status})
        return payload

    @staticmethod
    def _redact(body, secret):
        """Redact an upstream body, then truncate it for an error preview."""
        return _redact_text(body, secret)[:_PREVIEW_CHARS]


def _secret_forms(secret):
    """Every shape the resolved key can take in text we are about to keep.

    A JSON body escapes a quote as \\" and a backslash as \\\\, so replacing only
    the raw value leaves the escaped copy behind.  The percent-encoded form
    covers a key echoed back inside a URL or a form body.
    """
    if not secret:
        return ()
    forms = {secret}
    try:
        forms.add(json.dumps(secret)[1:-1])
    except Exception:
        pass
    try:
        forms.add(urllib.parse.quote(secret, safe=""))
    except Exception:
        pass
    return tuple(sorted((form for form in forms if form), key=len, reverse=True))


def _redact_text(body, secret):
    """Remove the resolved key from text, in every shape it can appear in."""
    if isinstance(body, (bytes, bytearray)):
        text = bytes(body).decode("utf-8", "replace")
    else:
        text = str(body or "")
    for form in _secret_forms(secret):
        text = text.replace(form, "[redacted]")
    return _BEARER_RE.sub("Bearer [redacted]", text)


class _Redactor:
    """Redact a text stream without missing a key split across two deltas.

    Only a suffix that is a genuine prefix of the key is held back, so ordinary
    text is emitted immediately and the window does not wait for a buffer to
    fill.  A delta that ends mid-key keeps that partial key in the buffer until
    the rest of it arrives.
    """

    def __init__(self, secret):
        self._secret = secret
        self._forms = _secret_forms(secret)
        self._buffer = ""

    def _hold(self):
        if not self._forms:
            return 0
        limit = min(len(form) for form in self._forms) - 1
        for length in range(min(limit, len(self._buffer)), 0, -1):
            tail = self._buffer[-length:]
            for form in self._forms:
                if form.startswith(tail):
                    return length
        return 0

    def feed(self, delta):
        self._buffer += delta
        cut = len(self._buffer) - self._hold()
        if cut <= 0:
            return ""
        out, self._buffer = self._buffer[:cut], self._buffer[cut:]
        return _redact_text(out, self._secret)

    def flush(self):
        out, self._buffer = _redact_text(self._buffer, self._secret), ""
        return out


def _retry_after(headers):
    raw = None
    for key, value in (headers or {}).items():
        if str(key).lower() == "retry-after":
            raw = value
            break
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return None


def _reasoning_text(container):
    """The reasoning a model sent, whichever of the two field names it used."""
    for key in ("reasoning", "reasoning_content"):
        value = container.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _error_event(exc):
    return {"event": "error", "error": exc.to_dict()}
