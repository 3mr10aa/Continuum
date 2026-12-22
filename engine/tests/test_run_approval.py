"""Approval is the person's act, recorded once, against the run that was approved.

The defect this closes: `Panel.approve` skipped the permission check whenever the run record
had an `arena` key - "an arena result is approved without the automation setting". A run record
is a JSON file in the data directory, so any local process could write one with that key and
execute a model with no setting, no approval and no trace of a person.

What replaces it: `approve_by_person` writes an approval file once (O_EXCL) bound to the run id
and to a digest of the run as it is at that moment, then executes; `approve` consumes that file
and refuses when it is missing, already used, or no longer matches. The button still works,
because the press is the approval - it is the file that is no longer the authority.

Four cases, the ones the mandate names.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.orchestration.panel import Panel
from continuum_mcp.security import PermissionGate, RunLog
from continuum_mcp.security.permission import PermissionDenied

PROVIDERS = Path(__file__).resolve().parents[1] / "continuum_mcp" / "data" / "providers.json"


class FakeCaller:
    def call(self, **kwargs):
        return {"provider": kwargs.get("provider"), "model": kwargs.get("model"), "status": 200,
                "text": "answer", "usage": {}}


def arena_record(run_id="run-1", best="a"):
    return {"run_id": run_id, "created_at": "2026-12-18T20:00:00+0200", "purpose": "p",
            "input_hash": "h", "messages": [], "models": ["a", "b"],
            "results": [{"model": "a", "output": "answer a"}, {"model": "b", "output": "answer b"}],
            "status": "awaiting_approval", "arena": {"best": best, "executed": None}}


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.log = RunLog(self.root / "runlog")
        self.gate = PermissionGate(self.root / "grants.json", runlog=self.log)
        self.panel = Panel(FakeCaller(), self.log, self.root / "runs", self.gate)

    def write_run(self, record):
        path = self.panel.dir / f"{record['run_id']}.json"
        path.write_text(json.dumps(record), encoding="utf-8")
        return path

    def test_a_crafted_arena_record_is_not_an_approval(self):
        path = self.write_run(arena_record())
        before = path.read_text(encoding="utf-8")
        with self.assertRaises(PermissionDenied):
            self.panel.approve("run-1")
        self.assertEqual(path.read_text(encoding="utf-8"), before, "the run executed or changed")
        self.assertEqual(json.loads(path.read_text())["status"], "awaiting_approval")

    def test_a_person_approving_executes_once(self):
        self.write_run(arena_record())
        record = self.panel.approve_by_person("run-1", surface="http")
        self.assertEqual(record["status"], "executed")
        self.assertEqual(record["arena"]["executed"]["model"], "a")
        events = [row.get("event") for row in self.log.read(limit=50)]
        self.assertIn("run_approval_recorded", events)
        self.assertIn("run_approved", events)

    def test_a_replayed_approval_does_not_execute_twice(self):
        self.write_run(arena_record())
        self.panel.approve_by_person("run-1", surface="http")
        # A second press, and a bare approve, both refuse: the run is no longer awaiting
        # approval, so the execution happened once whatever the caller does next.
        with self.assertRaises((PermissionDenied, RuntimeError)):
            self.panel.approve_by_person("run-1", surface="http")
        with self.assertRaises((PermissionDenied, RuntimeError)):
            self.panel.approve("run-1")
        self.assertEqual(self.panel.get("run-1")["status"], "executed")
        approved = [row for row in self.log.read(limit=50) if row.get("event") == "run_approved"]
        self.assertEqual(len(approved), 1, "the run was executed more than once")

    def test_an_approval_for_another_run_is_refused(self):
        self.write_run(arena_record("run-1"))
        self.write_run(arena_record("run-2"))
        self.panel._approval_dir().mkdir(parents=True, exist_ok=True)
        # run-1's approval, filed where run-2's would be: the id inside it is what is checked.
        payload = {"run_id": "run-1", "digest": self.panel._digest(arena_record("run-1")),
                   "surface": "http"}
        (self.panel._approval_dir() / "run-2.json").write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaises(PermissionDenied):
            self.panel.approve("run-2")
        self.assertEqual(self.panel.get("run-2")["status"], "awaiting_approval")

    def test_a_run_that_changed_after_approval_is_not_executed(self):
        path = self.write_run(arena_record())
        self.panel.approve_by_person("run-1", surface="http")
        record = json.loads(path.read_text(encoding="utf-8"))
        record["status"] = "awaiting_approval"          # a second attempt on the same run
        record["results"][0]["output"] = "a different answer"   # and a different answer
        path.write_text(json.dumps(record), encoding="utf-8")
        (self.panel._approval_dir() / "run-1.json").write_text(
            json.dumps({"run_id": "run-1", "digest": "stale", "surface": "http"}),
            encoding="utf-8")
        with self.assertRaises(PermissionDenied):
            self.panel.approve("run-1")


class ApprovalRouteTests(unittest.TestCase):
    """The route is the approval: POST /v1/runs/{id}/approve."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        from continuum_mcp.http_api import ApiApp, ApiServer
        self.log = RunLog(root / "runlog")
        self.gate = PermissionGate(root / "grants.json", runlog=self.log)
        caller = FakeCaller()
        app = ApiApp(providers_path=PROVIDERS, key_store=_NoKeys(root / "keys"), run_log=self.log,
                     permissions=self.gate, panel=Panel(caller, self.log, root / "runs", self.gate),
                     model_caller=caller)
        self.panel = app.panel
        self.server = ApiServer(app, session_path=root / "session.json")
        self.info = self.server.start()

    def tearDown(self):
        self.server.stop()

    def post(self, path, body=None):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=10)
        conn.request("POST", path, body=json.dumps(body or {}),
                     headers={"Authorization": f"Bearer {self.info['token']}",
                              "Content-Type": "application/json"})
        response = conn.getresponse()
        payload = json.loads(response.read().decode())
        conn.close()
        return response.status, payload

    def test_the_route_approves_and_a_second_press_is_refused(self):
        record = arena_record()
        (self.panel.dir / "run-1.json").write_text(json.dumps(record), encoding="utf-8")
        code, body = self.post("/v1/runs/run-1/approve")
        self.assertEqual(code, 200, body)
        self.assertEqual(body["run"]["status"], "executed")
        code, body = self.post("/v1/runs/run-1/approve")
        self.assertEqual(code, 409, body)
        self.assertEqual(json.loads((self.panel.dir / "run-1.json").read_text())["status"],
                         "executed")


class _NoKeys:
    """A key store with nothing in it; this file never asks it for a key."""

    def __init__(self, path):
        self.dir = Path(path)

    def describe(self):
        return {"protection": "none", "providers": [], "fingerprint_scheme": "sha256-8"}

    def fingerprint(self, provider):
        raise KeyError(provider)


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
