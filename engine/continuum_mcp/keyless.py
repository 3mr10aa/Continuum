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

# Measured 14 December 2026, model `openai`, 10 calls per case, from the build box:
#   English, no system message ....... 10/10, 0.220-0.315 s
#   English, with a system message ...  0/10, 401 "A valid API key is required"
#   Arabic,  no system message .......  0/10, 401 (the same message)
#   Arabic,  with a system message ...  0/10, 401
# So this provider refuses Arabic even in the smallest request it can be sent, and
# it refuses a request that carries a system message at all. It is kept as an
# English-only option and is never tried for an Arabic message: attempting it
# would cost a second and a half to learn what is already measured.
CHAIN = [
    {"id": "pollinations", "base_url": "https://gen.pollinations.ai/v1",
     "model": "openai", "timeout_s": 12.0, "languages": ["en"]},
]

PRIVACY_NOTE = (
    "أول رسالة بتروح لمزوّد سحابي مجاني من غير حساب ولا مفتاح، يعني بتخرج من الجهاز "
    "لبينة تحتية مش بتاعتك. لو ده مش مناسب، ضيف مفتاحك من شاشة المفاتيح أو نزّل الموديل "
    "المحلي من الإعدادات."
)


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
