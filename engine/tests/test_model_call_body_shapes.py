"""A provider that answers with something other than a completion object.

A JSON list carrying an error (Gemini's free-tier 403 answers that way) used to raise
AttributeError inside ModelCaller, so a provider refusal arrived as an engine crash. A refusal
is a refusal: it is recorded with its status and raised as ModelCallError.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp.security import RunLog  # noqa: E402
from continuum_mcp.security.keystore import ProviderKeyStore  # noqa: E402
from continuum_mcp.security.model_call import ModelCaller, ModelCallError  # noqa: E402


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
