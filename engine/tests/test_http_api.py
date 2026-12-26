"""The /v1 surface: loopback only, bearer token, session.json, no key ever leaves the store."""
import json, sys, tempfile, threading, time, unittest
import http.client
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from continuum_mcp.security import RunLog, PermissionGate, PermissionDenied
from continuum_mcp.security.keystore import ProviderKeyStore
from continuum_mcp.orchestration import Panel
from continuum_mcp.http_api import ApiApp, ApiServer

PROVIDERS = Path(__file__).resolve().parents[1] / "continuum_mcp" / "data" / "providers.json"

class FakeCaller:
    def __init__(self): self.seen = []
    def call(self, *, provider, base_url, model, messages, purpose="", keyless=False, api_key=None, max_tokens=None):
        self.seen.append({"provider": provider, "model": model, "messages": messages})
        prompt = messages[-1].get("content") if messages else ""
        text = f"answer from {model}"
        # The judge's contract is enforced now: a reply that is not the JSON verdict is asked
        # again and then reported as a judge failure, so a stand-in that only ever answers prose
        # would leave every run without a verdict. It answers in labels, as the real one must.
        if isinstance(prompt, str) and "Decide which one wins" in prompt:
            labels = [line[4:].strip() for line in prompt.splitlines() if line.startswith("### ")]
            text = json.dumps({"winner": labels[0] if labels else "", "reasons": "stand-in verdict",
                               "ranking": labels})
        return {"provider": provider, "model": model, "status": 200, "text": text,
                "usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7}}

class FakeClarifier:
    def check(self, operation, facts): return ["which points?", "which level?"]

# A judge that is not one of the models a test puts in the round: the engine refuses a
# judge that is also competing, and it refuses a round with no judge outside the pick.
JUDGE_OUTSIDE = {"name": "judge/j", "provider": "j", "base_url": "http://x", "model": "j"}


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.log = RunLog(root / "runlog")
        self.gate = PermissionGate(root / "grants.json", runlog=self.log)
        self.keys = ProviderKeyStore(root / "keys", allow_plaintext=True)
        self.caller = FakeCaller()
        self.panel = Panel(self.caller, self.log, root / "runs", self.gate)
        self.app = ApiApp(providers_path=PROVIDERS, key_store=self.keys, run_log=self.log,
                          permissions=self.gate, panel=self.panel, model_caller=self.caller,
                          clarifier=FakeClarifier())
        self.server = ApiServer(self.app, session_path=root / "session.json")
        self.info = self.server.start()
        self.token = self.info["token"]

    def tearDown(self):
        self.server.stop(); self.tmp.cleanup()

    def req(self, method, path, body=None, token=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=10)
        headers = {"Authorization": f"Bearer {token if token is not None else self.token}",
                   "Content-Type": "application/json"}
        if host: headers["Host"] = host
        conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
        r = conn.getresponse(); raw = r.read().decode()
        conn.close()
        return r.status, raw

    def test_session_file_and_no_token_no_entry(self):
        session = json.loads((Path(self.tmp.name) / "session.json").read_text())
        for field in ("port", "pid", "version", "token", "endpoint", "created_at"):
            self.assertIn(field, session)
        self.assertEqual(session["port"], self.info["port"])
        code, _ = self.req("GET", "/v1/health", token="wrong")
        self.assertEqual(code, 401)
        code, _ = self.req("GET", "/v1/health", host="evil.example.com")
        self.assertEqual(code, 403)
        code, raw = self.req("GET", "/v1/health")
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(raw)["ok"])

    def test_providers_lists_catalogue_with_state_and_callable(self):
        code, raw = self.req("GET", "/v1/providers")
        payload = json.loads(raw)
        self.assertEqual(code, 200)
        # The shipped catalogue is the rev 10 pack: 446 rows in four states. The number of rows is
        # not the number of providers that work, which is what callable_now is for, and it is 0.
        self.assertEqual(len(payload["providers"]), 446)
        self.assertEqual(payload["callable_now"], 0)
        states = {p["state"] for p in payload["providers"]}
        self.assertEqual(states, {"verified", "one_step_short", "homepage_only", "no_link"})

    def test_key_is_write_only_and_fingerprint_only(self):
        secret = "gsk_test_key_do_not_leak_123456"
        code, raw = self.req("POST", "/v1/providers/groq/key", {"api_key": secret})
        payload = json.loads(raw)
        self.assertEqual(code, 200)
        self.assertNotIn(secret, raw)
        self.assertEqual(len(payload["fingerprint"]), 8)
        code, raw = self.req("GET", "/v1/providers")
        self.assertNotIn(secret, raw)
        groq = next(p for p in json.loads(raw)["providers"] if p["id"] == "groq")
        self.assertTrue(groq["has_key"])
        self.assertTrue(groq["configured"])   # configured for calls, not yet proven by a call
        self.assertFalse(groq["callable"])
        log_text = json.dumps(self.log.read(limit=10000))
        self.assertNotIn(secret, log_text)

    def test_run_approve_cycle_through_http(self):
        models = [{"name": n, "provider": "p", "base_url": "http://x", "model": f"m-{n}"} for n in ("a", "b", "c")]
        # A panel run is automation and needs the grant; the arena runs by default (his decision,
        # and Panel.run records the skip). Both halves are asserted so neither can drift.
        code, raw = self.req("POST", "/v1/runs", {"request": "draw a wall", "models": models})
        self.assertEqual(code, 403)
        self.assertEqual(json.loads(raw)["error"]["code"], "permission_denied")
        code, raw = self.req("POST", "/v1/runs", {"request": "draw a wall", "models": models,
                                                  "arena": True, "judge_spec": JUDGE_OUTSIDE})
        payload = json.loads(raw)
        self.assertEqual(code, 200, raw[:400])
        run = payload["run"]
        self.assertEqual(run["status"], "awaiting_approval")
        self.assertIsNone(run["arena"]["executed"])
        self.assertTrue(all(m["started_at"] and m["finished_at"] and m["artifact_path"] == "" for m in run["models"]))
        # The press is the approval: no setting, and it executes once.
        code, raw = self.req("POST", f"/v1/runs/{run['run_id']}/approve", {})
        self.assertEqual(code, 200, raw)
        self.assertEqual(json.loads(raw)["run"]["status"], "executed")
        code, raw = self.req("POST", f"/v1/runs/{run['run_id']}/approve", {})
        self.assertEqual(code, 409, raw)
        code, raw = self.req("GET", f"/v1/runs/{run['run_id']}")
        self.assertEqual(json.loads(raw)["run"]["decision"], f"executed {run['arena']['judge']['winner']}")
        code, raw = self.req("GET", "/v1/log")
        rows = [json.loads(line) for line in raw.strip().splitlines()]
        self.assertTrue(any(r.get("event") == "permission_denied" for r in rows))
        self.assertTrue(any(r.get("event") == "run_approval_recorded" for r in rows))
        self.assertTrue(any(r.get("event") == "run_approved" for r in rows))

    def test_bad_panel_size_and_unknown_run(self):
        # The rule changed by decision, in e450536 "Arena: accept four models, not only
        # three or five": the arena takes one to ten models now (arena.py:149), so the
        # two-model body this test used to refuse is legal and the refusal lives at the
        # edges. The second half of the test - an unknown run is a 404 - is unchanged.
        self.gate.grant("automation.model_call", user_words="automatic")
        two = [{"name": n, "provider": "p", "base_url": "http://x", "model": n} for n in ("a", "b")]
        code, raw = self.req("POST", "/v1/runs", {"request": "x", "models": two, "arena": True})
        self.assertNotEqual((code, json.loads(raw).get("error", {}).get("code")), (400, "bad_panel_size"),
                            "two models are legal since e450536")
        eleven = [{"name": f"m{i}", "provider": "p", "base_url": "http://x", "model": f"m{i}"}
                  for i in range(11)]
        code, raw = self.req("POST", "/v1/runs", {"request": "x", "models": eleven, "arena": True})
        self.assertEqual((code, json.loads(raw)["error"]["code"]), (400, "bad_panel_size"))
        code, raw = self.req("GET", "/v1/runs/nope")
        self.assertEqual((code, json.loads(raw)["error"]["code"]), (404, "not_found"))

    def test_eight_models_through_the_http_surface(self):
        """The count Amr asked for, over the endpoint the shell actually calls.

        Eight models used to be refused before any call was made; the proof here is the
        response itself - eight result rows, seventeen calls, and a label map with eight
        answers, which is the number the judge reads.
        """
        self.gate.grant("automation.model_call", user_words="automatic")
        models = [{"name": f"m{i}", "provider": "p", "base_url": "http://x", "model": f"m{i}"}
                  for i in range(1, 9)]
        code, raw = self.req("POST", "/v1/runs", {"request": "draw a wall", "models": models,
                                                  "arena": True, "judge_spec": JUDGE_OUTSIDE})
        payload = json.loads(raw)
        self.assertEqual(code, 200, raw[:400])
        run = payload["run"]
        self.assertEqual(len(run["models"]), 8)
        self.assertEqual(run["arena"]["calls"], 17)
        self.assertEqual(len(run["arena"]["label_maps"]["answers"]), 8)
        self.assertEqual(len(run["table"]), 8)
        self.assertEqual(run["status"], "awaiting_approval")

    def test_a_panel_of_one_or_nine_is_refused_over_http(self):
        """The surface the shell calls: eight is the ceiling and one is not a comparison."""
        self.gate.grant("automation.model_call", user_words="automatic")
        for count in (1, 9):
            models = [{"name": f"m{i}", "provider": "p", "base_url": "http://x", "model": f"m{i}"}
                      for i in range(count)]
            code, raw = self.req("POST", "/v1/runs", {"request": "x", "models": models, "arena": True})
            self.assertEqual((code, json.loads(raw)["error"]["code"]), (400, "bad_panel_size"),
                             f"{count} models must be refused with bad_panel_size")
            self.assertIn("between 2 and 8 models", json.loads(raw)["error"]["message"])

    def test_a_round_with_no_judge_outside_the_pick_is_refused(self):
        """Three models and no judge named: the engine used to let the strongest
        contestant judge its own answer. It refuses instead, and says what to do."""
        self.gate.grant("automation.model_call", user_words="automatic")
        models = [{"name": f"m{i}", "provider": "p", "base_url": "http://x", "model": f"m{i}"}
                  for i in range(3)]
        code, raw = self.req("POST", "/v1/runs", {"request": "x", "models": models, "arena": True})
        payload = json.loads(raw)
        self.assertEqual((code, payload["error"]["code"]), (400, "no_judge_outside"), raw[:400])
        self.assertIn("outside the pick", payload["error"]["message"])

    def test_a_named_judge_that_leaves_one_contestant_says_which_way_out(self):
        """Two picked and one of them named as judge: the size rule alone would say
        "between 2 and 8 models", which names neither the cause nor the way out."""
        self.gate.grant("automation.model_call", user_words="automatic")
        models = [{"name": f"m{i}", "provider": "p", "base_url": "http://x", "model": f"m{i}"}
                  for i in range(2)]
        code, raw = self.req("POST", "/v1/runs", {"request": "x", "models": models,
                                                  "arena": True, "judge": "m1"})
        payload = json.loads(raw)
        self.assertEqual((code, payload["error"]["code"]), (400, "judge_leaves_too_few"), raw[:400])
        self.assertIn("outside the pick", payload["error"]["message"])
        self.assertNotIn("between 2 and 8", payload["error"]["message"])

    def test_chat_streams_sse_events(self):
        self.gate.grant("automation.model_call", user_words="automatic")
        code, raw = self.req("POST", "/v1/chat", {"session_id": "s1", "message": "hi",
                                                  "model": {"provider": "p", "base_url": "http://x", "model": "m"}})
        self.assertEqual(code, 200)
        # The event name travels inside the data payload, the shape the shell parses.
        self.assertIn('"event": "delta"', raw)
        self.assertIn('"event": "done"', raw)

