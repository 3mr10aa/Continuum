"""The two permission routes act on the scope they own, and only that one.

Three claims:

* a revoke sentence revokes, and an "enable it" sentence on the revoke route is refused - the
  unit test Amr asked for on 18 December;
* a sentence about one chat does not reach the project-wide grant, in either direction. It did:
  `read_automation_words()` was called without a chat, so "for this chat" resolved to no scope
  and was written as the project's;
* a refusal changes nothing on disk.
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
from continuum_mcp.security.keystore import ProviderKeyStore

PROVIDERS = Path(__file__).resolve().parents[1] / "continuum_mcp" / "data" / "providers.json"


class FakeCaller:
    def call(self, **kwargs):
        return {"provider": kwargs.get("provider"), "model": kwargs.get("model"), "status": 200,
                "text": "answer", "usage": {}}


class ScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.root = root
        self.log = RunLog(root / "runlog")
        self.gate = PermissionGate(root / "grants.json", runlog=self.log)
        self.keys = ProviderKeyStore(root / "keys", allow_plaintext=True)
        caller = FakeCaller()
        app = ApiApp(providers_path=PROVIDERS, key_store=self.keys, run_log=self.log,
                     permissions=self.gate, panel=Panel(caller, self.log, root / "runs", self.gate),
                     model_caller=caller)
        self.server = ApiServer(app, session_path=root / "session.json")
        self.info = self.server.start()
        self.token = self.info["token"]
        # The grant route sits behind the automation setting: it is on, set by the person.
        self.gate.set_automation(automatic=True, surface="settings")

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def post(self, path, body):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=10)
        conn.request("POST", path, body=json.dumps(body),
                     headers={"Authorization": f"Bearer {self.token}",
                              "Content-Type": "application/json"})
        response = conn.getresponse()
        payload = json.loads(response.read().decode())
        conn.close()
        return response.status, payload

    # -- what the routes are for ------------------------------------------
    def test_a_revoke_sentence_revokes(self):
        code, body = self.post("/v1/permissions/grant", {"words": "خليها أوتوماتيك للمشروع"})
        self.assertEqual(code, 200, body)
        self.assertTrue(self.gate.is_allowed("automation.model_call"))
        code, body = self.post("/v1/permissions/revoke", {"words": "أوقف الأتمتة"})
        self.assertEqual(code, 200, body)
        self.assertFalse(self.gate.is_allowed("automation.model_call"))

    def test_an_enable_sentence_on_the_revoke_route_is_refused(self):
        self.post("/v1/permissions/grant", {"words": "خليها أوتوماتيك للمشروع"})
        code, body = self.post("/v1/permissions/revoke", {"words": "فعّل الأتمتة"})
        self.assertEqual(code, 403, body)
        self.assertEqual(body["error"]["code"], "not_a_grant")
        self.assertTrue(self.gate.is_allowed("automation.model_call"),
                        "a refused revoke took the grant with it")

    # -- the scope the sentence named --------------------------------------
    def test_a_sentence_about_one_chat_does_not_grant_the_project(self):
        code, body = self.post("/v1/permissions/grant",
                               {"words": "خليها أوتوماتيك للشات", "chat_id": "chat-7"})
        self.assertEqual(code, 403, body)
        self.assertEqual(body["error"]["code"], "one_chat_only")
        self.assertFalse(self.gate.is_allowed("automation.model_call"))

    def test_a_sentence_about_one_chat_does_not_revoke_the_project(self):
        self.post("/v1/permissions/grant", {"words": "خليها أوتوماتيك للمشروع"})
        code, body = self.post("/v1/permissions/revoke",
                               {"words": "أوقف الأتمتة", "chat_id": "chat-7"})
        self.assertEqual(code, 403, body)
        self.assertEqual(body["error"]["code"], "one_chat_only")
        self.assertTrue(self.gate.is_allowed("automation.model_call"),
                        "a chat-scoped revoke removed the project-wide grant")

    def test_the_project_sentence_still_grants_with_no_chat_named(self):
        code, body = self.post("/v1/permissions/grant", {"words": "خليها أوتوماتيك للمشروع"})
        self.assertEqual(code, 200, body)
        self.assertTrue(self.gate.is_allowed("automation.model_call"))


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
