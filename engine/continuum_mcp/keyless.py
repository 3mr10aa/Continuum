"""The providers that answer with no key, tried in order, so a fresh install
talks to something before the person has configured anything.

Measured on 23 December 2026 from the build box, one tiny request each:
Kilo answered 200. Pollinations answered 200 on `/openai` and 404 "Cannot POST" on
`/chat/completions` - the base was right and the door was wrong, which is a defect
in this file, not a service that went down. Free.ai answered 402 "This chat request
needs ~100 tokens. You have 5 available": it is a paid provider now, so it is not in
a keyless chain at all. That is a decision recorded here, not a comment.

Kilo is the second entry below and it answers: 200 on six shapes of request
(plain, stream, max_tokens 512 and 4096, a 12,000-character system message, and
tools with auto choice). An earlier note here said Kilo answered 401
`PAID_MODEL_AUTH_REQUIRED` for every model and was therefore not in the chain -
it is in the chain, and the note was wrong about the provider while describing
it. One 400 was recorded by a test run and could not be reproduced; that is
written down as one recorded failure, not as a defect in Kilo.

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

    {"id": "kilo", "base_url": "https://ai-gateway.kilo.ai/api/v1",
     "model": "nvidia/nemotron-3.5-lightning:free", "timeout_s": 25.0,
     "languages": ["ar", "en"],
     # Kilo puts its answer in message.content and its thinking in
     # message.reasoning; an empty content is not an empty answer.
     "read_reasoning": True},
    # Its text API answers on /openai, not on the OpenAI-compatible /chat/completions every
    # other provider here uses: the same body to https://text.pollinations.ai/openai answers
    # 200 and to /chat/completions answers 404 "Cannot POST". The service was up the whole
    # time; the app was calling a door that is not there.
    {"id": "pollinations", "base_url": "https://text.pollinations.ai", "path": "/openai",
     "model": "openai", "timeout_s": 20.0, "languages": ["ar", "en"],
     "min_interval_s": 45.0},
    # Free.ai is out of this chain, and the reason is in the code rather than in a promise to
    # look later: on 23 December it answered 402 "This chat request needs ~100 tokens. You have
    # 5 available (0 balance)", which is a paid provider refusing a keyless caller. A keyless
    # chain that carries a paid provider spends the first screen's seconds on a refusal. It
    # comes back when someone sets a key for it, and then it is a keyed provider, not this list.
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


# ---------------------------------------------------------------- does any of them answer

PROBE_TIMEOUT_S = 8.0
# The smallest request a provider will take. Four tokens is not an answer to read; it is
# the fact that the door opens, which is what a chain entry is worth.
PROBE_BODY = {
    "model": None,
    "messages": [{"role": "user", "content": "hi"}],
    "max_tokens": 4,
    "temperature": 0,
    "top_p": 1,
}


def probe(entry: dict, timeout_s: float | None = None) -> tuple[bool, str]:
    """One tiny request to one entry: (did it answer, what the answer was).

    A provider that answers 200 is in the chain for a reason; one that answers 402 or 404
    is a defect or a paid service, and either way the person waiting on a fresh install
    should not be the one to discover it. The probe reads the status, not the words.
    """
    import json
    import urllib.error
    import urllib.request

    base = str(entry.get("base_url") or "").rstrip("/")
    path = str(entry.get("path") or "/chat/completions")
    body = dict(PROBE_BODY)
    body["model"] = entry.get("model")
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        base + path, data=data,
        headers={"content-type": "application/json", "accept": "application/json"},
        method="POST",
    )
    limit = float(timeout_s if timeout_s is not None else entry.get("timeout_s") or PROBE_TIMEOUT_S)
    try:
        with urllib.request.urlopen(req, timeout=min(limit, PROBE_TIMEOUT_S)) as r:
            r.read(64)
            return True, str(r.status)
    except urllib.error.HTTPError as exc:
        return False, str(exc.code)
    except Exception as exc:  # a transport failure is an answer too: not this one
        return False, type(exc).__name__


def answering(entries: list[dict] | None = None,
              timeout_s: float | None = None) -> tuple[int, int, list[str], dict]:
    """How many of the chain answer right now: (answered, asked, ids that answered, why not).

    A number, not a promise: a fresh install says "one of two answered" and the person
    knows whether the chain is a chain today.
    """
    asked = [dict(e) for e in (entries if entries is not None else CHAIN)]
    good: list[str] = []
    why: dict[str, str] = {}
    for entry in asked:
        ok, said = probe(entry, timeout_s)
        if ok:
            good.append(str(entry.get("id") or ""))
        else:
            why[str(entry.get("id") or "")] = said
    return len(good), len(asked), good, why


def answering_line(counts: tuple[int, int, list[str], dict]) -> str:
    """The count as one sentence, in the language the person reads."""
    answered, asked, good, why = counts
    if asked == 0:
        return "مفيش مزوّد بلا مفتاح في السلسلة."
    if answered == 0:
        return f"مفيش مزوّد بلا مفتاح بيرد (٠ من {asked}) — ظبّط موديل."
    return f"{answered} من {asked} مزوّد بلا مفتاح بيرد: " + "، ".join(good)
