"""What the check button is allowed to say: the provider's own words, and never the key.

The page has one job on this row - tell a person whether their key works and, when it does
not, let the provider name the problem. A paraphrase would be this engine guessing at
someone else's diagnosis, so the check returns the provider's own line, redacted.

Four claims, each of which can fail on its own:

* a failing check returns the provider's message and the state it maps to;
* the key never appears in the response, whatever the provider echoes back;
* a token that arrives inside the provider's text is removed by pattern too, so a key this
  engine never stored cannot ride out on a provider's error body;
* with no key stored the route makes no call at all - the prober is never reached.
"""

from __future__ import annotations

import http.client
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.http_api import ApiApp, ApiServer, _redact
from continuum_mcp.orchestration import Panel
from continuum_mcp.security import PermissionGate, RunLog
from continuum_mcp.security.keystate import KeyStateRegistry
from continuum_mcp.security.token_store import build_keyring

PROVIDERS = Path(__file__).resolve().parents[1] / "continuum_mcp" / "data" / "providers.json"
SECRET = "tst_fixture_key_that_must_never_be_echoed_4455"


class InMemoryKeySource:
    def __init__(self):
        self.key = os.urandom(32)

    def get_or_create(self, store_id):
        return self.key


class WordProber:
    """A prober that answers with whatever the provider is imagined to have said."""

    def __init__(self, status=401, message=""):
        self.status, self.message, self.calls = status, message, 0

    def __call__(self, row):
        self.calls += 1
        return {"status": self.status, "latency_ms": 9, "message": self.message}


class FakeCaller:
    def call(self, **kwargs):
        return {"status": 200, "text": "ok", "usage": {}, "choices": 1, "tool_calls": []}


class CheckMessageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        log = RunLog(self.root / "runlog")
        gate = PermissionGate(self.root / "grants.json", runlog=log)
        keyring = build_keyring(self.root / "keys", key_source=InMemoryKeySource())
        self.prober = WordProber()
        self.app = ApiApp(providers_path=PROVIDERS, key_store=keyring, run_log=log,
                          permissions=gate, key_states=KeyStateRegistry(self.root / "keystates.json"),
                          panel=Panel(FakeCaller(), log, self.root / "runs", gate),
                          model_caller=FakeCaller(), prober=self.prober)
        self.server = ApiServer(self.app, session_path=self.root / "session.json")
        self.info = self.server.start()
        self.token = self.info["token"]
        self.provider = "groq"

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def req(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=10)
        conn.request(method, path, body=json.dumps(body) if body is not None else None,
                     headers={"Authorization": f"Bearer {self.token}",
                              "Content-Type": "application/json"})
        response = conn.getresponse()
        raw = response.read().decode()
        conn.close()
        return response.status, raw

    def save_key(self):
        return self.req("POST", f"/v1/providers/{self.provider}/key", {"api_key": SECRET})

    # -- the provider's words ---------------------------------------------
    def test_a_rejected_key_comes_back_in_the_providers_own_words(self):
        self.save_key()
        self.prober.status, self.prober.message = 401, "Incorrect API key provided: sk-live-9f8e7d6c5b4a"
        code, raw = self.req("POST", f"/v1/providers/{self.provider}/check", {})
        self.assertEqual(code, 200, raw)
        state = json.loads(raw)["key_state"]
        self.assertEqual(state["state"], "auth_failed")
        self.assertIn("Incorrect API key provided", state["last_message"])
        self.assertEqual(state["last_status"], 401)

    def test_a_pass_says_what_was_measured_not_that_everything_is_fine(self):
        self.save_key()
        self.prober.status, self.prober.message = 200, "7 models"
        code, raw = self.req("POST", f"/v1/providers/{self.provider}/check", {})
        self.assertEqual(code, 200, raw)
        state = json.loads(raw)["key_state"]
        self.assertEqual(state["state"], "key_authenticated")
        self.assertEqual(state["last_message"], "7 models")

    # -- the key never comes back -----------------------------------------
    def test_the_stored_key_never_appears_even_when_the_provider_echoes_it(self):
        self.save_key()
        self.prober.status = 401
        self.prober.message = f"Incorrect API key provided: {SECRET}. Check your account."
        code, raw = self.req("POST", f"/v1/providers/{self.provider}/check", {})
        self.assertEqual(code, 200, raw)
        self.assertNotIn(SECRET, raw)
        # Either filter may be the one that takes it out: both run on this path now, and the
        # assertion is that the key is gone and the line says a redaction happened.
        message = json.loads(raw)["key_state"]["last_message"]
        self.assertTrue("***" in message or "[REDACTED]" in message, message)
        # The providers list is the other door the same row leaves by.
        _code, providers = self.req("GET", "/v1/providers")
        self.assertNotIn(SECRET, providers)
        self.assertIn("Incorrect API key provided", providers)

    def test_a_bearer_token_in_the_providers_text_is_removed_by_pattern(self):
        # A key this engine never stored can still arrive inside a provider's error body.
        line = _redact("Authorization: Bearer abcdef0123456789abcdef was rejected", "")
        self.assertNotIn("abcdef0123456789abcdef", line)
        self.assertIn("rejected", line)

    def test_the_shapes_the_product_redacts_are_redacted_here_too(self):
        """Six token shapes a provider could echo, and none of them may reach the page.

        The route used to run only the narrow filter, which knows the stored key and the sk-
        family. These are the shapes security.redaction.redact knows and _redact did not, so
        both run on this path now.
        """
        shapes = ["ghp_" + "a" * 24, "AIza" + "b" * 30, "xoxb-" + "1" * 12,
                  "c" * 40, "token: hunter2xyz", "sk-live-abcdefghijklmn"]
        self.save_key()
        for shape in shapes:
            self.prober.status = 401
            self.prober.message = f"the provider said: {shape}"
            code, raw = self.req("POST", f"/v1/providers/{self.provider}/check", {})
            self.assertEqual(code, 200, raw)
            self.assertNotIn(shape, raw, f"{shape[:8]}... reached the response")
            self.assertIn("[REDACTED]", json.loads(raw)["key_state"]["last_message"])

    def test_the_message_is_one_short_line(self):
        self.save_key()
        self.prober.message = "line one\n\nline two\t" + "x" * 400
        _code, raw = self.req("POST", f"/v1/providers/{self.provider}/check", {})
        message = json.loads(raw)["key_state"]["last_message"]
        self.assertNotIn("\n", message)
        self.assertLessEqual(len(message), 240)

    # -- nothing happens without a key ------------------------------------
    def test_without_a_stored_key_the_route_calls_nothing(self):
        code, raw = self.req("POST", f"/v1/providers/{self.provider}/check", {})
        self.assertEqual(code, 404, raw)
        self.assertEqual(self.prober.calls, 0, "the check called a provider with no key stored")
        self.assertNotIn(SECRET, raw)

    def test_an_unknown_provider_is_not_found_and_calls_nothing(self):
        code, _raw = self.req("POST", "/v1/providers/not-a-provider/check", {})
        self.assertEqual(code, 404)
        self.assertEqual(self.prober.calls, 0)


if __name__ == "__main__":
    unittest.main()
