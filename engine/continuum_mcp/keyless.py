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
    {"id": "pollinations", "base_url": "https://gen.pollinations.ai/v1",
     "model": "openai", "timeout_s": 12.0},
]

PRIVACY_NOTE = (
    "أول رسالة بتروح لمزوّد سحابي مجاني من غير حساب ولا مفتاح، يعني بتخرج من الجهاز "
    "لبينة تحتية مش بتاعتك. لو ده مش مناسب، ضيف مفتاحك من شاشة المفاتيح أو نزّل الموديل "
    "المحلي من الإعدادات."
)


def chain() -> list[dict]:
    """The order, as data. The engine reads this; the shell never invents a provider."""
    return [dict(entry) for entry in CHAIN]
