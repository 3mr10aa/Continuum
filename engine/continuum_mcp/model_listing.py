"""Which models a provider's key can reach, and which of them can actually hold a chat.

Why this lives in the engine rather than the shell: listing a provider's models means sending its
key to the provider, and the shell must never hold a key (see `ApiApp`'s docstring). So the engine
asks, and the shell reads the answer off `/v1/providers/{id}/models`.

Two decisions in here are deliberate and both were paid for in mistakes today.

1. `chat_capable` is a judgement, not an echo of the provider's list. Groq's list for the key we
   have returns eleven ids, and four of them can hold a conversation: the other seven are two safety
   classifiers (512-token windows, they answer "is this input an attack"), two speech-to-text ids, two
   text-to-speech ids and one safety-tuned sibling of a chat model. A picker that offers a classifier
   as a chat model is worse than a picker with no list at all, because the failure looks like the
   model being stupid rather than the choice being wrong.

2. An id this module does not recognise is NOT offered as chat. The two error directions are not
   equal: a new chat model that we leave out can still be typed by hand, while a guardrail offered
   as chat produces nonsense the person has to diagnose. Unrecognised ids come back with
   `kind: "unclassified"` and the reason, so the shell can show them apart from both groups.

No caps anywhere: every model the provider returns is in the answer, in the provider's order.
"""

from __future__ import annotations

#: Marker -> (kind, why). Checked before the chat prefixes, because several non-chat ids carry a
#: chat family's name inside them: `meta-llama/llama-prompt-guard-2-22m` starts with a chat family
#: and `canopylabs/orpheus-...` sounds like a model name. First match wins, so the specific,
#: unambiguous markers sit above the broad ones.
NON_CHAT_MARKERS = (
    ("prompt-guard", "guardrail", "a prompt-injection classifier, not a chat model"),
    ("prompt_guard", "guardrail", "a prompt-injection classifier, not a chat model"),
    ("safeguard", "guardrail", "a safety-tuned guardrail model, not a general chat model"),
    ("guard", "guardrail", "a guardrail model, not a general chat model"),
    ("moderation", "guardrail", "a moderation classifier, not a chat model"),
    ("whisper", "speech_to_text", "speech-to-text: it transcribes audio and cannot hold a chat"),
    ("transcribe", "speech_to_text", "speech-to-text, not a chat model"),
    ("-stt", "speech_to_text", "speech-to-text, not a chat model"),
    ("orpheus", "text_to_speech", "text-to-speech: it returns audio and cannot hold a chat"),
    ("-tts", "text_to_speech", "text-to-speech, not a chat model"),
    ("text-to-speech", "text_to_speech", "text-to-speech, not a chat model"),
    ("playai", "text_to_speech", "text-to-speech, not a chat model"),
    ("embed", "embedding", "an embedding model: it returns vectors, not replies"),
    ("bge-", "embedding", "an embedding model: it returns vectors, not replies"),
    ("gte-", "embedding", "an embedding model: it returns vectors, not replies"),
    ("rerank", "rerank", "a reranking model, not a chat model"),
)

#: Families that are chat models. Kept as prefixes on the whole id so a vendor namespace
#: (`meta-llama/`, `qwen/`) matches too, and so `allam` (SDAIA's Arabic model) is not lost among the
#: Arabic speech ids.
CHAT_FAMILIES = (
    "llama", "gpt-oss", "gpt-4", "gpt-3", "gpt-5", "o1", "o3", "o4", "chatgpt",
    "qwen", "mistral", "mixtral", "magistral", "pixtral", "devstral", "codestral",
    "gemma", "gemini", "deepseek", "phi", "claude", "command", "cohere", "aya",
    "glm", "kimi", "minimax", "yi-", "ernie", "hunyuan", "granite", "nemotron",
    "jamba", "allam", "sonnet", "opus", "haiku", "grok", "solar", "exaone", "olmo",
)

#: Where providers put a context size. Order matters only for which one is reported when a payload
#: carries more than one; Groq uses `context_window`, others use the rest.
CONTEXT_KEYS = (
    "context_window", "context_length", "max_context_window", "max_context_tokens",
    "input_token_limit", "max_input_tokens", "max_tokens", "max_sequence_length",
)