if __name__ == "__main__":
    unittest.main()


class BodyCapTests(ApiTests):
    def test_bad_panel_size_and_unknown_run(self):
        self.skipTest("covered by ApiTests; this class only adds the body-cap cases")

    def test_a_body_over_the_cap_is_refused_before_it_is_read(self):
        """The read used to take whatever Content-Length said, with no ceiling.

        The request carries a Content-Length over MAX_BODY_BYTES and no body: if the
        engine reads first and checks later, this call would block until the timeout.
        A 413 that comes back at once is the proof the read never happened.
        """
        import continuum_mcp.http_api as api

        conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=5)
        conn.putrequest("POST", "/v1/chat")
        conn.putheader("Authorization", f"Bearer {self.token}")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", str(api.MAX_BODY_BYTES + 1))
        conn.endheaders()
        started = time.time()
        r = conn.getresponse()
        body = json.loads(r.read().decode())
        conn.close()
        self.assertEqual(r.status, 413)
        self.assertEqual(body["error"]["code"], "request_too_large")
        # An upper bound on the 413 path, not a speed measurement: a body over the cap must be
        # refused without the server reading it, so the answer comes back promptly. A failure
        # here asks whether the server read the body or the machine was slow, in that order.
        self.assertLess(time.time() - started, 2.0)

    def test_a_body_under_the_cap_still_goes_through(self):
        code, raw = self.req("POST", "/v1/chat", {"message": "ping"})
        self.assertEqual(code, 200)
