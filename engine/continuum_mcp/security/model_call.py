"""One real model call through a locally stored key, recorded with no secret in it.

The key is read from the encrypted store at call time, sent in the Authorization
header, and never returned, logged or echoed. The run log gets the model name, the
latency, the token counts and the HTTP status - never the key.
"""
from __future__ import annotations
import json, re, time
from urllib.parse import urlsplit


# What every call asks for, explicitly. The server's own defaults decided this before and
# the request was not deterministic: the 0.6B answered a correct chat request with the tail
# of its system line ("بالعربية وباختصار.") because nothing in the request pinned the
# sampling. These are the numbers the local model was measured with - greedy, no nucleus
# cut, and a cap that stops a model which never emits an end token.
SAMPLING = {"temperature": 0, "top_p": 1, "max_tokens": 512}

# A turn that offers tools needs room for the call itself. The 512 above was measured on a
# plain answer; a model that thinks in prose before it emits a tool call was cut at 512 and
# the turn arrived with no tool_call at all, which reads as a model that chose no tool - the
# CI chain step failed on exactly that, with reply_cut_short in its log. A cap only stops a
# model that never emits an end token, so more room here costs nothing but the stop it keeps.
TOOL_MAX_TOKENS = 4096

# The local model runs with a context the engine knows (-c 2048 in local_runtime/manifest.py).
# A budget larger than the room left after the prompt is not a budget: llama-server stops at once
# with finish_reason "length" and no content, which the chat then reports as a reply cut short and
# no tool call. So for a caller that knows its context the tool budget is what the context leaves.
TOOL_MIN_TOKENS = 512
PROMPT_MARGIN_TOKENS = 64
CHARS_PER_TOKEN = 3.0


def estimate_prompt_tokens(messages: list, tools: list | None = None) -> int:
    """A deliberately pessimistic count of what the prompt will cost.

    Three characters per token: English runs nearer four and Arabic nearer two, so this
    over-counts rather than under-counts, which is the direction that leaves room.
    """
    chars = 0
    for message in messages or []:
        chars += len(str(message.get("content") or ""))
        chars += len(str(message.get("name") or "")) + len(str(message.get("role") or ""))
        for call in message.get("tool_calls") or []:
            chars += len(json.dumps(call, ensure_ascii=False))
        chars += 4
    if tools:
        chars += len(json.dumps(tools, ensure_ascii=False))
    return int(chars / CHARS_PER_TOKEN) + 1


# What a request may assume when nobody told it the context. A provider that declares no context
# is not a provider with unlimited room: the old default sent a flat 4096 on top of whatever the
# prompt cost, so a 2171-token prompt went out as 6267 against a 4096 context and survived only
# because the model stopped by itself. 8192 is the smallest window the providers this app talks
# to commonly serve, and the budget is computed from it like any other - never a constant.
ASSUMED_CONTEXT_TOKENS = 8192


def tool_budget(messages: list, tools: list | None, context: int | None) -> int:
    """The output budget for this turn: always what the context leaves, never a constant.

    `context` is the window the server was started with when the caller knows it, and the
    assumed window when it does not. Either way the answer is context minus the prompt's own
    cost minus a margin, floored so a turn can still answer: a budget that ignores the prompt is
    how prompt + max_tokens came to be larger than the context on a route nobody computed it for.
    """
    window = context or ASSUMED_CONTEXT_TOKENS
    room = window - estimate_prompt_tokens(messages, tools) - PROMPT_MARGIN_TOKENS
    return max(TOOL_MIN_TOKENS, min(TOOL_MAX_TOKENS, room))

# The engine's own server. It is the one whose streamed replies arrive with no token
# counts unless the request spells out that it wants them, and a counter that reads 0
# for a reply that used 62 tokens is a number the screen cannot show. A test holds this
# equal to the local runtime's own id, so the two cannot drift apart.
STREAM_USAGE_PROVIDER = "continuum-local"


LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def asks_for_stream_usage(provider: str, base_url: str) -> bool:
    """Whether this request may ask the server to put token counts in the last streamed chunk.

    The engine's own server answers with them when asked. So does any server the person runs on
    this machine - the same llama.cpp, reached by an address they typed - and without asking, the
    prompt's token count is simply absent from the log. Only loopback names count: an address on
    the local network is somebody else's machine and is left exactly as it was.
    """
    if provider == STREAM_USAGE_PROVIDER:
        return True
    try:
        host = (urlsplit(base_url or "").hostname or "").lower()
    except ValueError:
        return False
    return host in LOOPBACK_HOSTS