def classify(model_id: str, entry: dict | None = None) -> dict:
    """Say what one model is for, and whether a chat screen should offer it.

    Returns `{"kind", "chat_capable", "why"}`. `kind` is one of: chat, guardrail, speech_to_text,
    text_to_speech, embedding, rerank, inactive, unclassified.
    """
    entry = entry or {}
    low = str(model_id or "").lower()
    if entry.get("active") is False:
        # The provider still lists it and still says it is switched off for new work. Calling it
        # chat-capable would put a retired model in front of the person.
        return {"kind": "inactive", "chat_capable": False,
                "why": "the provider lists it as inactive"}
    for marker, kind, why in NON_CHAT_MARKERS:
        if marker in low:
            return {"kind": kind, "chat_capable": False, "why": why}
    for family in CHAT_FAMILIES:
        if family in low:
            return {"kind": "chat", "chat_capable": True, "why": f"a chat model in the {family} family"}
    return {"kind": "unclassified", "chat_capable": False,
            "why": "not a family this build recognises; offered apart from the chat models rather "
                   "than guessed either way"}


def context_of(entry: dict) -> dict:
    """The context size the provider reports, or an honest "it did not say".

    A made-up number here would be worse than none: the shell shows this to a person choosing a
    model, and a wrong window is a promise the provider never made.
    """
    for key in CONTEXT_KEYS:
        value = entry.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)) and value > 0:
            return {"context_window": int(value), "context_source": f"provider:{key}"}
        if isinstance(value, str) and value.strip().isdigit():
            return {"context_window": int(value.strip()), "context_source": f"provider:{key}"}
    return {"context_window": None, "context_source": "not_reported"}


def vision_of(entry: dict):
    """True or False when the provider states what the model takes, None when it says nothing.

    OpenRouter's list carries `architecture.input_modalities` (`["text", "image"]`); most other
    providers state nothing at all. None is not False: a provider that is silent about a model's
    inputs has not said it cannot see, and reading silence as a refusal would take a picture away
    from a model that can read it. Only what the provider states is used, and only that is
    reported.
    """
    architecture = entry.get("architecture") if isinstance(entry, dict) else None
    if not isinstance(architecture, dict):
        return None
    stated = architecture.get("input_modalities") or architecture.get("input")
    if not isinstance(stated, list) or not stated:
        return None
    return "image" in [str(word).lower() for word in stated]


def normalise(payload, provider: str = "") -> list:
    """Every model in the provider's answer, in the provider's order, with no cap applied."""
    if isinstance(payload, dict):
        rows = payload.get("data")
        if rows is None:
            rows = payload.get("models")
        if rows is None and isinstance(payload.get("result"), list):
            rows = payload.get("result")
    elif isinstance(payload, list):
        rows = payload
    else:
        rows = None
    if not isinstance(rows, list):
        return []
    out = []
    for row in rows:
        if isinstance(row, str):
            row = {"id": row}
        if not isinstance(row, dict):
            continue
        model_id = row.get("id") or row.get("name") or row.get("model")
        if not model_id:
            continue
        verdict = classify(model_id, row)
        item = {"id": str(model_id), "kind": verdict["kind"], "chat_capable": verdict["chat_capable"],
                "vision": vision_of(row),
                "why": verdict["why"], "owned_by": row.get("owned_by") or row.get("owner")}
        item.update(context_of(row))
        if provider:
            item["provider"] = provider
        out.append(item)
    return out


def refusal(provider: str, code: str, message: str, **extra) -> dict:
    """The answer when the models cannot be listed.

    `models` is None and not `[]` on purpose. An empty list reads as "this provider has no models",
    which is a different and much worse claim than "we could not ask". A caller that forgets to
    check `listed` gets None and crashes in its own face instead of showing a confident empty screen.
    """
    body = {"ok": True, "provider": provider, "listed": False, "models": None,
            "count": None, "chat_count": None,
            "refusal": {"code": code, "message": message}}
    body["refusal"].update(extra)
    return body


def listing(provider: str, models: list, base: str, upstream_status: int | None = None,
            elapsed_ms: int | None = None) -> dict:
    """The successful answer: every id, with the chat ones counted."""
    chat = [m for m in models if m["chat_capable"]]
    return {"ok": True, "provider": provider, "listed": True, "models": models,
            "count": len(models), "chat_count": len(chat),
            "chat_model_ids": [m["id"] for m in chat],
            "source": base + "/models", "upstream_status": upstream_status, "elapsed_ms": elapsed_ms}


def fetch(base: str, key: str, timeout: float = 20.0):
    """Ask the provider for its model list. Returns (status, payload, elapsed_ms).

    The key goes in a header and nowhere else: not into the URL, not into a log line, not into the
    exception text this raises.
    """
    import time
    import httpx
    started = time.time()
    with httpx.Client(timeout=timeout) as client:
        response = client.get(base.rstrip("/") + "/models",
                              headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
    elapsed = round((time.time() - started) * 1000)
    try:
        payload = response.json()
    except Exception:
        payload = None
    return response.status_code, payload, elapsed
