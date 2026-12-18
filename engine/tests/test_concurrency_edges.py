"""Two callers at the same moment: one action, one session, one winner.

The review asked for concurrency tests on claim_once/InFlight and on session.json. The ledger's
sequential behaviour is covered in test_idempotency.py; what is added here is the simultaneous
case, and the session file's refusal to be overwritten by a second live engine.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.agent.mutations import claim_once, settle_once
from continuum_mcp.security.idempotency import InFlight, Ledger


class ClaimConcurrencyTests(unittest.TestCase):
    def test_eight_threads_claiming_one_key_produce_one_claim(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "ledger.jsonl")
            args = {"path": "out.txt", "content": "hello"}
            results, errors = [], []
            barrier = threading.Barrier(8)

            def claim():
                barrier.wait()
                try:
                    results.append(claim_once("workspace_write", args, ledger=ledger))
                except InFlight as busy:
                    errors.append(busy)

            threads = [threading.Thread(target=claim) for _ in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(20)

            self.assertEqual(len(results), 1, "more than one caller was allowed to run the action")
            self.assertEqual(len(errors), 7, "a concurrent caller was not refused")

    def test_a_settled_action_replays_instead_of_running_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "ledger.jsonl")
            args = {"path": "out.txt", "content": "hello"}
            first = claim_once("workspace_write", args, ledger=ledger)
            self.assertIn("claim", first)
            settle_once(first["claim"], {"ok": True}, ledger=ledger)
            again = claim_once("workspace_write", args, ledger=ledger)
            self.assertIn("replay", again)
            self.assertEqual(again["replay"]["ok"], True)
            self.assertTrue(again["replay"]["repeated"])


class SessionFileTests(unittest.TestCase):
    def test_a_second_engine_refuses_a_live_session_file(self):
        from continuum_mcp.http_api import ApiApp, ApiServer
        from continuum_mcp.orchestration import Panel
        from continuum_mcp.security import PermissionGate, RunLog

        class Caller:
            def call(self, **kwargs):
                return {"status": 200, "text": "x", "choices": 1}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = RunLog(root / "runlog")
            gate = PermissionGate(root / "grants.json", runlog=log)
            providers = Path(__file__).resolve().parents[1] / "continuum_mcp" / "data" / "providers.json"
            app = ApiApp(providers_path=providers, key_store=_NoKeys(root / "keys"), run_log=log,
                         permissions=gate, panel=Panel(Caller(), log, root / "runs", gate),
                         model_caller=Caller())
            session = root / "session.json"
            # A session written by another process that is alive right now. This process's own
            # pid is deliberately allowed to overwrite its own session (a restart); a second
            # engine is not.
            other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
            self.addCleanup(other.kill)
            session.write_text(json.dumps({"port": 1, "pid": other.pid, "version": "x",
                                           "token": "t", "endpoint": "http://127.0.0.1:1",
                                           "created_at": "2026-12-18T20:00:00+0200"}),
                               encoding="utf-8")
            server = ApiServer(app, session_path=session)
            with self.assertRaises(RuntimeError):
                server.start()
            # And the live session was left exactly as it was.
            self.assertEqual(json.loads(session.read_text())["pid"], other.pid)


class _NoKeys:
    def __init__(self, path):
        self.dir = Path(path)

    def describe(self):
        return {"protection": "none", "providers": [], "fingerprint_scheme": "sha256-8"}


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
