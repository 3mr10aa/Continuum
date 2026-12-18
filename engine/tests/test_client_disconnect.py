"""A closed window is not a broken provider, and a paid provider needs a verified key.

The bug this file exists for: when the person closed the window mid-answer, the write to
the client raised an OSError, the chat loop's generic handler read that as "this model
failed", and the same question went down the fallback chain - to a paid provider, with
the person's key, for an answer nobody was left to read - while the model that was
working got recorded as broken. Measured on windows-latest: `ConnectionAbortedError` in
engine.err and `fell_back_from` in the same stream.
"""
import json
import http.client
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from continuum_mcp.http_api import ApiApp, ApiServer, fallback_chain  # noqa: E402
from continuum_mcp.orchestration import Panel  # noqa: E402
from continuum_mcp.security import PermissionGate, RunLog  # noqa: E402
from continuum_mcp.security.keystore import ProviderKeyStore  # noqa: E402
from continuum_mcp.security.model_call import ModelCallError  # noqa: E402

PROVIDERS = Path(__file__).resolve().parents[1] / "continuum_mcp" / "data" / "providers.json"


class SlowCaller:
    """A model that answers slowly, with enough text that the writes cannot all land."""

    def __init__(self, text, fail_first_with=None):
        self.text = text
        self.fail_first_with = fail_first_with
        self.seen = []

    def call(self, *, provider, base_url, model, messages, purpose="", keyless=False, api_key=None):
        self.seen.append({"provider": provider, "model": model})
        time.sleep(0.3)
        if self.fail_first_with is not None and len(self.seen) == 1:
            raise ModelCallError(f"{provider}/{model} failed: HTTP {self.fail_first_with}",
                                 status=self.fail_first_with, provider=provider, model=model)
        return {"provider": provider, "model": model, "status": 200, "text": self.text,
                "usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7}}


class Harness(unittest.TestCase):
    text = "x" * 200_000
    fail_first_with = None

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.log = RunLog(root / "runlog")
        self.gate = PermissionGate(root / "grants.json", runlog=self.log)
        self.keys = ProviderKeyStore(root / "keys", allow_plaintext=True)
        self.caller = SlowCaller(self.text, self.fail_first_with)
        self.panel = Panel(self.caller, self.log, root / "runs", self.gate)
        self.app = ApiApp(providers_path=PROVIDERS, key_store=self.keys, run_log=self.log,
                          permissions=self.gate, panel=self.panel, model_caller=self.caller)
        self.server = ApiServer(self.app, session_path=root / "session.json")
        self.info = self.server.start()
        self.token = self.info["token"]
        self.gate.grant("automation.model_call", user_words="automatic")

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def events(self, name):
        return [row for row in self.log.read(limit=5000) if row.get("event") == name]

    def open_stream(self, read_first=1024):
        """Start a chat and read its first bytes, so the server is mid-answer."""
        conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=20)
        body = json.dumps({"session_id": "s1", "message": "hi",
                           "model": {"provider": "p", "base_url": "http://x", "model": "m"}})
        conn.request("POST", "/v1/chat", body=body,
                     headers={"Authorization": f"Bearer {self.token}",
                              "Content-Type": "application/json"})
        response = conn.getresponse()
        first = response.read(read_first)
        return conn, response, first


class ClientGoneTests(Harness):
    def test_a_closed_window_is_not_a_model_failure_and_costs_no_fallback(self):
        conn, _, _ = self.open_stream()
        conn.close()
        deadline = time.time() + 8
        while time.time() < deadline and not self.events("client_disconnected"):
            time.sleep(0.1)
        self.assertTrue(self.events("client_disconnected"),
                        "the disconnect was not recorded as one")
        self.assertEqual(self.events("model_fallback"), [],
                         "a closed window walked the fallback chain")
        self.assertEqual(len(self.caller.seen), 1,
                         f"another provider was called for a window nobody is reading: {self.caller.seen}")


class ProviderFailureTests(Harness):
    fail_first_with = 502

    def test_a_provider_that_fails_with_502_still_falls_back(self):
        conn, response, first = self.open_stream()
        raw = first + response.read()
        conn.close()
        deadline = time.time() + 8
        while time.time() < deadline and not self.events("model_fallback"):
            time.sleep(0.1)
        self.assertTrue(self.events("model_fallback"),
                        "a provider that failed was not replaced: the person gets nothing")
        self.assertGreaterEqual(len(self.caller.seen), 2, self.caller.seen)
        self.assertIn('"event": "done"', raw.decode("utf-8", "replace"))


def test_a_paid_provider_joins_the_fallback_only_with_a_verified_key():
    """A key that is merely stored is not a key that may be spent.

    The fallback chain is where money leaves without anybody asking: one provider being
    down sends the question to the next. A provider whose key was never verified must not
    be in that list, or a stored-but-dead key becomes a purchase.
    """
    def chain_for_state(state):
        app = types.SimpleNamespace(
            provider_rows=lambda: [{"id": "paid", "configured": True, "api_base": "https://paid.example",
                                    "key_state": {"state": state}}],
            catalog={"paid": {"live_models": ["m1"]}})
        return fallback_chain(app, {"message": "hi"}, set())

    stored = chain_for_state("stored")
    assert [e for e in stored if e.get("provider") == "paid"] == [], stored
    verified = chain_for_state("verified")
    paid = [e for e in verified if e.get("provider") == "paid"]
    assert paid and paid[0]["model"] == "m1", verified


if __name__ == "__main__":
    unittest.main()
