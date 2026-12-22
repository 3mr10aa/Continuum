"""A secret must not ride out on a successful response.

The failure path was redacted from the start and the success path was not, which made every
route that answers 200 a way out for anything shaped like a credential. These are the shapes
the engine's own filter knows, checked where they leave the server rather than where they are
built, because that is the boundary that matters.
"""
from __future__ import annotations

from continuum_mcp.security.redaction import redact_obj


def test_the_shapes_the_filter_knows():
    for secret in [
        "sk-abcdefghijklmnopqrstuvwx",
        "AIzaSyD-abcdefghijklmnopqrstuvwxyz0123",
        "ghp_" + "a" * 36,
        "xoxb-1234567890-abcdefghij",
        "0123456789abcdef0123456789abcdef",
        "token: something-long-enough",
    ]:
        # The value, not the dict: `"[REDACTED]" in {...}` tests the keys, which is why this
        # read as a failure while the filter was doing its job.
        redacted = redact_obj({"message": f"failed with {secret}"})["message"]
        assert "[REDACTED]" in redacted, secret
        assert secret not in redacted, secret


def test_a_plain_answer_is_left_alone():
    answer = "الخرسانة المسلحة فيها حديد، والعادية لأ."
    assert redact_obj({"text": answer})["text"] == answer
