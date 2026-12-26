"""What each model can actually do, learned once and kept.

A provider's /models list says nothing about what a model is for: Groq lists a prompt guard and
a text-to-speech model beside its chat models, and the arena sent all of them to
/chat/completions, where they answered HTTP 400. The filter cannot be the name - the name is
what lied - so a model is asked one question, once: a single message, one token.

The answer is stored per provider and model in data/, so it survives a restart and the key is
not spent again. A stored answer is never re-probed; the one button that re-checks is the only
way to ask a second time.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

CHAT, NOT_CHAT, UNKNOWN = "chat", "not_chat", "unknown"
_ASK = [{"role": "user", "content": "hi"}]


def store_path(data_dir: str | Path) -> Path:
    return Path(data_dir) / "model_capability.json"


def load(data_dir: str | Path) -> dict:
    """Every answer recorded so far, keyed "provider/model". A broken file is no answers."""
    path = store_path(data_dir)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return raw if isinstance(raw, dict) else {}


def save(data_dir: str | Path, entries: dict) -> None:
    path = store_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(entries, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def key_of(provider: str, model: str) -> str:
    return f"{provider}/{model}"


def answer(entries: dict, provider: str, model: str) -> dict | None:
    row = entries.get(key_of(provider, model))
    return row if isinstance(row, dict) and row.get("kind") in (CHAT, NOT_CHAT, UNKNOWN) else None


def is_chat(entries: dict, provider: str, model: str) -> bool:
    row = answer(entries, provider, model)
    return bool(row) and row.get("kind") == CHAT


def probe(caller, provider: str, model: str, base_url: str) -> dict:
    """Ask one model one question: one message, one token.

    The cost is a single token on the user's key, and the answer is kept, so a model is asked
    once. A call that fails is recorded as not_chat with the engine's own word for the fault -
    key_rejected, not_a_chat_model, context_too_long - and the provider's words beside it.
    """
    try:
        out = caller.call(provider=provider, base_url=base_url, model=model, messages=_ASK,
                          purpose="capability", max_tokens=1)
    except Exception as exc:  # noqa: BLE001 - a refusal is an answer, not a crash
        said = " ".join(str(exc).split())[:300]
        return {"kind": NOT_CHAT, "reason": said, "at": int(time.time()), "asked": True}
    if out.get("answered"):
        return {"kind": CHAT, "reason": "", "at": int(time.time()), "asked": True}
    said = " ".join(str(out.get("error") or "no answer").split())[:300]
    return {"kind": NOT_CHAT, "reason": said, "at": int(time.time()), "asked": True}


def probe_and_record(data_dir: str | Path, caller, provider: str, model: str, base_url: str,
                     *, recheck: bool = False) -> dict:
    """The stored answer, or a fresh one when there is none or recheck is asked for."""
    entries = load(data_dir)
    known = answer(entries, provider, model)
    if known and not recheck:
        return known
    row = probe(caller, provider, model, base_url)
    entries[key_of(provider, model)] = row
    save(data_dir, entries)
    return row


def chat_models(data_dir: str | Path, provider: str) -> list:
    """The models of one provider that answered a chat request, in the order they were asked."""
    prefix = f"{provider}/"
    rows = [(k, v) for k, v in load(data_dir).items()
            if k.startswith(prefix) and isinstance(v, dict) and v.get("kind") == CHAT]
    rows.sort(key=lambda kv: kv[1].get("at") or 0)
    return [k[len(prefix):] for k, _ in rows]
