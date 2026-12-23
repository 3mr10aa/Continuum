"""The keyless chain: what it carries, which door it knocks on, and what it says when empty.

Measured on 23 December 2026 with one tiny request each, from the build box:

    kilo ......... 200
    pollinations . 200 on https://text.pollinations.ai/openai, 404 "Cannot POST" on
                   https://text.pollinations.ai/chat/completions
    free.ai ...... 402 "This chat request needs ~100 tokens. You have 5 available"

The 404 was this file's defect: the base was right and the path was another provider's.
The 402 is a paid provider, so it is not in a keyless chain. Both are decisions, so both
have a test that fails if the decision is reverted.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp import keyless
from continuum_mcp.security import RunLog, PermissionGate
from continuum_mcp.security.keystore import ProviderKeyStore
from continuum_mcp.orchestration import Panel
from continuum_mcp.security.model_call import ModelCallError
from continuum_mcp.http_api import ApiApp, ApiServer

PROVIDERS = Path(__file__).resolve().parents[1] / "continuum_mcp" / "data" / "providers.json"


class ChainTests(unittest.TestCase):
    def test_the_keyless_chain_carries_no_paid_provider(self):
        """free.ai answered 402 for a keyless caller; a paid door is not a fallback."""
        ids = [e["id"] for e in keyless.CHAIN]
        self.assertNotIn("free.ai", ids)
        # And the two that answer are still there, in the order they were measured in.
        self.assertEqual(ids, ["kilo", "pollinations"])

    def test_pollinations_knocks_on_the_openai_door(self):
        """The base was right and the path was wrong: /openai answers, /chat/completions 404s."""
        entry = next(e for e in keyless.CHAIN if e["id"] == "pollinations")
        self.assertEqual(entry["base_url"].rstrip("/"), "https://text.pollinations.ai")
        self.assertEqual(entry["path"], "/openai")

    def test_every_entry_says_where_it_lives(self):
        for entry in keyless.CHAIN:
            self.assertTrue(entry.get("base_url"), entry)
            self.assertTrue(entry.get("model"), entry)


class ProbeTests(unittest.TestCase):
    def test_the_probe_counts_what_answers_and_names_the_rest(self):
        """A number, not a promise: one of two answered, and the other said 404."""
        import urllib.error

        class _Resp:
            status = 200
            def read(self, n=-1):
                return b"{}"
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        def fake_urlopen(req, timeout=None):
            if "text.pollinations.ai" in req.full_url:
                raise urllib.error.HTTPError(req.full_url, 404, "Cannot POST", {}, None)
            return _Resp()

        real = keyless.urllib.request.urlopen if hasattr(keyless, "urllib") else None
        import urllib.request as ur
        original = ur.urlopen
        ur.urlopen = fake_urlopen
        try:
            counts = keyless.answering()
        finally:
            ur.urlopen = original
        answered, asked, good, why = counts
        self.assertEqual((answered, asked), (1, 2))
        self.assertEqual(good, ["kilo"])
        self.assertEqual(why.get("pollinations"), "404")
        self.assertIn("1 من 2", keyless.answering_line(counts))

    def test_an_empty_chain_says_set_a_model(self):
        line = keyless.answering_line((0, 2, [], {"kilo": "ConnectError", "pollinations": "404"}))
        self.assertIn("مفيش مزوّد بلا مفتاح بيرد", line)


class _FailingCaller:
    def call(self, **kwargs):
        raise ModelCallError("kilo", "stream failed", status=None)


class KeylessFailureTests(unittest.TestCase):
    """The screen: a keyless chain that answers nothing sends the person to set a model."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.log = RunLog(root / "runlog")
        self.gate = PermissionGate(root / "grants.json", runlog=self.log)
        self.keys = ProviderKeyStore(root / "keys", allow_plaintext=True)
        self.caller = _FailingCaller()
        self.app = ApiApp(providers_path=PROVIDERS, key_store=self.keys, run_log=self.log,
                          permissions=self.gate,
                          panel=Panel(self.caller, self.log, root / "runs", self.gate),
                          model_caller=self.caller)
        self.server = ApiServer(self.app, session_path=root / "session.json")
        self.info = self.server.start()

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def test_a_keyless_failure_says_set_a_model(self):
        import http.client
        from continuum_mcp import netcheck
        self.gate.grant("automation.model_call", user_words="automatic")
        real = netcheck.online
        netcheck.online = lambda: True
        try:
            conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=10)
            conn.request("POST", "/v1/chat",
                         body=json.dumps({"session_id": "s1", "message": "hi"}),
                         headers={"Authorization": f"Bearer {self.info['token']}",
                                  "Content-Type": "application/json"})
            raw = conn.getresponse().read().decode("utf-8", "replace")
        finally:
            netcheck.online = real
        self.assertIn('"code": "keyless_none"', raw)
        self.assertIn("مفيش مزوّد بلا مفتاح بيرد", raw)


if __name__ == "__main__":
    unittest.main()
