"""The intent layer is wired, not merely present.

A guard test that only proved `detect` and `run` exist would have passed on every build that
lost them: the functions were in `agent/intent.py` the whole time, and `/v1/chat` called neither.
So this suite counts the calls the route makes - a spy around the real functions, a message
through the real stream - and fails when the route stops asking.

Same for the system blocks: the route may build several, the template accepts one, so
`fold_system_messages` has to be the thing standing between them. A test that only called the
function directly would not notice the route dropping it.
"""
from __future__ import annotations

import base64
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PROVIDER = "groq"
ANSWER = json.dumps({"choices": [{"message": {"content": "تم"}}]}).encode()


class FakeProvider:
    def __init__(self, status=200, body=b""):
        self.status, self.body, self.seen = status, body, []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                outer.seen.append(json.loads(self.rfile.read(length) or b"{}"))
                self.send_response(outer.status)
                self.send_header("Content-Length", str(len(outer.body)))
                self.end_headers()
                self.wfile.write(outer.body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self):
        return f"http://127.0.0.1:{self.port}/v1"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


class IntentLayerIsWiredTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        from continuum_mcp.config import settings
        self._saved = {name: getattr(settings, name)
                       for name in ("data_dir", "key_store_dir", "run_log_dir", "grants_path",
                                    "runs_dir", "providers_path", "api_session_path",
                                    "allow_plaintext_keys")}
        for name in ("data_dir", "key_store_dir", "run_log_dir", "runs_dir"):
            setattr(settings, name, self.root / name)
            Path(getattr(settings, name)).mkdir(parents=True, exist_ok=True)
        settings.grants_path = self.root / "grants.json"
        settings.api_session_path = self.root / "session.json"
        settings.allow_plaintext_keys = True
        from continuum_mcp.server import build_api_server
        self.server = build_api_server()
        info = self.server.start()
        self.base, self.token = info["endpoint"], info["token"]
        self.addCleanup(self._stop)
        self.call("POST", f"/v1/providers/{PROVIDER}/key", {"key": "fixture_key_not_issued"})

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

    def call(self, method, path, body=None):
        headers = {"Authorization": "Bearer " + self.token}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode()

    def ask(self, fake, message, session_id="conv-1", attachments=None):
        body = {"model": {"provider": PROVIDER, "base_url": fake.base_url, "model": "m"},
                "message": message}
        if session_id:
            body["session_id"] = session_id
        if attachments:
            body["attachments"] = attachments
        return self.call("POST", "/v1/chat", body)

    def drawing(self):
        fixture = Path(__file__).resolve().parent / "fixtures" / "two_walls.dxf"
        return [{"kind": "drawing", "name": "two_walls.dxf",
                 "data_b64": base64.b64encode(fixture.read_bytes()).decode()}]

    def test_the_chat_route_asks_the_intent_layer(self):
        # The spy wraps the real functions: the route has to reach them for the count to move,
        # and what it gets back is still the engine's own plan.
        from continuum_mcp.agent import intent as intent_module
        real_detect, real_run = intent_module.detect, intent_module.run
        seen = {"detect": [], "run": []}

        def counting_detect(message, **kwargs):
            seen["detect"].append(message)
            return real_detect(message, **kwargs)

        def counting_run(app, plan, **kwargs):
            seen["run"].append(plan)
            return real_run(app, plan, **kwargs)

        intent_module.detect, intent_module.run = counting_detect, counting_run
        self.addCleanup(setattr, intent_module, "detect", real_detect)
        self.addCleanup(setattr, intent_module, "run", real_run)

        with FakeProvider(body=ANSWER) as fake:
            status, raw = self.ask(fake, "ارسم موديل")
        self.assertEqual(status, 200, raw[:400])
        self.assertTrue(seen["detect"],
                        "the chat route never asked the intent layer what the words meant")
        self.assertEqual(set(seen["detect"]), {"ارسم موديل"})
        self.assertEqual(len(seen["run"]), 1,
                         "the chat route read a plan and never ran it")
        self.assertEqual(seen["run"][0]["intent"], "build")
        self.assertEqual(seen["run"][0]["kind"], "ask")

    def test_a_message_no_intent_matches_still_reaches_the_model(self):
        # The other half: the layer must not swallow ordinary conversation.
        from continuum_mcp.agent import intent as intent_module
        real_run = intent_module.run
        seen = []
        intent_module.run = lambda app, plan, **kw: (seen.append(plan), real_run(app, plan, **kw))[1]
        self.addCleanup(setattr, intent_module, "run", real_run)
        with FakeProvider(body=ANSWER) as fake:
            status, _ = self.ask(fake, "ازيك يا صاحبي، عامل ايه؟")
        self.assertEqual(status, 200)
        self.assertEqual(seen, [], "an ordinary sentence was routed into the intent layer")

    def _events(self, raw):
        return [json.loads(line[6:]) for line in raw.splitlines()
                if line.startswith("data: ") and "[DONE]" not in line]

    def test_a_question_with_a_drawing_reaches_the_model_and_moves_the_window(self):
        # "افتح الرسمة دي وقولي فيها إيه": one sentence, two halves. The window opens the drawing
        # AND the model answers about it. Answering with the screen alone is the application
        # saying "done" while the question it was asked goes unanswered.
        with FakeProvider(body=ANSWER) as fake:
            status, raw = self.ask(fake, "افتح الرسمة دي وقولي فيها إيه", attachments=self.drawing())
        self.assertEqual(status, 200, raw[:400])
        kinds = [event.get("event") for event in self._events(raw)]
        self.assertIn("ui", kinds, "the window was not told to open the drawing")
        self.assertTrue(fake.seen, "the model was never asked about the drawing the person attached")
        self.assertIn("done", kinds)

    def test_an_explicit_command_with_no_question_moves_the_window_and_stops_there(self):
        # A command is a command: nothing is being asked, so nothing is asked of a model.
        with FakeProvider(body=ANSWER) as fake:
            status, raw = self.ask(fake, "افتح الشات")
        self.assertEqual(status, 200, raw[:400])
        kinds = [event.get("event") for event in self._events(raw)]
        self.assertIn("ui", kinds, "the window was not moved")
        self.assertEqual(fake.seen, [], "a bare command was sent to a model")

    def test_a_question_without_a_command_still_reaches_the_model(self):
        with FakeProvider(body=ANSWER) as fake:
            status, _ = self.ask(fake, "الرسمة اللي بعتها فيها كام حيطة؟")
        self.assertEqual(status, 200)
        self.assertTrue(fake.seen, "a question about a drawing never reached the model")

    def test_the_route_folds_the_system_blocks_into_one(self):
        with FakeProvider(body=ANSWER) as fake:
            self.ask(fake, "سؤال أول")
            self.ask(fake, "كمّل")
            sent = fake.seen[-1]["messages"]
        systems = [m for m in sent if m.get("role") == "system"]
        self.assertEqual(len(systems), 1,
                         f"the template accepts one system message, the route sent {len(systems)}")
        content = systems[0]["content"]
        self.assertIn("CONTINUUM", content, "the folded block lost what the model is told it is")
        self.assertIn("This conversation so far", content,
                      "the folded block lost the memory of the first turn")
        self.assertEqual(sent[0]["role"], "system")
        self.assertEqual(sent[-1]["role"], "user")

    def test_fold_keeps_every_block_and_cuts_nothing(self):
        from continuum_mcp.http_api import fold_system_messages
        folded = fold_system_messages([{"role": "system", "content": "A"},
                                       {"role": "user", "content": "q"},
                                       {"role": "system", "content": "B"}])
        self.assertEqual(folded[0], {"role": "system", "content": "A\n\nB"})
        self.assertEqual(folded[1], {"role": "user", "content": "q"})
        self.assertEqual(len(folded), 2)
        # One system block, or none, comes back as it was.
        one = [{"role": "system", "content": "A"}, {"role": "user", "content": "q"}]
        self.assertEqual(fold_system_messages(one), one)
        none = [{"role": "user", "content": "q"}]
        self.assertEqual(fold_system_messages(none), none)


if __name__ == "__main__":
    unittest.main()
