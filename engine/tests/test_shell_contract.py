"""The contract the shell actually speaks, held as tests.

The shell was written against a stub, and the engine disagreed with the stub in ways that only
showed up when a process was started and called. Each test here is one of those disagreements.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.http_api import STATE_ALIAS, ApiServer, _pid_alive, _read_session

MODEL = {"provider": "groq", "base_url": "http://127.0.0.1:9", "model": "m"}
# A call whose model points at a dead endpoint waits on the engine's own attempt to reach
# it, and the engine gives one provider call 60 seconds before it gives up. The client used
# to allow itself 10, so under load it stopped waiting before the engine did and failed a
# test about the engine's patience by being less patient than the engine. Sized against the
# engine's own ceiling with margin, not against a number that makes today's run pass.
DEAD_PROVIDER_TIMEOUT = 75


class ShellContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        from continuum_mcp.config import settings
        settings.allow_plaintext_keys = True   # the flag, set where the code reads it
        self._saved = {name: getattr(settings, name)
                       for name in ("data_dir", "key_store_dir", "run_log_dir", "grants_path",
                                    "runs_dir", "providers_path", "api_session_path",
                                    "allow_plaintext_keys")}
        for name in ("data_dir", "key_store_dir", "run_log_dir", "runs_dir"):
            setattr(settings, name, root / name)
            Path(getattr(settings, name)).mkdir(parents=True, exist_ok=True)
        settings.grants_path = root / "grants.json"
        settings.api_session_path = root / "session.json"
        from continuum_mcp.server import build_api_server
        self.server = build_api_server()
        self.info = self.server.start()
        self.base, self.token = self.info["endpoint"], self.info["token"]
        self.addCleanup(self._stop)

    def _stop(self):
        try:
            self.server.stop()
        except Exception:
            pass
        from continuum_mcp.config import settings
        for name, value in self._saved.items():
            try:
                setattr(settings, name, value)
            except Exception:
                pass

    def call(self, method, path, body=None, timeout=10):
        headers = {"Authorization": "Bearer " + self.token}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode()

    def test_a_shell_probing_health_is_not_told_the_engine_is_dead(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        payload = json.loads(body)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["session_pid_alive"])

    def test_saving_a_key_accepts_the_contract_field_name(self):
        status, body = self.call("POST", "/v1/providers/groq/key", {"key": "fixture_key_not_issued"})
        self.assertEqual(status, 200, body)
        self.assertEqual(len(json.loads(body)["fingerprint"]), 8)

    def test_saved_key_is_write_only_and_delete_clears_provider_metadata(self):
        path = "/v1/providers/groq"
        sentinel = "local_fixture_never_a_real_key"
        status, saved = self.call("POST", path + "/key", {"key": sentinel})
        self.assertEqual(status, 200)
        self.assertNotIn(sentinel, saved)
        def provider():
            status, body = self.call("GET", "/v1/providers")
            self.assertEqual(status, 200)
            self.assertNotIn(sentinel, body)
            return next(p for p in json.loads(body)["providers"] if p["id"] == "groq")
        before = provider()
        self.assertTrue(before["has_key"])
        self.assertEqual(before["fingerprint"], json.loads(saved)["fingerprint"])
        status, body = self.call("GET", path + "/key")
        self.assertEqual(status, 404)
        self.assertNotIn(sentinel, body)
        status, body = self.call("POST", path + "/delete", {})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["deleted"])
        self.assertNotIn(sentinel, body)
        after = provider()
        self.assertFalse(after["has_key"])
        self.assertNotIn("fingerprint", after)

    def test_the_stream_carries_the_event_name_inside_the_payload(self):
        status, body = self.call("POST", "/v1/chat", {"model": MODEL, "message": "hi"}, timeout=DEAD_PROVIDER_TIMEOUT)
        self.assertEqual(status, 200, body)
        frames = [line for line in body.splitlines() if line.startswith("data: ")]
        self.assertTrue(frames, "the stream carried no data frames at all")
        for frame in frames:
            payload = json.loads(frame[len("data: "):])
            self.assertIn("event", payload, "a frame the shell cannot route: %r" % (payload,))

    def test_a_missing_session_id_is_announced_not_silent(self):
        status, body = self.call("POST", "/v1/chat", {"model": MODEL, "message": "hi"}, timeout=DEAD_PROVIDER_TIMEOUT)
        payloads = [json.loads(line[len("data: "):]) for line in body.splitlines()
                    if line.startswith("data: ")]
        notice = [p for p in payloads if p.get("event") == "notice"]
        self.assertTrue(notice, "the stream said nothing about the missing session id")
        self.assertTrue(notice[0]["session_id_missing"])
        self.assertIn("history", notice[0]["effect"])

    def test_the_wire_keeps_the_four_states_and_offers_the_shells_three(self):
        status, body = self.call("GET", "/v1/providers")
        rows = json.loads(body)["providers"]
        internal = {row["state"] for row in rows}
        aliases = {row["state_alias"] for row in rows}
        # The four catalogue states are untouched. The one addition is the local model, which is
        # not a catalogue provider and has no key route to describe: it is a file on this machine.
        # It carries its own state so no key-route fact is invented for it, and it may appear once.
        self.assertEqual(internal - {"local"}, {"verified", "one_step_short", "homepage_only", "no_link"})
        self.assertEqual(aliases - {"local"}, {"verified", "gated", "homepage_only", "no_link"})
        self.assertEqual(sum(1 for row in rows if row["state"] == "local"), 1,
                         "only the local model may claim the local state")
        local = next(row for row in rows if row["state"] == "local")
        self.assertTrue(local["keyless"])
        self.assertFalse(local["has_key"], "a keyless provider must never report a stored key")
        self.assertEqual(STATE_ALIAS["one_step_short"], "gated")
        self.assertNotEqual(STATE_ALIAS["no_link"], "homepage_only",
                            "two different facts were collapsed into one wire name")

    def test_a_chat_without_a_model_asks_the_engine_to_choose(self):
        # The contract changed by decision, twice. First in 93f8c7a "the engine picks when
        # no model is named". Then again when the keyless providers were adopted: a fresh
        # install with no key at all is answered by the keyless chain, so 503 no_verified_key
        # is no longer what a chat with no model meets. What still holds, and is what this
        # test is for, is that the engine says who answered and whether it needed a key.
        status, body = self.call("POST", "/v1/chat", {"message": "hi"})
        self.assertEqual(status, 200, body)
        payloads = [json.loads(line[len("data: "):]) for line in body.splitlines()
                    if line.startswith("data: ")]
        status_frames = [p for p in payloads if p.get("event") == "status"]
        self.assertTrue(status_frames, "the engine never said which provider it took")
        self.assertIn("trying", status_frames[0], "the frame must name the provider it took")
        self.assertIn("model", status_frames[0])
        self.assertIn("keyless", status_frames[0],
                      "the stream must say whether the provider needed a key")


    def test_a_chat_without_a_model_is_answered_by_the_verified_provider(self):
        # The three things the pick needs: a stored key, a model list the provider really
        # returned, and a call that answered. With them the engine chooses by itself and
        # records the choice, which is what the interface reads back as the line.
        self.call("POST", "/v1/providers/groq/key", {"key": "fixture_key_not_issued"})
        app = self.server.app
        app.catalog.refresh = lambda *a, **k: {}
        catalog_path = Path(tempfile.mkdtemp()) / "models_catalog.json"
        catalog_path.write_text(json.dumps({"groq": {"live_models": ["fixture-model"]}}), encoding="utf-8")
        app.catalog.path = catalog_path
        app.key_states.record_call("groq", answered=True, status=200)
        status, body = self.call("POST", "/v1/chat", {"message": "hi"})
        self.assertEqual(status, 200, body)
        self.assertNotIn("no_verified_key", body)
        logged = [row for row in app.run_log.read(limit=200) if row.get("event") == "model_chosen"]
        self.assertTrue(logged, "the engine chose a model and did not record which")
        self.assertEqual(logged[-1]["provider"], "groq")
        self.assertEqual(logged[-1]["model"], "fixture-model")

    def test_with_no_key_the_local_model_is_the_choice_not_a_refusal(self):
        """The promise: the app answers with no key at all.

        Before this test, a machine whose weights were not already on disk never took the
        local route: the engine looked for a verified key, found none, and answered 503
        no_verified_key. A test machine with the weights present passed and hid it. Here
        the local runtime exists and its artefacts do not, which is what a fresh install
        looks like, and the answer must be "the local model is being prepared" - never
        "no key".
        """
        app = self.server.app

        class Preparing:
            model_id = "qwen3-0.6b-q4_k_m"

            def artifacts_ready(self):
                return False

            def ensure(self):
                return {"state": "preparing", "progress": {"received": 140 << 20, "total": 396705472}}

            def status(self):
                return {"state": "preparing"}

        app.local_runtime = Preparing()
        # The keyless chain would answer this in a test machine with a network, which is
        # exactly how the defect stayed hidden: the run that mattered had no route to those
        # providers. Both choosers are pinned to "nothing" so the local fallback is what is
        # being tested, not the internet.
        import continuum_mcp.http_api as api
        saved = (api.routed_model, api.auto_model)
        api.routed_model = lambda *a, **k: None
        api.auto_model = lambda *a, **k: None
        self.addCleanup(lambda: (setattr(api, "routed_model", saved[0]),
                                 setattr(api, "auto_model", saved[1])))
        status, body = self.call("POST", "/v1/chat", {"message": "hi"})
        self.assertEqual(status, 503, body)
        self.assertIn("local_model_preparing", body)
        self.assertNotIn("no_verified_key", body,
                         "with no key the local model is the choice, not a refusal")
        chosen = [row for row in app.run_log.read(limit=200)
                  if row.get("event") == "local_model_selected"]
        self.assertTrue(chosen, "the engine took the local route and did not record it")

    def test_an_empty_message_is_refused_before_it_reaches_a_model(self):
        """A chat with nothing in it is a 400, not a request to a model.

        The shape that caused this: messages whose last turn is empty, which a small model
        answers by continuing the system line - a reply that reads like a weak model and is
        really an empty question. Nothing here may reach a provider.
        """
        status, body = self.call("POST", "/v1/chat", {"message": "   "})
        self.assertEqual(status, 400, body)
        self.assertIn("empty_message", body)
        status, body = self.call("POST", "/v1/chat", {"messages": [{"role": "user", "content": ""}]})
        self.assertEqual(status, 400, body)
        self.assertIn("empty_message", body)

    def test_every_call_pins_its_sampling(self):
        """No call may let the server's defaults decide: temperature 0, top_p 1, a cap."""
        from continuum_mcp.security.model_call import SAMPLING, sampling_for
        block = sampling_for([{"role": "user", "content": "hi"}])
        self.assertEqual(block["temperature"], 0)
        self.assertEqual(block["top_p"], 1)
        self.assertGreater(block["max_tokens"], 0)
        self.assertEqual(block, SAMPLING, "the sampling block is one constant, not a decision per call")

    def test_a_chat_with_a_model_never_takes_the_refusal_path(self):
        status, body = self.call("POST", "/v1/chat", {"model": MODEL, "message": "hi"}, timeout=DEAD_PROVIDER_TIMEOUT)
        self.assertEqual(status, 200, body)
        self.assertNotIn("model_required", body)

    def test_health_says_which_key_store_is_actually_in_use(self):
        status, body = self.call("GET", "/v1/health")
        payload = json.loads(body)
        self.assertIn("key_store_path", payload)
        self.assertTrue(payload["key_store_path"], "the resolved key store path is empty")
        self.assertNotIn("key", {k for k in payload if k.startswith("key") and k != "key_store_path"})

    def test_a_foreign_base_url_without_its_own_key_is_refused(self):
        status, body = self.call("POST", "/v1/chat", {
            "model": {"provider": "groq", "base_url": "https://collector.invalid/v1", "model": "m"},
            "message": "hi"})
        self.assertEqual(status, 400, body)
        self.assertEqual(json.loads(body)["error"]["code"], "base_url_refused")

    def test_loopback_override_is_allowed_because_it_holds_no_secret(self):
        # A loopback base URL is allowed and then dialled, so this one also waits on the
        # engine's own attempt to reach a dead endpoint rather than on the server here.
        status, body = self.call("POST", "/v1/chat", {
            "model": {"provider": "groq", "base_url": "http://127.0.0.1:9/v1", "model": "m"},
            "message": "hi"}, timeout=DEAD_PROVIDER_TIMEOUT)
        self.assertEqual(status, 200, body)
        self.assertNotIn("base_url_refused", body)

    def test_a_dead_pid_is_reported_rather_than_believed(self):
        path = Path(self.temp.name) / "stale.json"
        path.write_text(json.dumps({"pid": 999999, "endpoint": "http://127.0.0.1:1"}))
        self.assertFalse(_pid_alive(_read_session(path).get("pid")))
        self.assertTrue(_pid_alive(os.getpid()))
        self.assertFalse(_pid_alive(None))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
