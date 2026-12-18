"""What the HTTP surface refuses, and how much a failing turn may spend.

Two bounds, both of them about a request that is not what the engine expects:

* a chunked body (no Content-Length) used to be read as "no body" - a request the engine could
  not parse looked like a request that was empty. It is refused by name now;
* the fallback chain is every live model of every verified provider, which on a machine with a
  few keys is dozens of paid calls. A failing turn may walk MAX_FALLBACKS of them, no more.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp import http_api
from continuum_mcp.http_api import ApiApp, ApiServer, fallback_chain, MAX_FALLBACKS
from continuum_mcp.orchestration import Panel
from continuum_mcp.security import PermissionGate, RunLog

PROVIDERS = Path(__file__).resolve().parents[1] / "continuum_mcp" / "data" / "providers.json"


class Caller:
    def call(self, **kwargs):
        return {"status": 200, "text": "answer", "choices": 1}


class _Keys:
    def __init__(self, path, providers=()):
        self.dir = Path(path)
        self._providers = list(providers)

    def describe(self):
        return {"protection": "none", "providers": self._providers, "fingerprint_scheme": "sha256-8"}

    def fingerprint(self, provider):
        return "abcd1234"

    def load(self, provider):
        return "sk-test"


class HttpBoundTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.log = RunLog(root / "runlog")
        self.gate = PermissionGate(root / "grants.json", runlog=self.log)
        caller = Caller()
        self.app = ApiApp(providers_path=PROVIDERS, key_store=_Keys(root / "keys"),
                          run_log=self.log, permissions=self.gate,
                          panel=Panel(caller, self.log, root / "runs", self.gate),
                          model_caller=caller)
        self.server = ApiServer(self.app, session_path=root / "session.json")
        self.info = self.server.start()

    def tearDown(self):
        self.server.stop()

    def test_a_chunked_body_is_refused_by_name(self):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=10)
        conn.putrequest("POST", "/v1/permissions/grant")
        conn.putheader("Authorization", f"Bearer {self.info['token']}")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Transfer-Encoding", "chunked")
        conn.endheaders()
        conn.send(b"5\r\n{\"a\":\r\n0\r\n\r\n")
        response = conn.getresponse()
        body = json.loads(response.read().decode())
        conn.close()
        self.assertEqual(response.status, 400, body)
        self.assertIn("Transfer-Encoding", body["error"]["message"])

    def test_the_fallback_chain_is_bounded(self):
        # Ten verified providers, each listing five models: fifty candidates, three allowed.
        self.app.catalog = {row["id"]: {"live_models": [f"m{i}" for i in range(5)]}
                            for row in self.app.providers[:10]}
        self.app.key_states = _Verified()
        chain = fallback_chain(self.app, {"message": "hello"}, already=set())
        self.assertLessEqual(len(chain), MAX_FALLBACKS)


class _Verified:
    def state(self, provider, has_key=False):
        return {"state": "verified"}


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
