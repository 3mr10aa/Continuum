"""POST /v1/runs must not call a provider inside the request handler.

A card that named no model was filled by asking the provider for its live list - inside the
request, with the provider's 20-second timeout in front of it. A slow provider held the shell's
request open for a card the person can fill in, and an unreachable one held it for the timeout
before answering at all. The cached catalogue is the source now; a cold cache gets a short
budget and no more, and a list that does not arrive in time is a 409 that says which model to
name.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.http_api import ApiApp, ApiServer
from continuum_mcp.orchestration import Panel
from continuum_mcp.security import PermissionGate, RunLog

PROVIDERS = Path(__file__).resolve().parents[1] / "continuum_mcp" / "data" / "providers.json"


class Caller:
    def call(self, **kwargs):
        return {"status": 200, "text": "answer", "choices": 1}


class _Keys:
    def __init__(self, path):
        self.dir = Path(path)

    def describe(self):
        return {"protection": "none", "providers": [], "fingerprint_scheme": "sha256-8"}


class RunsRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        log = RunLog(root / "runlog")
        gate = PermissionGate(root / "grants.json", runlog=log)
        gate.grant("automation.model_call", user_words="automatic")
        caller = Caller()
        self.app = ApiApp(providers_path=PROVIDERS, key_store=_Keys(root / "keys"), run_log=log,
                          permissions=gate, panel=Panel(caller, log, root / "runs", gate),
                          model_caller=caller)
        self.server = ApiServer(self.app, session_path=root / "session.json")
        self.info = self.server.start()

    def tearDown(self):
        self.server.stop()

    def post(self, path, body):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=20)
        conn.request("POST", path, body=json.dumps(body),
                     headers={"Authorization": f"Bearer {self.info['token']}",
                              "Content-Type": "application/json"})
        response = conn.getresponse()
        payload = json.loads(response.read().decode())
        conn.close()
        return response.status, payload

    def test_a_card_with_no_cache_and_a_silent_provider_does_not_wait_for_it(self):
        """The provider's own timeout must not become the request's.

        The fetch is real work and worth trying - a warm cache is a lookup and a fast provider
        answers at once - but a provider that never answers must not hold the person's request.
        Twenty seconds is what it used to cost; the budget is two.
        """
        import time

        def silent(_provider):
            time.sleep(20)
            return {"models": []}

        self.app.provider_models = silent
        self.app.catalog = {}
        started = time.time()
        code, body = self.post("/v1/runs", {"request": "x",
                                            "models": [{"provider": "groq", "model": ""}]})
        elapsed = time.time() - started
        self.assertEqual(code, 409, body)
        self.assertEqual(body["error"]["code"], "no_auto_model")
        # An upper bound on a deadline the handler owes the person: the provider sleeps 20s and
        # the route must give up on it well before that. The 8 is the margin between "gave up"
        # and "waited", so a failure is diagnosed as a code that waited, not a slow machine.
        self.assertLess(elapsed, 8.0, f"the handler waited {elapsed:.1f}s for the provider")

    def test_a_card_is_filled_when_the_provider_answers_inside_the_budget(self):
        def listed(_provider):
            return {"ok": True, "models": [{"id": "first-listed"}, {"id": "second-listed"}]}

        self.app.provider_models = listed
        self.app.catalog = {}
        code, body = self.post("/v1/runs", {"request": "x",
                                            "models": [{"name": "a", "provider": "groq",
                                                        "base_url": "https://api.example/v1",
                                                        "model": ""}]})
        self.assertEqual(code, 200, body)
        # The run record is where the resolved id lands: the card's own name stays "a".
        rows = self.app.run_log.read(limit=50)
        record = json.loads(Path(rows[0]["file"]).read_text(encoding="utf-8"))
        self.assertEqual(record["results"][0]["model_id"], "first-listed")

    def test_a_card_is_filled_from_the_cached_catalogue(self):
        self.app.catalog = {"groq": {"live_models": ["llama-3.1-8b"]}}

        def refuse(_provider):
            raise AssertionError("the cache was enough")

        self.app.provider_models = refuse
        code, body = self.post("/v1/runs", {"request": "x",
                                            "models": [{"name": "a", "provider": "groq",
                                                        "base_url": "https://api.example/v1",
                                                        "model": ""}]})
        # The claim is that the cache was enough: provider_models raises if it is called, so
        # reaching a 200 at all is the proof. The card keeps its own name in the run.
        self.assertEqual(code, 200, body)
        self.assertEqual(body["run"]["models"][0]["name"], "a")


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