def sampling_for(messages: list, tools: list | None = None,
                 context: int | None = None) -> dict:
    """The sampling block for one call. Nothing here depends on the provider.

    A turn that offers tools gets the larger cap, here rather than at one call site, so every
    caller that offers tools gets it: the cap is about what the reply must contain, not about
    which route asked. A plain answer keeps the measured 512 untouched.
    """
    block = dict(SAMPLING)
    if tools:
        block["max_tokens"] = tool_budget(messages, tools, context)
    return block


# How many times one streamed request is attempted, and the wait between attempts. A
# ConnectError from a hosted provider is intermittent - he reported it from a real chat,
# right after a message that had gone through - and a person should not have to press
# anything for it. Short waits: this is a transient socket failure, not a rate limit.
STREAM_ATTEMPTS = 3
# A provider that opens a stream and then says nothing is not a slow model, it is a dead one, and
# the read it leaves hanging had no ceiling of its own: httpx's read timeout applies to each chunk,
# so a first chunk that never arrives waits for the whole of the client's timeout. Measured on
# 26 December: a 401 from one provider sent the turn down the chain to a provider that answered
# `text/event-stream` and then stalled, and the chat sat sixty seconds with the window showing a
# spinner - the client's timeout ended it, not the engine. Twenty seconds is the ceiling on
# silence, before the first chunk and between any two: a hosted model that has sent nothing for
# twenty seconds is not going to finish this turn, and the person watching gets the next provider
# in the chain instead of a minute of nothing. Streaming only - a non-streaming call still gets
# the caller's full timeout, because one long answer is exactly what it is waiting for.
STREAM_READ_SECONDS = 20.0
# The machine's own model is not held to that number, because its silence is mostly work: the
# server loads the model on the first call of a process and that load was measured at 60-90
# seconds on the build machine, longer on a slower one, with nothing to send until it finishes.
# A 20-second ceiling would cut the local model off mid-load, which is the opposite of the
# local-first order Amr asked for. 180 seconds is twice the worst measured load, so a machine
# twice as slow as the build box still gets its first token inside it; past three minutes the
# local server is not loading, it is not coming.
LOCAL_STREAM_READ_SECONDS = 180.0
STREAM_RETRY_BACKOFF = (0.4, 0.9)
# The machine's own model is not a socket that blipped: it is 1.1 GB being read into memory
# by one core, and it takes 60-90 seconds before the port listens. Three attempts 400 ms
# apart all landed before it was up, and the chat told Amr "no model" while the model was
# loading (25 December). Waiting on this provider is waiting on a start, not a retry.
LOCAL_PROVIDER = "continuum-local"
LOCAL_ATTEMPTS = 6
LOCAL_RETRY_BACKOFF = (5.0, 10.0, 20.0, 30.0, 45.0)


# What a refusal was about, in one word the surface can translate. The status says most of
# it; the text needs normalising first, because providers write "model_not_found",
# "Model not found" and "model not found." for the same thing.
#
# The order matters. A message that is too long is the first thing checked: it arrives as a
# 400 that mentions the model, and reading it as "not a chat model" would take a working model
# out of the arena and tell the user to change models when the answer is to shorten the message.
_TOO_LONG = ("context", "too long", "length", "maximum tokens", "max tokens", "token limit",
             "exceeds the available")
# "invalid model" on its own is not here: providers write "invalid model input" for a request
# the model refused to take. Only a phrase that names the model itself counts.
_NOT_CHAT = ("not a chat", "unsupported model", "does not exist", "not found", "decommission",
             "invalid model name", "invalid model id", "not a valid model")


def _normalise(said: str) -> str:
    text = (said or "").lower().replace("_", " ").replace("-", " ")
    return " ".join(text.split())


def _refusal_kind(status: int, said: str) -> str:
    text = _normalise(said)
    if status in (401, 403):
        return "key_rejected"
    if status == 429:
        return "rate_limited"
    if any(word in text for word in _TOO_LONG):
        return "context_too_long"
    if status in (400, 404) and any(word in text for word in _NOT_CHAT):
        return "not_a_chat_model"
    if 400 <= status < 500:
        return "bad_request"
    return "provider_error"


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

