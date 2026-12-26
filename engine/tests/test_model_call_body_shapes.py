"""A provider that answers with something other than a completion object.

A JSON list carrying an error (Gemini's free-tier 403 answers that way) used to raise
AttributeError inside ModelCaller, so a provider refusal arrived as an engine crash. A refusal
is a refusal: it is recorded with its status and raised as ModelCallError.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp.security import RunLog  # noqa: E402
from continuum_mcp.security.keystore import ProviderKeyStore  # noqa: E402
from continuum_mcp.security.model_call import ModelCaller, ModelCallError, sampling_for  # noqa: E402


class FakeResponse:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.text = str(body)

    def json(self):
        return self._body


class FakeClient:
    body, status = [], 200

    def __init__(self, *_a, **_kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def post(self, *_a, **_kw):
        return FakeResponse(FakeClient.status, FakeClient.body)


class BodyShapeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.log = RunLog(root / "runlog")
        self.keys = ProviderKeyStore(root / "keys", allow_plaintext=True)
        self.keys.save("gemini", "test-key-not-a-secret")
        self.caller = ModelCaller(self.keys, self.log, timeout=5)

    def tearDown(self):
        self.tmp.cleanup()

    def _call(self, status, body):
        FakeClient.status, FakeClient.body = status, body
        with patch("httpx.Client", FakeClient):
            return self.caller.call(provider="gemini", base_url="http://x/v1", model="m",
                                    messages=[{"role": "user", "content": "hi"}], purpose="t")

    def test_a_list_body_is_an_error_with_its_status_not_a_crash(self):
        with self.assertRaises(ModelCallError) as caught:
            self._call(403, [{"error": {"code": 403, "message": "free tier is not available"}}])
        self.assertEqual(caught.exception.status, 403)
        rows = [r for r in self.log.read() if r.get("event") == "model_call"]
        self.assertEqual(rows[-1]["status"], 403)
        self.assertFalse(rows[-1]["answered"])

    def test_a_refusal_keeps_the_providers_own_words(self):
        """A 400 that says why is a different fault from a 400 that says nothing.

        Every refusal used to arrive as "HTTP 400", so a model that is not a chat model and a
        request over the context size read as the same sentence on the card.
        """
        with self.assertRaises(ModelCallError) as caught:
            self._call(400, {"error": {"message": "model is not a chat model"}})
        self.assertEqual(caught.exception.status, 400)
        self.assertIn("model is not a chat model", str(caught.exception))

    def test_a_connection_failure_keeps_the_exceptions_own_text(self):
        """A timeout and a DNS failure used to read as one class name and nothing else."""
        class Refuses:
            def __init__(self, *_a, **_kw):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def post(self, *_a, **_kw):
                raise TimeoutError("the read timed out after 5.0s")

        with patch("httpx.Client", Refuses):
            with self.assertRaises(ModelCallError) as caught:
                self.caller.call(provider="gemini", base_url="http://x/v1", model="m",
                                 messages=[{"role": "user", "content": "hi"}], purpose="t")
        self.assertIn("the read timed out", str(caught.exception))
        self.assertNotIn("Bearer", str(caught.exception))

    def test_a_dead_key_and_a_wrong_model_are_different_words(self):
        """Three faults wore one sentence on the card: a key, a model, a request."""
        with self.assertRaises(ModelCallError) as key:
            self._call(401, {"error": {"message": "Invalid API Key"}})
        self.assertIn("key_rejected", str(key.exception))
        with self.assertRaises(ModelCallError) as model:
            self._call(400, {"error": {"message": "The model `x` is not a chat model"}})
        self.assertIn("not_a_chat_model", str(model.exception))
        with self.assertRaises(ModelCallError) as bad:
            self._call(400, {"error": {"message": "bad payload"}})
        self.assertIn("bad_request", str(bad.exception))
        with self.assertRaises(ModelCallError) as limited:
            self._call(429, {"error": {"message": "rate limit"}})
        self.assertIn("rate_limited", str(limited.exception))

    def test_a_refusal_with_no_words_is_still_the_code(self):
        with self.assertRaises(ModelCallError) as caught:
            self._call(400, {})
        self.assertIn("HTTP 400", str(caught.exception))

    def test_a_list_body_with_a_200_is_an_unanswered_call(self):
        result = self._call(200, [{"error": {"code": 500, "message": "not a completion"}}])
        self.assertFalse(result["answered"])
        self.assertEqual(result["text"], "")


class TokenBudgetIsRecordedTests(unittest.TestCase):
    """The run log carries the budget the call was sent with.

    Without it a truncated reply cannot be told from a model that would not answer: the
    verifier of the eight-model run had to infer 2,000 from a review that landed exactly on it.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.log = RunLog(root / "runlog")
        self.keys = ProviderKeyStore(root / "keys", allow_plaintext=True)
        self.keys.save("groq", "test-key-not-a-secret")
        self.caller = ModelCaller(self.keys, self.log, timeout=5)

    def tearDown(self):
        self.tmp.cleanup()

    def _row(self, **kwargs):
        FakeClient.status = 200
        FakeClient.body = {"choices": [{"message": {"content": "answered"}}], "usage": {}}
        with patch("httpx.Client", FakeClient):
            self.caller.call(provider="groq", base_url="http://x/v1", model="m",
                             messages=[{"role": "user", "content": "hi"}], purpose="t", **kwargs)
        return [r for r in self.log.read() if r.get("event") == "model_call"][-1]

    def test_the_chat_default_is_recorded(self):
        self.assertEqual(self._row()["max_tokens"], 512)

    def test_an_explicit_budget_is_recorded(self):
        self.assertEqual(self._row(max_tokens=2000)["max_tokens"], 2000)


