"""A model that does not answer does not end the turn: the engine rolls to one that does.

Amr's rule is that the engine walks the working models by itself, and the chain it walked was
ordered by provider: every model of the first provider, then the next one. With a ceiling of four
attempts, a dead provider listing five ids took the whole roll and a second provider that would
have answered was never reached - the chain walked a dead provider to its end. These tests hold
the roll to what he asked for: one model per provider in the first round, the ceiling of six, and
a log line for every step.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.http_api import ApiApp, ApiServer, ROLLOVER_ATTEMPTS  # noqa: E402
from continuum_mcp.orchestration import Panel  # noqa: E402
from continuum_mcp.security import PermissionGate, RunLog  # noqa: E402
from continuum_mcp.security.keystore import ProviderKeyStore  # noqa: E402
from continuum_mcp.security.model_call import ModelCallError  # noqa: E402


class _Caller:
    """A provider layer where the named providers fail and the rest answer."""

    def __init__(self, dead: set[str], dead_all: bool = False):
        self.dead = dead
        self.dead_all = dead_all
        self.seen: list[tuple[str, str]] = []

    def call(self, *, provider, base_url, model, messages, purpose="", keyless=False,
             api_key=None, max_tokens=None):
        self.seen.append((provider, model))
        if self.dead_all or provider in self.dead:
            raise ModelCallError("the provider did not answer", status=500, provider=provider, model=model)
        return {"provider": provider, "model": model, "status": 200,
                "text": f"answer from {model}", "usage": {"prompt_tokens": 3, "completion_tokens": 4,
                                                          "total_tokens": 7}}


class _Clarifier:
    def check(self, operation, facts):
        return []


def _providers(path: Path, rows: list[tuple[str, list[str]]]) -> Path:
    data = {"verified_key_link": [
        {"id": pid, "display_name": pid, "api_base": f"http://127.0.0.1:9/{pid}",
         "capability_facts": {"openai_compatible": "yes"}} for pid, _ in rows]}
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


class RolloverTests(unittest.TestCase):
    rows = [("alpha", ["a1", "a2", "a3"]), ("beta", ["b1"])]
    dead = {"alpha"}

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.log = RunLog(root / "runlog")
        self.gate = PermissionGate(root / "grants.json", runlog=self.log)
        self.gate.grant("automation.model_call", user_words="automatic")
        self.keys = ProviderKeyStore(root / "keys", allow_plaintext=True)
        for pid, models in self.rows:
            self.keys.save(pid, f"key_{pid}")
        self.caller = _Caller(self.dead)
        app = ApiApp(providers_path=_providers(root / "providers.json", self.rows),
                     key_store=self.keys, run_log=self.log, permissions=self.gate,
                     panel=Panel(self.caller, self.log, root / "runs", self.gate),
                     model_caller=self.caller, clarifier=_Clarifier())
        self.app = app
        app.catalog = app.catalog or {}
        for pid, models in self.rows:
            # A key that has answered: the only evidence the engine accepts for spending it.
            app.key_states.record_call(pid, answered=True, status=200)
            app.catalog[pid] = {"live_models": list(models)}
        self.server = ApiServer(app, session_path=root / "session.json")
        self.info = self.server.start()
        self.addCleanup(self.server.stop)

    def chat(self) -> list[dict]:
        body = json.dumps({"message": "إيه الكمرات اللي في الملف ده؟"}).encode()
        request = urllib.request.Request(self.info["endpoint"] + "/v1/chat", data=body,
                                         headers={"Authorization": "Bearer " + self.info["token"],
                                                  "Content-Type": "application/json"},
                                         method="POST")
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read().decode()
        return [json.loads(line[6:]) for line in raw.splitlines()
                if line.startswith("data: ") and "[DONE]" not in line]

    def rows_of(self, event: str) -> list[dict]:
        return [r for r in self.log.read(limit=2000) if r.get("event") == event]

    def test_a_dead_provider_does_not_use_up_the_roll_and_the_live_one_answers(self):
        events = self.chat()
        done = [e for e in events if e.get("event") == "done"][-1]
        self.assertIn("answer from b1", done.get("text") or "", done)
        # One model from the dead provider, then straight to the live one: the second round of
        # the dead provider was never reached, which is the defect this replaces.
        tried = self.caller.seen
        self.assertEqual(tried[0][0], "alpha", tried)
        self.assertEqual(tried[1], ("beta", "b1"), tried)
        self.assertLessEqual(len([t for t in tried if t[0] == "alpha"]), 2, tried)
        fallbacks = self.rows_of("model_fallback")
        self.assertTrue(fallbacks, "the roll was not logged")
        self.assertEqual(fallbacks[-1]["to"], "b1", fallbacks)
        self.assertIn("attempt", fallbacks[-1], fallbacks)

    def test_the_roll_stops_at_the_attempt_ceiling_and_says_so(self):
        # Every provider, including the keyless ones: nothing can answer this message.
        self.caller.dead_all = True
        events = self.chat()
        error = [e for e in events if e.get("event") == "error"][-1]
        self.assertEqual(error.get("code"), "provider_error", error)
        attempts = self.rows_of("model_attempt")
        self.assertEqual(len(attempts), ROLLOVER_ATTEMPTS, attempts)
        capped = self.rows_of("model_rollover_capped")
        self.assertTrue(capped, "the ceiling was not logged")
        self.assertEqual(capped[-1]["reason"], "attempts", capped)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
