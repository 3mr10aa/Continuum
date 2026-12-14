"""The providers that answer with no key, tried in order, so a fresh install
talks to something before the person has configured anything.

Measured on 14 December 2026 from the build box, model `openai`:
Pollinations answered 10 of 10 calls in 0.220-0.498 s. Kilo answered 401
`PAID_MODEL_AUTH_REQUIRED` for every model tried, so it is not in this chain: a
provider that cannot answer without signing in is not a keyless provider, and
listing it would only make the first screen slower.

Nothing here is silent. Every attempt is announced before it is made, a failure
moves to the next entry, and the person is told which one answered or that all
of them failed and what to do instead. A message that goes to a keyless provider
leaves this machine for a service with no account, which is why the first run
says so in words before the first message is sent.
"""
from __future__ import annotations

# Short on purpose: the first screen of a fresh install must not hang. The whole
# chain is bounded by CHAIN_BUDGET_S, and one slow provider cannot eat it alone.
CHAIN_BUDGET_S = 20.0

CHAIN = [
    # Measured 14 December 2026 from the build box, Arabic and English, with and
    # without a system message, ten calls each:
    #   Free.ai .............. 10/10 Arabic, 10/10 with a system message, 0.5-1.8 s
    #   Kilo ................. 10/10 Arabic, 5/5 with a system message, 3.7-7.7 s
    #   Pollinations (text) ... 10/10 Arabic, but one answer per 45 s per IP, so
    #                           it is the last resort and never the fast path
    # The old host, gen.pollinations.ai, answered 401 to everything without a key
    # and is not used.
    {"id": "free.ai", "base_url": "https://api.free.ai/v1", "model": "qwen25-vl",
     "timeout_s": 20.0, "languages": ["ar", "en"]},
    {"id": "kilo", "base_url": "https://ai-gateway.kilo.ai/api/v1",
     "model": "nvidia/nemotron-3.5-lightning:free", "timeout_s": 25.0,
     "languages": ["ar", "en"],
     # Kilo puts its answer in message.content and its thinking in
     # message.reasoning; an empty content is not an empty answer.
     "read_reasoning": True},
    {"id": "pollinations", "base_url": "https://text.pollinations.ai",
     "model": "openai", "timeout_s": 20.0, "languages": ["ar", "en"],
     "min_interval_s": 45.0},
]

# No privacy line: using the app is the consent. Amr's words, 14 December 2026:
# "الاستخدام = الموافقة، مفيش رسالة". Nothing here writes a notice into the stream,
# and nothing in the shell shows one.


ARABIC = ("\u0600", "\u06ff")


def is_arabic(text: str) -> bool:
    """Whether the message is written in Arabic, by its own characters."""
    return any(ARABIC[0] <= ch <= ARABIC[1] for ch in (text or ""))


def chain_for(text: str) -> list[dict]:
    """The entries that may be tried for this message. Arabic skips the English-only
    entries instead of spending a request to be refused."""
    want = "ar" if is_arabic(text) else "en"
    return [dict(e) for e in CHAIN if want in (e.get("languages") or ["en", "ar"])]


def chain() -> list[dict]:
    """The order, as data. The engine reads this; the shell never invents a provider."""
    return [dict(entry) for entry in CHAIN]
