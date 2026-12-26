"""Secret redaction applied before anything is written to disk.

Rule: redact on the way in, never after. A key that reaches a log line is already lost.
"""
from __future__ import annotations
import re
from typing import Any

_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),
    # Groq's own prefix, and the default provider in this build: a key pasted into the chat
    # matched no pattern here, so it was written to the collector in the clear while the
    # collector's own docstring promised no key is ever stored. The same hole existed for
    # the other prefixes below.
    re.compile(r"gsk_[A-Za-z0-9_\-]{8,}"),
    re.compile(r"tgp_[A-Za-z0-9_\-]{8,}"),
    re.compile(r"xai-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"hf_[A-Za-z0-9]{8,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{12,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{8,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{12,}"),
    re.compile(r"(?i)\b(api[_-]?key|token|secret|password)\b\s*[:=]\s*\S+"),
    re.compile(r"\b[0-9a-f]{32,}\b"),
]
# No \b in front of a prefix: a key pasted after a word ("token xgsk_...") has no word
# boundary where the prefix starts, and that key went through untouched. The minimum length
# is 8, not 12 or 16, because a key cut short in a provider's own message is still a key.
_KNOWN: set = set()

def register_secret(value: str) -> None:
    """Remember a live key so it is redacted even when it matches no pattern."""
    if value and len(value) >= 8:
        _KNOWN.add(value)

def redact(text: str) -> str:
    if not isinstance(text, str):
        text = str(text)
    for secret in _KNOWN:
        if secret in text:
            text = text.replace(secret, "[REDACTED]")
    for pattern in _PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    return text

def redact_obj(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: redact_obj(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_obj(v) for v in value]
    return value