def _absorb_tool_deltas(store: list, deltas: list) -> None:
    """Keep tool-call fragments in one slot per index, in arrival order.

    A streamed tool call arrives in pieces: the id and the name in one chunk, the arguments a few
    characters at a time. Appending the fragments would produce a dozen half-calls; a slot per
    index is what makes one call out of them. `store` is a list indexed by the provider's own
    index, which is the shape every provider here uses.
    """
    for delta in deltas or []:
        if not isinstance(delta, dict):
            continue
        try:
            index = int(delta.get("index") or 0)
        except (TypeError, ValueError):
            index = 0
        while len(store) <= index:
            store.append({"index": len(store), "id": "", "type": "function",
                          "function": {"name": "", "arguments": ""}})
        slot = store[index]
        if delta.get("id"):
            slot["id"] = str(delta["id"])
        if delta.get("type"):
            slot["type"] = str(delta["type"])
        function = delta.get("function") or {}
        if function.get("name"):
            slot["function"]["name"] = (slot["function"]["name"] + str(function["name"]))[:120]
        if function.get("arguments") is not None:
            slot["function"]["arguments"] += str(function["arguments"])


def _assemble_tool_calls(store: list) -> list:
    """The assembled calls, in index order, with the fragments joined into one argument string."""
    out = []
    for slot in store:
        name = (slot.get("function") or {}).get("name") or ""
        if not name:
            continue
        out.append({"id": slot.get("id") or "", "type": slot.get("type") or "function",
                    "function": {"name": name,
                                 "arguments": (slot.get("function") or {}).get("arguments") or ""}})
    return out


