"""The frozen /v1 surface, tested where the code and the contract disagreed.

Four disagreements were found by reading the two side by side:

* the contract says `Host` must be `127.0.0.1:<port>`; the code checked the
  hostname only, so a page on another port could answer for this one;
* the contract carries `attachments` on `/chat` and the shell sends them; the
  platform read `messages` and `model` and dropped the rest on the floor;
* the contract lists six SSE events; the code emitted three, so a window waiting
  for `log` or `question` waited forever;
* the contract says the session file is owner-only; on Windows `chmod` is close
  to a no-op and nothing called `icacls`.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.http_api import ApiApp, ApiServer, _with_attachments
from continuum_mcp.orchestration import Panel
from continuum_mcp.security import PermissionGate, RunLog
from continuum_mcp.security.keystore import ProviderKeyStore

PROVIDERS = Path(__file__).resolve().parents[1] / "continuum_mcp" / "data" / "providers.json"
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 32).decode()


class CapturingCaller:
    def __init__(self):
        self.seen = []

    def call(self, **kwargs):
        self.seen.append(kwargs)
        return {"provider": kwargs.get("provider"), "model": kwargs.get("model"), "status": 200,
                "latency_ms": 7, "text": "answer", "usage": {"total_tokens": 3},
                "choices": 1, "tool_calls": []}


class SurfaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.log = RunLog(self.root / "runlog")
        self.gate = PermissionGate(self.root / "grants.json", runlog=self.log)
        self.keys = ProviderKeyStore(self.root / "keys", allow_plaintext=True)
        self.caller = CapturingCaller()
        self.app = ApiApp(providers_path=PROVIDERS, key_store=self.keys, run_log=self.log,
                          permissions=self.gate,
                          panel=Panel(self.caller, self.log, self.root / "runs", self.gate),
                          model_caller=self.caller)
        self.server = ApiServer(self.app, session_path=self.root / "session.json")
        self.info = self.server.start()
        self.provider = self.app.providers[0]["id"]

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def raw(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=10)
        base = {"Authorization": f"Bearer {self.info['token']}", "Content-Type": "application/json"}
        base.update(headers or {})
        conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=base)
        response = conn.getresponse()
        payload = response.read().decode()
        conn.close()
        return response.status, payload

    # -- Host --------------------------------------------------------------
    def test_a_host_on_the_wrong_port_is_refused(self):
        code, _ = self.raw("GET", "/v1/health", headers={"Host": "127.0.0.1:1"})
        self.assertEqual(code, 403)

    def test_the_loopback_address_on_the_right_port_is_accepted(self):
        code, _ = self.raw("GET", "/v1/health", headers={"Host": f"127.0.0.1:{self.info['port']}"})
        self.assertEqual(code, 200)

    def test_a_foreign_host_is_still_refused(self):
        code, _ = self.raw("GET", "/v1/health", headers={"Host": "evil.example.com"})
        self.assertEqual(code, 403)

    # -- attachments -------------------------------------------------------
    def test_an_image_attachment_reaches_the_model(self):
        status, body = self.raw("POST", "/v1/chat", {
            "model": {"provider": self.provider, "base_url": "http://127.0.0.1:9", "model": "m"},
            "message": "what is in this drawing?",
            "attachments": [{"kind": "image", "name": "plan.png", "mime": "image/png", "data_b64": PNG}]})
        self.assertEqual(status, 200)
        self.assertIn('"event": "done"', body, "the stream did not end with a done event")
        content = self.caller.seen[-1]["messages"][-1]["content"]
        self.assertIsInstance(content, list)
        kinds = [part["type"] for part in content]
        self.assertIn("image_url", kinds)
        self.assertTrue(content[0]["text"].startswith("what is in this drawing?"))

    def test_a_text_attachment_is_inlined_with_its_name(self):
        status, _ = self.raw("POST", "/v1/chat", {
            "model": {"provider": self.provider, "base_url": "http://127.0.0.1:9", "model": "m"},
            "message": "summarise",
            "attachments": [{"kind": "text", "name": "notes.txt", "text": "wall 240 mm"}]})
        self.assertEqual(status, 200)
        content = self.caller.seen[-1]["messages"][-1]["content"]
        self.assertTrue(any("notes.txt" in part.get("text", "") for part in content if part["type"] == "text"))

    def test_an_unsupported_attachment_is_set_aside_by_name_and_the_message_goes(self):
        # It used to refuse the whole message with a 400: one unusable file took the
        # person's question with it. The file is now named in the reply instead, and the
        # question is answered without it.
        #
        # The example was a video, and a video is a kind the engine carries now - it came back
        # as "arrived without usable bytes", which is a true sentence about this request and a
        # different fact. A spreadsheet is still a kind nothing reads, which is what this test
        # is about.
        status, body = self.raw("POST", "/v1/chat", {
            "model": {"provider": self.provider, "base_url": "http://127.0.0.1:9", "model": "m"},
            "message": "hi",
            "attachments": [{"kind": "spreadsheet", "name": "costs.xlsx"}]})
        self.assertEqual(status, 200)
        done = [json.loads(line[len("data: "):]) for line in body.splitlines()
                if line.startswith("data: ") and '"done"' in line]
        self.assertTrue(done, "the reply still finishes")
        set_aside = done[-1].get("set_aside") or []
        self.assertEqual([row["name"] for row in set_aside], ["costs.xlsx"])
        self.assertEqual(set_aside[0]["reason"], "unsupported_kind")
        self.assertIn("spreadsheet", set_aside[0]["said"])

    def test_more_than_ten_attachments_is_refused(self):
        items = [{"kind": "text", "name": f"n{i}.txt", "text": "x"} for i in range(11)]
        status, _ = self.raw("POST", "/v1/chat", {
            "model": {"provider": self.provider, "base_url": "http://127.0.0.1:9", "model": "m"},
            "message": "hi", "attachments": items})
        self.assertEqual(status, 400)

    def test_attachment_helper_leaves_plain_messages_alone(self):
        messages = [{"role": "user", "content": "hello"}]
        self.assertEqual(_with_attachments(messages, []), (messages, []))

    # -- SSE ---------------------------------------------------------------
    def test_the_stream_carries_a_log_event_before_done(self):
        _status, body = self.raw("POST", "/v1/chat", {
            "model": {"provider": self.provider, "base_url": "http://127.0.0.1:9", "model": "m"},
            "message": "hi"})
        # The wire carries the event name inside the data payload, which is the shape the shell
        # parses; this test used to read a separate `event:` line.
        events = [json.loads(line[len("data: "):])["event"] for line in body.splitlines()
                  if line.startswith("data: ")]
        self.assertIn("delta", events)
        self.assertTrue({"log", "model_call"} & set(events), "no log event before done")
        self.assertEqual(events[-1], "done")
        logged = "log" if "log" in events else "model_call"
        self.assertLess(events.index(logged), events.index("done"))

    def test_a_successful_chat_makes_the_key_state_verified(self):
        self.raw("POST", f"/v1/providers/{self.provider}/key", {"api_key": "tst_fixture_key_not_issued_by_any_provider"})
        self.raw("POST", "/v1/chat", {
            "model": {"provider": self.provider, "base_url": "http://127.0.0.1:9", "model": "m"},
            "message": "hi"})
        _code, raw = self.raw("GET", "/v1/providers")
        row = next(r for r in json.loads(raw)["providers"] if r["id"] == self.provider)
        self.assertEqual(row["key_state"]["state"], "verified")

    # -- the arena's automatic card ----------------------------------------
    def test_an_automatic_card_is_filled_by_the_engines_own_rule(self):
        """A card that names no model is the engine's choice, not the shell's.

        The shell used to take the first id the provider listed, which is not the same
        thing as the one that works: a provider lists ids it refuses. The engine's rule -
        the one /v1/chat already uses - is a model that has answered, then one nobody has
        tried, and never one recorded as refused.
        """
        # An ordinary run spends the person's keys, so it needs the automation setting on
        # as well as the scope; these tests are about the model-picking rule below it.
        self.gate.grant("automation.model_call", user_words="automatic")
        self.gate.set_automation(automatic=True, surface="settings")
        self.app.provider_models = lambda _p: {
            "models": [{"id": "refused-model"}, {"id": "works-model"}]}
        self.app.data_dir = self.root / "data"
        self.app.data_dir.mkdir(parents=True, exist_ok=True)
        (self.app.data_dir / "model_health.json").write_text(json.dumps({self.provider: {
            "refused-model": {"ok": False, "status": 404},
            "works-model": {"ok": True, "status": 200}}}), encoding="utf-8")
        status, body = self.raw("POST", "/v1/runs", {
            "models": [{"name": "one", "provider": self.provider,
                        "base_url": "http://127.0.0.1:9/v1", "model": ""}],
            "messages": [{"role": "user", "content": "q"}]})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.caller.seen[-1]["model"], "works-model",
                         "an automatic card must run the model the engine would pick")

    def test_an_automatic_card_with_no_model_left_is_refused_by_name(self):
        # An ordinary run spends the person's keys, so it needs the automation setting on
        # as well as the scope; these tests are about the model-picking rule below it.
        self.gate.grant("automation.model_call", user_words="automatic")
        self.gate.set_automation(automatic=True, surface="settings")
        self.app.provider_models = lambda _p: {"models": []}
        status, body = self.raw("POST", "/v1/runs", {
            "models": [{"name": "one", "provider": self.provider,
                        "base_url": "http://127.0.0.1:9/v1", "model": ""}],
            "messages": [{"role": "user", "content": "q"}]})
        self.assertEqual(status, 409, body)
        self.assertIn("no_auto_model", body)

    # -- session file ------------------------------------------------------
    def test_the_session_file_is_owner_only_on_posix(self):
        if sys.platform.startswith("win"):
            self.skipTest("POSIX assertion; the Windows path is covered in test_windows_contract.py")
        mode = stat.S_IMODE(os.stat(self.root / "session.json").st_mode)
        self.assertEqual(mode, 0o600)

    def test_the_session_file_holds_no_second_copy_of_the_token_anywhere_else(self):
        session = json.loads((self.root / "session.json").read_text())
        self.assertEqual(set(session), {"port", "pid", "version", "token", "endpoint", "created_at"})


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
