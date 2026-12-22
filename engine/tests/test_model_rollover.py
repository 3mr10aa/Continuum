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
from unittest import mock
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


class _Harness(unittest.TestCase):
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



class RolloverTests(_Harness):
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
        # Every provider, including the keyless ones: nothing can answer this message. Enough
        # models are listed that the ceiling, not the catalogue, is what stops the roll - a
        # ceiling that never binds proves nothing.
        self.app.catalog["alpha"]["live_models"].extend(f"a{i}" for i in range(4, 12))
        self.caller.dead_all = True
        events = self.chat()
        error = [e for e in events if e.get("event") == "error"][-1]
        self.assertEqual(error.get("code"), "provider_error", error)
        attempts = self.rows_of("model_attempt")
        self.assertEqual(len(attempts), ROLLOVER_ATTEMPTS, attempts)
        capped = self.rows_of("model_rollover_capped")
        self.assertTrue(capped, "the ceiling was not logged")
        self.assertEqual(capped[-1]["reason"], "attempts", capped)


class _LocalRuntime:
    """A local runtime that is ready and whose model does not answer.

    Standing it up is the point: an ordering verified by reading the code is exactly the claim
    Amr rejected. This one says its files are on the machine and hands back an address, and the
    caller fails its calls like any other model that does not answer.
    """

    model_id = "qwen3-0.6b-q4_k_m"
    context = 4096

    def __init__(self):
        self.started = 0

    def artifacts_ready(self):
        return True

    def ensure(self):
        self.started += 1
        return {"state": "ready", "base_url": "http://127.0.0.1:9/local"}

    def touch(self):
        pass

    def stop(self):
        pass

    def status(self):
        return {"state": "ready", "base_url": "http://127.0.0.1:9/local"}


class LocalFirstTests(_Harness):
    """Which model the roll reaches first, with a real local runtime in the app."""

    def setUp(self):
        super().setUp()
        from continuum_mcp.config import settings
        self.settings = settings
        self._saved_local_first = settings.rollover_local_first
        self.addCleanup(setattr, settings, "rollover_local_first", self._saved_local_first)
        self.local = _LocalRuntime()
        self.app.local_runtime = self.local
        # The local model is dead too, so the roll has to move on from it.
        self.caller.dead = {"alpha", "continuum-local"}

    def test_local_first_the_first_attempt_is_the_machine_and_the_next_is_a_provider(self):
        self.settings.rollover_local_first = True
        events = self.chat()
        done = [e for e in events if e.get("event") == "done"][-1]
        self.assertIn("answer from b1", done.get("text") or "", done)
        tried = self.caller.seen
        # The machine first, and a provider straight after it: the roll does not sit on the
        # local model's other ids, because it has only one.
        self.assertEqual(tried[0][0], "continuum-local", tried)
        self.assertEqual(tried[1][0], "alpha", tried)
        self.assertEqual(tried[2][0], "beta", tried)

    def test_with_the_switch_off_and_a_network_the_provider_answers_first_and_local_is_last(self):
        """His rule, one half: with a network, the switch decides, and off means providers first."""
        self.settings.rollover_local_first = False
        self.caller.dead = {"alpha"}
        with mock.patch("continuum_mcp.netcheck.online", lambda *a, **k: True):
            events = self.chat()
        done = [e for e in events if e.get("event") == "done"][-1]
        self.assertIn("answer from b1", done.get("text") or "", done)
        tried = self.caller.seen
        self.assertEqual(tried[0][0], "alpha", tried)
        self.assertEqual(tried[1][0], "beta", tried)
        self.assertNotIn("continuum-local", [t[0] for t in tried], tried)

    def test_with_no_network_the_local_model_answers_first_whatever_the_switch_says(self):
        """His rule, the other half (23 Dec): "النت فاصل → المحلي يتولى".

        The switch says "do not spend a provider's quota"; a machine with no network cannot
        reach a provider at all, so the switch has nothing to protect and the local model is
        the first move rather than the thing reached after a ConnectError. A picture is the
        one exception, because the local model reads text only.
        """
        self.settings.rollover_local_first = False
        self.caller.dead = set()
        with mock.patch("continuum_mcp.netcheck.online", lambda *a, **k: False):
            events = self.chat()
        done = [e for e in events if e.get("event") == "done"][-1]
        self.assertEqual(done.get("provider"), "continuum-local", done)
        # The local model was the only one asked: no provider was tried, and nothing was waited
        # on. The call goes through the same caller as any model, so it is in `seen` - what
        # must not be there is a provider.
        self.assertEqual({provider for provider, _ in self.caller.seen}, {"continuum-local"},
                         self.caller.seen)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
