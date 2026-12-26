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
