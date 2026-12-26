"""A provider's own words leave the engine with no credential in them.

The error body now travels to the card, the run file and the stream (it used to be cut to
"HTTP 400"), so every one of those doors has to strip a key the provider echoed back.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp.http_api import _redact  # noqa: E402


def test_a_groq_key_in_the_providers_body_is_taken_out():
    said = 'ModelCallError: HTTP 400: {"error":{"message":"Incorrect API key provided: gsk_abcdefghijklmnop12345"}}'
    out = _redact(said)
    assert "gsk_abcdefghijklmnop12345" not in out
    assert "Incorrect API key provided" in out


def test_a_bearer_header_quoted_in_a_body_is_taken_out():
    out = _redact("rejected: Authorization: Bearer sk-proj-abcdefghijklmnop")
    assert "sk-proj-abcdefghijklmnop" not in out


def test_a_google_key_is_taken_out():
    out = _redact("bad key AIzaSyD-abcdefghijklmnopqrstuvwxyz123")
    assert "AIzaSyD-abcdefghijklmnopqrstuvwxyz123" not in out


def test_the_stored_key_is_removed_by_value():
    out = _redact("the key gsk_live_9f8e7d6c5b4a was refused", "gsk_live_9f8e7d6c5b4a")
    assert "gsk_live_9f8e7d6c5b4a" not in out


def test_a_sentence_with_no_secret_is_unchanged_but_one_line():
    assert _redact("model is not a chat model\n") == "model is not a chat model"


def test_a_key_glued_to_a_word_is_still_taken_out():
    """No word boundary in front of the prefix: "token xgsk_..." has none where it starts."""
    out = _redact("token xgsk_abcdefgh1234 leaked")
    assert "gsk_abcdefgh1234" not in out


def test_a_short_cut_key_is_still_taken_out():
    out = _redact("the key sk-abc12345 was refused")
    assert "sk-abc12345" not in out


def test_a_key_loaded_in_a_new_process_is_known_by_value():
    """_KNOWN starts empty on every start, so the store registers what it hands out."""
    import tempfile
    from pathlib import Path
    from continuum_mcp.security.keystore import ProviderKeyStore
    from continuum_mcp.security.redaction import redact
    with tempfile.TemporaryDirectory() as tmp:
        store = ProviderKeyStore(Path(tmp) / "keys", allow_plaintext=True)
        store.save("groq", "plainvalue-not-matching-any-pattern")
        assert store.load("groq") == "plainvalue-not-matching-any-pattern"
        assert "plainvalue-not-matching-any-pattern" not in redact(
            "echo: plainvalue-not-matching-any-pattern")


def test_no_line_in_the_api_carries_an_exception_without_redaction():
    """One test instead of thirty: any line that carries an exception's text must redact it.

    Written by content, not by line number, so a site added tomorrow is covered the moment it
    is written - the count of sites is not the point, the rule is.
    """
    source = (ROOT / "continuum_mcp" / "http_api.py").read_text(encoding="utf-8")
    bare = [(n, line.strip()) for n, line in enumerate(source.splitlines(), 1)
            if ("{exc}" in line or "str(exc)" in line) and "redact(" not in line]
    assert bare == [], f"{len(bare)} line(s) carry an exception with no redaction: {bare[:5]}"