if __name__ == "__main__":
    unittest.main()

class AToolTurnGetsRoomForTheCallTests(unittest.TestCase):
    """A turn that offers tools is not sent with the plain-answer budget.

    The chat cap was 512 for every call, so a model that writes before it emits a tool call was
    cut first: the turn came back with no tool_call, and the engine recorded a model that chose
    no tool. The CI chain step failed on that, and reply_cut_short was in its log.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.keys = ProviderKeyStore(root / "keys", allow_plaintext=True)
        self.keys.save("gemini", "test-key-not-a-secret")
        self.caller = ModelCaller(self.keys, RunLog(root / "runlog"), timeout=5)
        self.sent = []

    def tearDown(self):
        self.tmp.cleanup()

    def _call(self, *, tools=None):
        sent = self.sent

        class Capture(FakeClient):
            def post(self, _url, **_kw):
                sent.append(_kw.get("json") or {})
                return FakeResponse(200, {"choices": [{"message": {"content": "ok"},
                                                       "finish_reason": "stop"}],
                                          "usage": {"total_tokens": 1}})

        with patch("httpx.Client", Capture):
            self.caller.call(provider="gemini", base_url="http://x/v1", model="m",
                             messages=[{"role": "user", "content": "hi"}], purpose="t",
                             tools=tools)

    def test_a_plain_answer_keeps_the_measured_cap(self):
        self._call()
        self.assertEqual(self.sent[-1]["max_tokens"], 512)

    def test_a_turn_that_offers_tools_is_sent_with_more_room(self):
        self._call(tools=[{"type": "function", "function": {"name": "dwg_inspect"}}])
        self.assertEqual(self.sent[-1]["max_tokens"], 4096,
                         "a tool turn was sent with the plain-answer budget")
        self.assertEqual(self.sent[-1]["tool_choice"], "auto")

    def test_the_budget_lives_in_sampling_for_not_in_one_call_site(self):
        """Every caller that offers tools gets the larger cap, not only the chat route."""
        self.assertEqual(sampling_for([])["max_tokens"], 512)
        self.assertEqual(sampling_for([], [{"type": "function", "function": {"name": "x"}}])["max_tokens"], 4096)


class RefusalKindTests(unittest.TestCase):
    """The word a refusal starts with, one per fault. A wrong one costs a working model."""

    def kind(self, status, said):
        from continuum_mcp.security.model_call import _refusal_kind
        return _refusal_kind(status, said)

    def test_a_message_that_is_too_long_is_not_a_wrong_model(self):
        # This one used to read as not_a_chat_model, and it would have taken a working model
        # out of the arena while the real answer was "shorten the message".
        self.assertEqual(self.kind(400, "invalid model input: context too long"), "context_too_long")
        self.assertEqual(self.kind(400, "context length exceeded"), "context_too_long")
        self.assertEqual(self.kind(400, "request exceeds the available context size"), "context_too_long")
        # The provider's own words for a name it will not take, and not a request it will not take.
        self.assertEqual(self.kind(400, "invalid model name: foo"), "not_a_chat_model")
        self.assertEqual(self.kind(400, "not a valid model"), "not_a_chat_model")

    def test_the_same_meaning_written_two_ways_is_one_kind(self):
        self.assertEqual(self.kind(400, "model_not_found"), self.kind(404, "Model not found"))
        self.assertEqual(self.kind(400, "model_not_found"), "not_a_chat_model")

    def test_a_missing_model_on_404_is_the_model_not_the_request(self):
        self.assertEqual(self.kind(404, "model not found"), "not_a_chat_model")

    def test_the_other_three_are_their_own_words(self):
        self.assertEqual(self.kind(401, "Invalid API Key"), "key_rejected")
        self.assertEqual(self.kind(403, "forbidden"), "key_rejected")
        self.assertEqual(self.kind(429, "slow down"), "rate_limited")
        self.assertEqual(self.kind(400, "bad payload"), "bad_request")
        self.assertEqual(self.kind(500, "boom"), "provider_error")
