"""callable is a prediction, and the window shows it as a number.

GET /v1/providers computes callable as: a stored key, a documented api_base, and
openai_compatible == "yes". No request is made to the provider. Nothing in the row is evidence
that the provider answers, and `callable_now` is a count of predictions.

This file pins the honest behaviour: a provider that has never answered a call is not reported
as callable, and the configuration fact stays visible under a name that does not claim a call.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp.http_api import ApiApp, ApiServer  # noqa: E402
from continuum_mcp.orchestration import Panel  # noqa: E402
from continuum_mcp.security import PermissionGate, RunLog  # noqa: E402
from continuum_mcp.security.keystore import ProviderKeyStore  # noqa: E402
from continuum_mcp.security.model_call import ModelCaller, ModelCallError  # noqa: E402

PROVIDERS = ROOT / "continuum_mcp" / "data" / "providers.json"
PROVIDER = "groq"  # a stored key, a documented base and openai_compatible "yes" is not enough to be callable


class FakeResponse:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body


class FakeClient:
    def __init__(self, status=200, **_kwargs):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def post(self, *_args, **_kwargs):
        if self.status == 200:
            return FakeResponse(200, {"choices": [{"message": {"content": "answered"}}],
                                      "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
        return FakeResponse(self.status, {"error": {"message": "upstream said no"}})


class CallableIsAPredictionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.log = RunLog(self.root / "runlog")
        self.gate = PermissionGate(self.root / "grants.json", runlog=self.log)
        self.keys = ProviderKeyStore(self.root / "keys", allow_plaintext=True)
        self.caller = ModelCaller(self.keys, self.log)
        self.app = ApiApp(providers_path=PROVIDERS, key_store=self.keys, run_log=self.log,
                          permissions=self.gate, panel=Panel(self.caller, self.log, self.root / "runs", self.gate),
                          model_caller=self.caller)
        self.server = ApiServer(self.app, session_path=self.root / "session.json")
        self.addCleanup(self.server.stop)
        self.info = self.server.start()
        self.keys.save(PROVIDER, "gsk_a_key_that_was_never_used_0001")

    def row(self, provider=PROVIDER):
        return next(r for r in self.app.provider_rows() if r["id"] == provider)

    def call(self, status=200):
        with patch("httpx.Client", lambda **kwargs: FakeClient(status, **kwargs)):
            return self.caller.call(provider=PROVIDER, base_url="https://api.groq.com/openai/v1",
                                    model="a-model", messages=[{"role": "user", "content": "hi"}])

    def providers_payload(self):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=10)
        conn.request("GET", "/v1/providers", headers={"Authorization": f"Bearer {self.info['token']}"})
        body = conn.getresponse().read().decode()
        conn.close()
        return json.loads(body)

    # -- the property ------------------------------------------------------
    def test_a_stored_key_is_not_a_successful_call(self):
        row = self.row()
        self.assertTrue(row["has_key"], "the fixture needs a stored key for this to test anything")
        self.assertFalse(row["callable"],
                         f"{PROVIDER} has a key and a documented base and has answered nothing, and it is "
                         f"reported callable: {json.dumps({k: row[k] for k in ('has_key', 'api_base', 'openai_compatible')})}")

    def test_the_configuration_fact_stays_visible_under_its_own_name(self):
        row = self.row()
        self.assertIn("configured", row,
                      "the prediction is gone from callable, so the fact behind it needs a name of its own")
        self.assertTrue(row["configured"], "the row is configured for calls; that fact should not be lost")

    def test_a_successful_call_is_what_makes_a_provider_callable(self):
        self.call(200)
        self.assertTrue(self.row()["callable"],
                        "the provider answered a call and is still not reported callable")

    def test_a_failed_call_does_not_make_a_provider_callable(self):
        with self.assertRaises(ModelCallError):
            self.call(500)
        self.assertFalse(self.row()["callable"],
                         "a call that failed with HTTP 500 is being reported as a callable provider")

    def test_the_number_the_window_shows_counts_calls_not_keys(self):
        payload = self.providers_payload()
        self.assertEqual(payload["callable_now"], 0,
                         f"callable_now says {payload['callable_now']} before a single call was made")
        self.call(200)
        payload = self.providers_payload()
        self.assertEqual(payload["callable_now"], 1,
                         "callable_now does not follow the rows: one provider answered, and it is not counted")


if __name__ == "__main__":
    unittest.main()