class ModelCaller:
    def __init__(self, keystore, runlog, *, timeout: float = 60.0):
        self.keystore, self.runlog, self.timeout = keystore, runlog, timeout

    def call(self, *, provider: str, base_url: str, model: str, messages: list,
             api_key: str | None = None, path: str = "/chat/completions",
             extra_headers: dict | None = None, purpose: str = "", keyless: bool = False,
             max_tokens: int | None = None, tools: list | None = None,
             context: int | None = None) -> dict:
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
        request_body = {"model": model, "messages": messages, **sampling_for(messages, tools, context)}
        # The program's own tools, when the caller has a registry to offer. Omitted entirely
        # rather than sent empty: a provider that sees "tools": [] may answer as though tools
        # were available and it chose none, and the tool_calls read below already exists for
        # the reply that carries one.
        if tools:
            request_body["tools"] = tools
            request_body["tool_choice"] = "auto"
        # One call can need more room than the chat default: a reviewer scoring seven answers, or a
        # judge ranking eight, writes more than a chat turn and was being cut off mid-reply, which
        # then read as a model that would not answer.
        if max_tokens is not None:
            request_body["max_tokens"] = int(max_tokens)
        # The budget actually sent, recorded with the call. A run log that omits it cannot show
        # that a truncated reply was a budget and not a model refusing to answer.
        sent_max_tokens = request_body.get("max_tokens")
        try:
            with httpx.Client(timeout=self.timeout) as client:
                response = client.post(url, headers=headers, json=request_body)
                status = response.status_code
                try: body = response.json()
                except Exception: body = {"raw": response.text[:400]}
                if status >= 400:
                    # The provider's own words, not only the code. A 400 that says "model is
                    # not a chat model" and a 400 that says "context too long" are different
                    # faults, and the code alone made every one of them the same sentence.
                    said = ""
                    if isinstance(body, dict):
                        err = body.get("error")
                        if isinstance(err, dict):
                            said = str(err.get("message") or "")
                        if not said:
                            said = str(body.get("message") or body.get("raw") or "")
                    said = " ".join(said.split())[:300]
                    # Three faults wore one sentence: a dead key, a model that is not a chat
                    # model, and a request the provider would not take. The surface says which
                    # by this word, so the card can say it in Arabic instead of showing HTTP.
                    kind = _refusal_kind(status, said)
                    error = f"{kind}: HTTP {status}: {said}" if said else f"{kind}: HTTP {status}"
        except Exception as exc:
            # The class alone said nothing: a timeout, a DNS failure and a body that would not
            # parse all read as one generic sentence. The exception's own text is kept, and only
            # its text - never the request or its headers, which carry the key.
            said = " ".join(str(exc).split())[:300]
            error = f"{type(exc).__name__}: {said}" if said else f"{type(exc).__name__}"
        latency_ms = round((time.time() - started) * 1000)
        # A body that is not an object is not a reply. Some gateways answer a refusal with a JSON
        # *list* (Gemini's free-tier 403 is one), and `(body or {}).get` raised AttributeError, so
        # a provider saying no arrived as an engine crash instead of a recorded error.
        usage = body.get("usage") or {} if isinstance(body, dict) else {}
        text = ""
        try:
            text = body["choices"][0]["message"]["content"] or ""
        except Exception:
            text = ""
        if not isinstance(text, str):   # a tool-call reply carries null content
            text = ""
        if not text.strip():
            # Some gateways put the answer in `reasoning` and leave `content`
            # empty. Reading only `content` showed an empty reply as a reply.
            try:
                alt = body["choices"][0]["message"].get("reasoning") or ""
                if isinstance(alt, str) and alt.strip():
                    text = alt
            except Exception:
                pass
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
            "max_tokens": sent_max_tokens,
        }
        self.runlog.append(record)
        if error:
            raise ModelCallError(f"{provider}/{model} failed: {error}", status=status,
                                 provider=provider, model=model)
        result["answered"] = answered
        return result

    def stream(self, *, provider: str, base_url: str, model: str, messages: list,
               api_key: str | None = None, path: str = "/chat/completions",
               extra_headers: dict | None = None, purpose: str = "", keyless: bool = False,
               tools: list | None = None, context: int | None = None):
        """Yield ("delta", text) as each piece arrives, then ("finish", outcome).

        A real stream, not a reply cut into pieces afterwards: the person sees the first words
        while the model is still generating. The finish payload carries the same fields the
        non-streaming path returns, so the caller judges "answered" the same way in both.

        `tools` is the same array `call()` takes, and the tool calls a streamed reply makes are
        assembled here from their fragments: a stream sends a call in pieces - the id and name in
        one chunk, the arguments a few characters at a time - so they are accumulated by index and
        only the assembled call is handed back. Without this the tool loop could never start on
        the path the chat actually uses.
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
        status, pieces, finish_reason, usage, tool_calls = None, [], "", {}, []
        payload = {"model": model, "messages": messages, "stream": True, **sampling_for(messages, tools, context)}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if asks_for_stream_usage(provider, base_url):
            # The token counts travel in the last chunk only when the request asks for
            # them. Sent to the engine's own server, which supports it; a hosted gateway
            # that would refuse the field is left exactly as it was until one is measured
            # refusing it.
            payload["stream_options"] = {"include_usage": True}
        stalled = False
        # The ceiling is a property of the provider, not of the request: a hosted model that has
        # said nothing for twenty seconds is dead, and the machine's own model may still be
        # loading at three minutes.
        read_ceiling = (LOCAL_STREAM_READ_SECONDS
                        if str(provider or "") == LOCAL_PROVIDER else STREAM_READ_SECONDS)
        for attempt in range(1, STREAM_ATTEMPTS + 1):
            try:
                with httpx.Client(timeout=httpx.Timeout(self.timeout, read=read_ceiling)) as client:
                    with client.stream("POST", url, headers=headers, json=payload) as response:
                        status = response.status_code
                        if status >= 400:
                            # A server that does not know stream_options answers 400 and says so.
                            # Asking for token counts must never cost the answer: the field is
                            # dropped, the refusal is logged, and the same request goes again.
                            if status == 400 and payload.get("stream_options"):
                                try:
                                    detail = (response.read() or b"").decode("utf-8", "replace")[:400]
                                except Exception:  # noqa: BLE001 - an unreadable body is not a reason to fail
                                    detail = ""
                                if "stream_options" in detail or "include_usage" in detail:
                                    payload.pop("stream_options", None)
                                    self.runlog.append({"event": "stream_options_refused",
                                                        "provider": provider, "model": model,
                                                        "status": status, "detail": detail,
                                                        "retried_without": "stream_options"})
                                    continue
                            # The body, the shape of the request, and the model that was asked:
                            # "HTTP 400" alone says a server refused and nothing about what it
                            # refused. On 26 December a 400 from the local server ended a whole
                            # turn as `keyless_none` - "no provider without a key answered" -
                            # and the one line that would have named the cause was never read.
                            try:
                                refusal = (response.read() or b"")[:800].decode("utf-8", "replace")
                            except Exception:  # noqa: BLE001 - an unreadable body is still a refusal
                                refusal = ""
                            self.runlog.append({"event": "model_call", "answered": False,
                                                "provider": provider, "model": model,
                                                "purpose": purpose, "status": status,
                                                "error": f"HTTP {status}",
                                                "refusal": refusal,
                                                "tools_offered": len(tools or []),
                                                "tools_chars": len(json.dumps(tools or [])),
                                                "payload_chars": len(json.dumps(payload)),
                                                "reply_chars": 0})
                            # The numbers travel in the message, not only in the run log: the
                            # stream event a proof prints carries this sentence and nothing else,
                            # and "why did the chain stop" has to be readable from the proof.
                            raise ModelCallError(
                                f"{provider}/{model} failed: HTTP {status} "
                                f"(tools {len(tools or [])}, tools_chars {len(json.dumps(tools or []))}, "
                                f"payload_chars {len(json.dumps(payload))})"
                                + (f": {refusal[:400]}" if refusal else " and the server sent no body"),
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
                                                "reply_chars": len(outcome["text"]), "error": None,
                                            "attempts": attempt})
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
                                _absorb_tool_deltas(tool_calls, delta["tool_calls"])
                            if choice.get("finish_reason"):
                                finish_reason = choice["finish_reason"]
            except ModelCallError:
                raise
            except Exception as exc:
                # The failure he hit in a real chat: an intermittent ConnectError, right after
                # a message that had gone through. Nothing has reached the screen yet - no
                # delta has been yielded - so the same request can be made again without the
                # person seeing a doubled answer. Once a piece has gone out, a retry would
                # print the reply twice, so from that point the error is the honest answer.
                stalled = isinstance(exc, httpx.TimeoutException)
                if stalled:
                    # Said out loud with the provider's own name: "something stalled" is not a
                    # fact anybody can act on, and the run log is where a person finds out
                    # which provider goes quiet.
                    self.runlog.append({"event": "provider_stream_stalled",
                                        "provider": provider, "model": model,
                                        "silent_seconds": read_ceiling,
                                        "attempt": attempt,
                                        "reply_chars": len("".join(pieces))})
                local = str(provider or "") == LOCAL_PROVIDER
                attempts = LOCAL_ATTEMPTS if local else STREAM_ATTEMPTS
                # A provider that went quiet is not retried: the same silence is the only
                # thing waiting on the other end of a second attempt, and three twenty-second
                # waits is a person watching a spinner for a minute.
                retryable = not pieces and attempt < attempts and not stalled
                self.runlog.append({"event": "model_call_retry" if retryable else "model_call",
                                    "answered": False, "provider": provider, "model": model,
                                    "purpose": purpose, "status": status, "attempt": attempt,
                                    "of": attempts, "error": type(exc).__name__,
                                    # The address is the missing half of the report: a
                                    # ConnectError without one describes the symptom, not
                                    # the cause, and this line is what the next run reads.
                                    "base_url": base_url, "reply_chars": 0,
                                    # The ceiling that applied to this provider, so a cut stream
                                    # says which number cut it instead of leaving the reader to
                                    # guess whether it was the hosted one or the local one.
                                    "stream_read_seconds": read_ceiling})
                if not retryable:
                    why = (f"stalled: nothing for {read_ceiling:.0f}s" if stalled
                           else f"stream failed: {type(exc).__name__}")
                    raise ModelCallError(f"{provider}/{model} {why}",
                                         status=status, provider=provider, model=model) from exc
                waits = LOCAL_RETRY_BACKOFF if local else STREAM_RETRY_BACKOFF
                time.sleep(waits[min(attempt, len(waits)) - 1])
                # A fresh attempt carries nothing over from the one that failed.
                status, pieces, finish_reason, usage, tool_calls = None, [], "", {}, []
            else:
                break
        text = "".join(pieces)
        latency_ms = round((time.time() - started) * 1000)
        assembled = _assemble_tool_calls(tool_calls)
        outcome = {"provider": provider, "model": model, "latency_ms": latency_ms, "usage": usage,
                   "text": text, "status": status, "choices": 1 if (text or assembled) else 0,
                   "tool_calls": assembled, "finish_reason": finish_reason}
        if finish_reason == "tool_calls" and not assembled:
            # The provider said it was sending tool calls and sent none. Saying so is the only
            # honest answer: a caller that retries this silently loops for ever.
            outcome["empty_reason"] = "tool_calls_announced_but_none_arrived"
        outcome["answered"] = answered_call(outcome)
        self.runlog.append({"event": "model_call", "answered": outcome["answered"],
                            "provider": provider, "model": model, "purpose": purpose,
                            "status": status, "latency_ms": latency_ms,
                            "reply_chars": len(text), "finish_reason": finish_reason,
                            "prompt_tokens": usage.get("prompt_tokens"),
                            "completion_tokens": usage.get("completion_tokens"),
                            "total_tokens": usage.get("total_tokens"), "error": None,
                            # One row says it, so a person reading the log can tell a call
                            # that recovered from a clean one without reading two lines.
                            "attempts": attempt, "recovered": attempt > 1})
        yield ("finish", outcome)
