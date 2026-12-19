"""The automation setting: one record, two scopes, two surfaces.

Amr, 2026-12-11 09:20 (verbatim): "اعملها اوتوماتيك للمشروع او حتي للشات الواحد و ممكن تعدلها بطلب
او من الإعدادات ف اي لحظه"

Read as the requirement this file tests:
  - the setting is a scope: the whole project, or one chat, and the narrower one wins;
  - it is the person's own setting, and it changes at any moment;
  - only the person's own words and the app's settings surface may write it. No connected
    client, no tool call, no MCP surface;
  - everything downstream reads that one record, so there is not a second gate beside it.

Before this file the product had no such record: `permission_grant` was an offered MCP tool,
any client could call it with words="automatic", and the grant it wrote said issued_by "user".
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp.config import settings  # noqa: E402
from continuum_mcp.exceptions import ApprovalRequired, PolicyDenied  # noqa: E402
from continuum_mcp.security.permission import PermissionDenied, PermissionGate  # noqa: E402


class AutomationRecordTests(unittest.TestCase):
    """The record itself: what it holds, which scope wins, and who may write it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "grants.json"
        from continuum_mcp.security.runlog import RunLog

        self.log = RunLog(Path(self.tmp.name) / "runlog")
        self.gate = PermissionGate(self.path, runlog=self.log)

    def records(self):
        return json.loads(self.path.read_text()) if self.path.exists() else {}

    # -- one record, two scopes -------------------------------------------
    def test_the_record_carries_the_scope_it_was_set_for(self):
        self.gate.set_automation(automatic=True, surface="settings")
        self.gate.set_automation(automatic=True, chat_id="chat-7", surface="settings")
        automation = self.records()["automation"]
        self.assertIn("project", automation, "the project setting is not a scope of its own")
        self.assertIn("chat-7", automation.get("chats", {}), "the chat setting is not recorded under its chat")
        self.assertTrue(automation["project"]["automatic"])
        self.assertEqual(automation["chats"]["chat-7"]["surface"], "settings")
        self.assertIn("granted_at", automation["project"])
        self.assertEqual(self.gate.automation_record()["scope"], "project")
        self.assertEqual(self.gate.automation_record(chat_id="chat-7")["scope"], "chat")

    def test_a_chat_setting_is_narrower_than_the_project_setting(self):
        self.gate.set_automation(automatic=True, surface="settings")
        self.assertTrue(self.gate.automation_allowed(chat_id="chat-7"),
                        "the project setting does not cover a chat that has no setting of its own")
        self.gate.set_automation(automatic=False, chat_id="chat-7", surface="settings")
        self.assertFalse(self.gate.automation_allowed(chat_id="chat-7"),
                         "the chat setting is off and the project setting overrode it")
        self.assertTrue(self.gate.automation_allowed(chat_id="chat-8"),
                        "one chat's setting changed another chat")
        self.assertTrue(self.gate.automation_allowed(),
                        "a chat setting changed the project setting")
        self.gate.set_automation(automatic=False, surface="settings")
        self.gate.set_automation(automatic=True, chat_id="chat-9", surface="settings")
        self.assertTrue(self.gate.automation_allowed(chat_id="chat-9"),
                        "the chat setting is on and the project setting overrode it")
        self.assertFalse(self.gate.automation_allowed(chat_id="chat-10"),
                         "a chat setting covered a chat it was not set for")

    def test_nothing_is_automatic_until_the_person_sets_it(self):
        self.assertFalse(self.gate.automation_allowed())
        self.assertIsNone(self.gate.automation_record())

    # -- only two surfaces may write it -----------------------------------
    def test_only_the_persons_words_and_the_settings_surface_may_write_it(self):
        for surface in ("mcp", "tool_call", "client", "api", "", None):
            with self.assertRaises(PermissionDenied, msg="surface %r could write the setting" % (surface,)):
                self.gate.set_automation(automatic=True, surface=surface)
        self.assertEqual(self.records(), {}, "a refused surface still wrote the record")
        # both surfaces do write it, each to its own scope
        self.gate.set_automation(automatic=True, surface="person_words", user_words="automatic")
        self.gate.set_automation(automatic=True, chat_id="chat-5", surface="settings")
        automation = self.records()["automation"]
        self.assertEqual(automation["project"]["surface"], "person_words")
        self.assertEqual(automation["chats"]["chat-5"]["surface"], "settings")

    def test_the_words_surface_needs_the_persons_words(self):
        for words in ("", "ok do it", "yes please"):
            with self.assertRaises(PermissionDenied, msg="%r was accepted as the person's words" % words):
                self.gate.set_automation(automatic=True, surface="person_words", user_words=words)
        self.gate.set_automation(automatic=True, surface="person_words", user_words="خليها اوتوماتيك")
        self.assertTrue(self.gate.automation_allowed())

    def test_a_scope_grant_can_no_longer_open_it(self):
        """One source of truth: the old scope grant must not be a second way in."""
        with self.assertRaises(PermissionDenied):
            self.gate.grant("automation.execute", user_words="automatic")
        self.assertFalse(self.gate.automation_allowed())

    # -- changeable at any moment -----------------------------------------
    def test_the_setting_can_be_changed_and_removed_at_any_moment(self):
        self.gate.set_automation(automatic=True, surface="settings")
        self.assertTrue(self.gate.automation_allowed())
        self.gate.set_automation(automatic=False, surface="settings")
        self.assertFalse(self.gate.automation_allowed())
        self.gate.set_automation(automatic=True, chat_id="chat-1", surface="person_words",
                                 user_words="automatic")
        self.assertTrue(self.gate.automation_allowed(chat_id="chat-1"))
        self.assertTrue(self.gate.clear_automation(chat_id="chat-1", surface="settings"))
        self.assertFalse(self.gate.automation_allowed(chat_id="chat-1"),
                         "the chat setting was cleared and the project setting took over")
        self.assertFalse(self.gate.automation_allowed(),
                         "the project setting is off and something else said yes")
        rows = [r for r in self.gate.runlog.read(limit=100) if r.get("event") == "automation_set"]
        self.assertGreaterEqual(len(rows), 3, "the changes were not written to the log")
        self.assertTrue(all(r.get("surface") in ("person_words", "settings") for r in rows))

    def test_a_clear_from_a_refused_surface_does_nothing(self):
        self.gate.set_automation(automatic=True, surface="settings")
        with self.assertRaises(PermissionDenied):
            self.gate.clear_automation(surface="mcp")
        self.assertTrue(self.gate.automation_allowed(), "a refused clear removed the setting")


