"""The read the intent layer did, as the stream says it happened.

A drawing question is answered by the intent layer: it runs `dwg.inspect`, hands the numbers to
the model, and the model speaks. That is the product working - the choice was taken away from a
model that gets it wrong - but the `done` event used to say nothing about it, so the stream
carried an answer with no evidence of where it came from. Run 50910334085 failed the chain proof
on exactly that: `tool_calls=0`, `model_call none in this stream`, and an answer that was the
reader's own numbers.

What the stream must say is the truth of the route, not a claim of a model's choice: route=intent,
the tool that ran, and the tool's own result.
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PROVIDER = "groq"
ANSWER = json.dumps({"choices": [{"message": {"content": "تم"}}]}).encode()
# What dwg.inspect returns for a drawing it read: the shape the reader's own envelope has.
READ = {"ok": True, "content": json.dumps({"status": "ok", "route": "libre", "elements": 183,
                                           "geometry_count": 183})}


class FakeProvider:
    def __init__(self, body=b""):
        self.body, self.seen = body, []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                outer.seen.append(json.loads(self.rfile.read(length) or b"{}"))
                self.send_response(200)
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


class TheReadIsReportedTests(unittest.TestCase):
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
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode()

    def ask(self, fake, message):
        return self.call("POST", "/v1/chat",
                         {"model": {"provider": PROVIDER, "base_url": fake.base_url, "model": "m"},
                          "message": message, "session_id": "conv-1"})

    @staticmethod
    def events(body):
        out = []
        for line in body.splitlines():
            line = line.strip()
            if not line.startswith("data:"):
                continue
            piece = line[5:].strip()
            if not piece or piece == "[DONE]":
                continue
            try:
                out.append(json.loads(piece))
            except ValueError:
                continue
        return out

    def done(self, body):
        found = [e for e in self.events(body) if e.get("event") == "done"]
        self.assertTrue(found, f"the stream ended with no done event: {body[:400]}")
        return found[-1]

    def test_the_stream_names_the_intent_layer_and_its_tool(self):
        drawing = self.root / "plan.dwg"
        drawing.write_bytes(b"AC1015" + b"\0" * 64)
        with mock.patch("continuum_mcp.agent.chat_tools.execute_call", return_value=dict(READ)):
            with FakeProvider(body=ANSWER) as fake:
                status, body = self.ask(fake, f"افتح الملف {drawing} وقولي فيه إيه")
                asked = list(fake.seen)
        self.assertEqual(status, 200)
        done = self.done(body)
        self.assertEqual(done.get("route"), "intent",
                         "the done does not say which layer read the drawing")
        self.assertEqual(done.get("tool"), "dwg.inspect",
                         "the done does not name the tool the intent layer ran")
        self.assertEqual(done.get("intent"), "inspect")
        self.assertTrue(done.get("result"), "the done carried no result from the reader")
        self.assertIn("183", json.dumps(done.get("result"), ensure_ascii=False))
        # The model still answered, from the numbers: this is the read-then-answer path, not
        # the engine answering alone. Both facts have to be in the stream at once.
        self.assertTrue(asked, "the model was never asked, so this is not the path under test")

    def test_a_turn_the_intent_layer_did_not_read_says_nothing_about_a_route(self):
        with FakeProvider(body=ANSWER) as fake:
            status, body = self.ask(fake, "إزيك يا باشا")
        self.assertEqual(status, 200)
        done = self.done(body)
        self.assertIsNone(done.get("route"),
                          "a plain turn claims a route the intent layer never took")
        self.assertIsNone(done.get("tool"))


if __name__ == "__main__":
    unittest.main()