class AutomationDownstreamTests(unittest.TestCase):
    """Everything downstream reads the one record: the tools, the run approval, the run log."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / "grants.json"
        from continuum_mcp.security.runlog import RunLog
        from continuum_mcp.orchestration.panel import Panel

        self.log = RunLog(self.root / "runlog")
        self.gate = PermissionGate(self.path, runlog=self.log)

        class FakeCaller:
            def call(self, **_kwargs):
                return {"provider": "p", "model": "m", "status": 200, "text": "answer", "usage": {}}

        self.panel = Panel(FakeCaller(), self.log, self.root / "runs", self.gate)

    def awaiting_run(self, run_id="run-1", arena=True):
        """A run waiting for approval.

        `arena=False` is a plain run, and the difference matters: an arena result is approved
        without the automation setting (orchestration/panel.py), a plain run is not. The tests
        below were written before that carve-out existed and asserted the refusal for a record
        that carried an arena verdict, which is the one case where there is no refusal.
        """
        record = {"run_id": run_id, "created_at": "2026-12-11T09:00:00+0200", "purpose": "p",
                  "input_hash": "h", "messages": [], "models": ["a"],
                  "results": [{"model": "a", "output": "answer"}],
                  "status": "awaiting_approval"}
        if arena:
            record["arena"] = {"best": "a", "executed": None}
        (self.panel.dir / f"{run_id}.json").write_text(json.dumps(record), encoding="utf-8")
        return run_id

    def test_the_setting_still_guards_what_is_not_an_arena_result(self):
        # `approve` executes an arena result and nothing else, so the guard it applies to a
        # plain run is the gate's own, asserted here directly. The refusal is the same one the
        # arena path skips.
        with self.assertRaises(PermissionDenied):
            self.panel.permission.require("automation.execute")
        self.gate.set_automation(automatic=True, surface="settings")
        self.panel.permission.require("automation.execute")

    def test_an_arena_result_is_approved_without_the_setting_and_says_so(self):
        # The carve-out itself, asserted rather than assumed: the arena runs by default, so the
        # button that runs its winner does too - and the run log records that the setting was
        # skipped, so a reader can tell this from a run that passed the check.
        run_id = self.awaiting_run(arena=True)
        record = self.panel.approve(run_id)
        self.assertEqual(record["status"], "executed")
        rows = [r for r in self.log.read(limit=100) if r.get("event") == "permission_skipped"]
        self.assertTrue(rows, "the arena carve-out was used without a row saying so")
        self.assertEqual(rows[0].get("scope"), "automation.execute")
        self.assertEqual(rows[0].get("run_id"), run_id)

    def test_approving_a_run_with_no_verdict_is_refused_in_words(self):
        # A crash where a refusal belongs: `record["arena"]` raised KeyError for a run that
        # carries no verdict. Approving executes an arena result, so the answer is a refusal
        # that says what is missing, in the same shape as the others and in the same log.
        self.gate.set_automation(automatic=True, surface="settings")
        run_id = self.awaiting_run(arena=False)
        with self.assertRaises(PermissionDenied) as raised:
            self.panel.approve(run_id)
        self.assertIn("no arena verdict", str(raised.exception))
        self.assertEqual(self.panel.get(run_id)["status"], "awaiting_approval",
                         "a run with no verdict was marked executed")
        rows = [r for r in self.log.read(limit=100) if r.get("event") == "permission_denied"]
        self.assertTrue(rows, "the refusal was not written to the run log")
        self.assertEqual(rows[0].get("run_id"), run_id)
        self.assertIn("no arena verdict", rows[0].get("why", ""))

    def test_a_chat_setting_covers_that_chat_and_not_the_project(self):
        self.gate.set_automation(automatic=True, chat_id="chat-1", surface="settings")
        with self.assertRaises(PermissionDenied):
            self.panel.permission.require("automation.execute")
        self.panel.permission.require("automation.execute", chat_id="chat-1")

    def test_the_refusal_is_in_the_log(self):
        with self.assertRaises(PermissionDenied):
            self.panel.permission.require("automation.execute")
        rows = [r for r in self.log.read(limit=100) if r.get("event") == "permission_denied"]
        self.assertTrue(rows, "a refusal was not written to the run log")
        self.assertEqual(rows[0].get("scope"), "automation.execute")


class AutomationSurfaceTests(unittest.TestCase):
    """The two surfaces, and the one that must not exist: the client-facing tool list."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir()
        settings.workspace_roots = str(self.ws)
        settings.allow_file_writes = True
        settings.filesystem_mode = "read_write"
        settings.allow_plaintext_keys = True
        settings.data_dir = self.root / "data"
        settings.key_store_dir = self.root / "keys"
        settings.run_log_dir = self.root / "runlog"
        settings.grants_path = self.root / "grants.json"
        settings.runs_dir = self.root / "runs"
        settings.models_catalog_path = self.root / "catalog.json"
        settings.providers_path = ROOT / "continuum_mcp" / "data" / "providers.json"
        self.gate = PermissionGate(settings.grants_path)

    # -- the tool list ----------------------------------------------------
    def test_no_offered_tool_can_write_the_setting(self):
        import inspect
        from continuum_mcp.server import create_mcp_server
        mcp = create_mcp_server()
        tools = {t.name: t for t in mcp._tool_manager.list_tools()}
        self.assertNotIn("permission_grant", tools,
                         "a client is offered a tool that writes the approval record")
        for name, tool in tools.items():
            source = inspect.getsource(tool.fn)
            for seam in ("set_automation(", "permissions().grant(", "clear_automation("):
                self.assertNotIn(seam, source,
                                 "%s is offered to clients and reaches %s" % (name, seam))

    def test_a_mutating_tool_reads_the_one_record(self):
        from continuum_mcp.server import create_mcp_server
        mcp = create_mcp_server()
        tool = mcp._tool_manager.get_tool("workspace_write")
        with self.assertRaises(ApprovalRequired):
            tool.fn(path="one.txt", content="x")
        self.assertFalse((self.ws / "one.txt").exists(), "a write landed with no setting")
        self.gate.set_automation(automatic=True, surface="settings")
        tool.fn(path="one.txt", content="x")
        self.assertTrue((self.ws / "one.txt").exists(), "the setting is on and the tool still refused")
        self.gate.set_automation(automatic=False, surface="settings")
        with self.assertRaises(ApprovalRequired):
            tool.fn(path="two.txt", content="x")
        self.assertFalse((self.ws / "two.txt").exists(), "the setting was switched off and a write landed")

    # -- the two surfaces over HTTP ---------------------------------------
    def app_and_server(self):
        import http.client
        from continuum_mcp.http_api import ApiApp, ApiServer
        from continuum_mcp.orchestration.panel import Panel
        from continuum_mcp.security.runlog import RunLog
        from continuum_mcp.security.keystore import ProviderKeyStore

        class FakeCaller:
            def call(self, **_kwargs):
                return {"provider": "p", "model": "m", "status": 200, "text": "answer", "usage": {}}

        log = RunLog(self.root / "runlog")
        keys = ProviderKeyStore(self.root / "keys", allow_plaintext=True)
        caller = FakeCaller()
        app = ApiApp(providers_path=settings.providers_path, key_store=keys, run_log=log,
                     permissions=self.gate, panel=Panel(caller, log, self.root / "runs", self.gate),
                     model_caller=caller)
        server = ApiServer(app, session_path=self.root / "session.json")
        self.addCleanup(server.stop)
        info = server.start()

        def req(method, path, body=None, token=None):
            conn = http.client.HTTPConnection("127.0.0.1", info["port"], timeout=10)
            headers = {"Authorization": "Bearer %s" % (token if token is not None else info["token"]),
                       "Content-Type": "application/json"}
            conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
            response = conn.getresponse()
            raw = response.read().decode()
            conn.close()
            return response.status, raw

        return req

    def test_the_settings_surface_is_the_authenticated_route(self):
        req = self.app_and_server()
        status, _raw = req("POST", "/v1/settings/automation", {"automatic": True}, token="wrong")
        self.assertEqual(status, 401, "the settings surface answered without the token")
        self.assertFalse(self.gate.automation_allowed())
        status, raw = req("POST", "/v1/settings/automation", {"automatic": True})
        self.assertEqual(status, 200, raw)
        self.assertTrue(self.gate.automation_allowed())
        status, raw = req("POST", "/v1/settings/automation", {"automatic": False, "chat_id": "chat-2"})
        self.assertEqual(status, 200, raw)
        self.assertFalse(self.gate.automation_allowed(chat_id="chat-2"))
        status, raw = req("GET", "/v1/settings/automation")
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw)["automation"]["project"]["automatic"], True)

    def test_the_persons_own_message_in_the_chat_sets_it(self):
        req = self.app_and_server()
        status, raw = req("POST", "/v1/chat", {"session_id": "s1", "message": "اعملها اوتوماتيك للمشروع",
                                              "model": {"provider": "p", "base_url": "http://x", "model": "m"}})
        self.assertEqual(status, 200, raw)
        record = self.gate.automation_record()
        self.assertIsNotNone(record, "the person asked for it in the chat and nothing was written")
        self.assertEqual(record["surface"], "person_words")
        self.assertIn("اوتوماتيك", record["words"])
        self.assertTrue(self.gate.automation_allowed())
        # and the same words can turn it off again
        req("POST", "/v1/chat", {"session_id": "s1", "message": "مش اوتوماتيك للمشروع",
                                 "model": {"provider": "p", "base_url": "http://x", "model": "m"}})
        self.assertFalse(self.gate.automation_allowed(), "the person turned it off and it stayed on")

    def test_a_chat_request_from_a_client_does_not_write_the_setting(self):
        """A request body is not the person's words unless it is the person's message."""
        req = self.app_and_server()
        status, _raw = req("POST", "/v1/chat", {"session_id": "s1", "message": "what is in my workspace?",
                                               "automation": {"automatic": True, "surface": "settings"},
                                               "model": {"provider": "p", "base_url": "http://x", "model": "m"}})
        self.assertEqual(status, 200)
        self.assertFalse(self.gate.automation_allowed(),
                         "a client set the automation flag by putting it in the request body")


if __name__ == "__main__":
    unittest.main()
