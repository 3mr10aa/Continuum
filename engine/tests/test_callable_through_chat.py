"""`callable` proved through the chat route, which is where the literal 200 was written.

The earlier guard was tested where it could not fail: it called record_call(200) itself and then
checked the row. The defect lived one layer up, in the chat path, which recorded a literal 200
whatever the provider answered. These tests drive a real request through the real route to a fake
provider, so the literal cannot come back unnoticed.
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PROVIDER = "groq"


class FakeProvider:
    """A local server that answers with whatever the test asks for."""

    def __init__(self, status=200, body=b"", headers=None):
        self.status, self.body, self.headers = status, body, headers or {}
        self.seen = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                outer.seen.append(json.loads(self.rfile.read(length) or b"{}"))
                self.send_response(outer.status)
                for name, value in outer.headers.items():
                    self.send_header(name, value)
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


class CallableThroughChatTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        from continuum_mcp.config import settings
        self._saved = {name: getattr(settings, name)
                       for name in ("data_dir", "key_store_dir", "run_log_dir", "grants_path",
                                    "runs_dir", "providers_path", "api_session_path",
                                    "allow_plaintext_keys")}
        for name in ("data_dir", "key_store_dir", "run_log_dir", "runs_dir"):
            setattr(settings, name, root / name)
            Path(getattr(settings, name)).mkdir(parents=True, exist_ok=True)
        settings.grants_path = root / "grants.json"
        settings.api_session_path = root / "session.json"
        settings.allow_plaintext_keys = True
        from continuum_mcp.server import build_api_server
        self.server = build_api_server()
        info = self.server.start()
        self.base, self.token = info["endpoint"], info["token"]
        self.addCleanup(self._stop)
        # Every test here asks what one provider's answer did to that provider's state. What the
        # engine reaches for afterwards is another question, and left real the chain's last
        # resort is the machine's own model: it starts a server and answers in its own time, so
        # a test that meant to assert on a key state measured the local model's load instead, and
        # the client gave up at twenty seconds. The chain is a list of dictionaries; here it is
        # empty, so every provider in these tests answers for itself and the run is the same
        # every time.
        from unittest import mock
        self._chain = mock.patch("continuum_mcp.http_api.fallback_chain", return_value=[])
        self._chain.start()
        self.addCleanup(self._chain.stop)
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
            with urllib.request.urlopen(request, timeout=20) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode()

    def chat(self, base_url):
        return self.call("POST", "/v1/chat", {"model": {"provider": PROVIDER, "base_url": base_url,
                                                        "model": "m"}, "message": "hi"})

    def row(self):
        _status, raw = self.call("GET", "/v1/providers")
        return next(r for r in json.loads(raw)["providers"] if r["id"] == PROVIDER)

    def test_a_redirect_does_not_make_a_provider_callable(self):
        with FakeProvider(status=302, headers={"Location": "https://elsewhere.invalid/"}) as fake:
            self.chat(fake.base_url)
        row = self.row()
        self.assertFalse(row["callable"], "a 302 was recorded as a provider that answered")
        self.assertNotEqual(row["key_state"]["state"], "verified")
        self.assertEqual(row["key_state"]["last_status"], 302,
                         "the recorded status is not the response's own")

    def test_an_html_body_with_status_200_does_not_make_a_provider_callable(self):
        with FakeProvider(status=200, body=b"<html>blocked by the network</html>") as fake:
            self.chat(fake.base_url)
        row = self.row()
        self.assertFalse(row["callable"], "a block page was recorded as a provider that answered")
        self.assertNotEqual(row["key_state"]["state"], "verified")

    def test_an_empty_choices_list_does_not_make_a_provider_callable(self):
        with FakeProvider(status=200, body=json.dumps({"choices": []}).encode()) as fake:
            self.chat(fake.base_url)
        row = self.row()
        self.assertFalse(row["callable"], "an empty choices list was recorded as an answer")
        self.assertNotEqual(row["key_state"]["state"], "verified")

    def test_a_real_completion_does_make_a_provider_callable(self):
        body = json.dumps({"choices": [{"message": {"content": "answer"}}],
                           "usage": {"total_tokens": 3}}).encode()
        with FakeProvider(status=200, body=body) as fake:
            self.chat(fake.base_url)
        row = self.row()
        self.assertTrue(row["callable"], "a real completion did not make the provider callable")
        self.assertEqual(row["key_state"]["state"], "verified")

    def test_a_check_against_a_healthy_provider_does_not_downgrade_a_verified_key(self):
        body = json.dumps({"choices": [{"message": {"content": "answer"}}]}).encode()
        with FakeProvider(status=200, body=body) as fake:
            self.chat(fake.base_url)
        self.assertTrue(self.row()["callable"])
        # The prober is what the check button uses; a healthy provider must leave the row alone.
        self.server.app.prober = lambda _row: {"status": 200, "latency_ms": 5}
        status, raw = self.call("POST", f"/v1/providers/{PROVIDER}/check", {})
        self.assertEqual(status, 200, raw)
        row = self.row()
        self.assertEqual(row["key_state"]["state"], "verified",
                         "a check against a healthy provider downgraded a verified key")
        self.assertTrue(row["callable"])

    def test_a_check_on_a_key_with_no_answered_call_is_not_callable(self):
        self.server.app.prober = lambda _row: {"status": 200, "latency_ms": 5}
        self.call("POST", f"/v1/providers/{PROVIDER}/check", {})
        row = self.row()
        self.assertEqual(row["key_state"]["state"], "key_authenticated",
                         "a check was recorded as if a completion had come back")
        self.assertFalse(row["callable"], "a check made a provider callable without a completion")

    def test_a_tool_call_reply_completes_and_records_honestly(self):
        body = json.dumps({"choices": [{"message": {"content": None, "tool_calls": [
            {"id": "call_1", "type": "function",
             "function": {"name": "lookup", "arguments": "{}"}}]}}]}).encode()
        with FakeProvider(status=200, body=body) as fake:
            status, raw = self.chat(fake.base_url)
        self.assertEqual(status, 200)
        self.assertNotIn("TypeError", raw, "a null content crashed the chat route")
        row = self.row()
        self.assertEqual(row["key_state"]["state"], "verified")
        self.assertTrue(row["callable"])

    def test_an_empty_tool_call_object_is_not_an_answer(self):
        body = json.dumps({"choices": [{"message": {"content": None, "tool_calls": [{}]}}]}).encode()
        with FakeProvider(status=200, body=body) as fake:
            status, raw = self.chat(fake.base_url)
        self.assertEqual(status, 200)
        self.assertNotIn("TypeError", raw)
        row = self.row()
        self.assertFalse(row["callable"], "an empty tool-call object was read as an answer")
        self.assertNotEqual(row["key_state"]["state"], "verified")

    def test_the_run_log_and_the_key_state_agree(self):
        body = json.dumps({"choices": [{"message": {"content": "answer"}}]}).encode()
        with FakeProvider(status=200, body=body) as fake:
            self.chat(fake.base_url)
        _status, raw = self.call("GET", "/v1/log")
        rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
        calls = [r for r in rows if r.get("event") == "model_call"]
        self.assertTrue(calls)
        self.assertEqual(calls[-1]["status"], self.row()["key_state"]["last_status"],
                         "the run log and the key state disagree about the same request")

    def test_a_failure_after_a_success_downgrades_the_state(self):
        body = json.dumps({"choices": [{"message": {"content": "answer"}}]}).encode()
        with FakeProvider(status=200, body=body) as fake:
            self.chat(fake.base_url)
        self.assertTrue(self.row()["callable"])
        with FakeProvider(status=401, body=b"{}") as fake:
            self.chat(fake.base_url)
        row = self.row()
        self.assertFalse(row["callable"], "a 401 left a verified key standing")
        self.assertEqual(row["key_state"]["state"], "auth_failed")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


class SlowStreamingProvider:
    """A provider that sends its deltas slowly, so a fake chunker cannot pass the test."""

    def __init__(self, pieces=("first", " second", " third"), gap=0.6):
        self.pieces, self.gap = pieces, gap
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for piece in outer.pieces:
                    frame = {"choices": [{"delta": {"content": piece}}]}
                    self.wfile.write(("data: " + json.dumps(frame) + "\n\n").encode())
                    self.wfile.flush()
                    time.sleep(outer.gap)
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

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


class FormattingContractTests(unittest.TestCase):
    """One string, two surfaces: the MCP instructions and the chat path's system message."""

    setUp = CallableThroughChatTests.setUp
    tearDown = CallableThroughChatTests.tearDown
    _stop = CallableThroughChatTests._stop
    call = CallableThroughChatTests.call

    def test_the_same_contract_reaches_the_mcp_instructions_and_the_chat_path(self):
        from continuum_mcp.instructions import FORMATTING_CONTRACT, build_instructions
        self.assertIn(FORMATTING_CONTRACT, build_instructions(["ping", "discover"]),
                      "the instructions a model receives on connect do not carry the contract")
        body = json.dumps({"choices": [{"message": {"content": "answer"}}]}).encode()
        with FakeProvider(status=200, body=body) as fake:
            request = urllib.request.Request(
                self.base + "/v1/chat",
                data=json.dumps({"model": {"provider": PROVIDER, "base_url": fake.base_url,
                                           "model": "m"}, "message": "hi"}).encode(),
                headers={"Authorization": "Bearer " + self.token,
                         "Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(request, timeout=20) as response:
                response.read()
            sent = fake.seen[-1]["messages"]
        self.assertEqual(sent[0]["role"], "system")
        # The chat path now sends the identity block the MCP routes send, with the
        # formatting contract inside it. Before this, the chat model was told how to
        # format an answer and never what application it was answering inside.
        self.assertTrue(sent[0]["content"].startswith("CONTINUUM:"),
                        "the chat path did not send the identity block")
        self.assertIn(FORMATTING_CONTRACT, sent[0]["content"],
                      "the chat path's block lost the formatting contract")

    def test_a_callers_own_system_message_follows_ours_and_is_not_dropped(self):
        from continuum_mcp.instructions import FORMATTING_CONTRACT
        body = json.dumps({"choices": [{"message": {"content": "answer"}}]}).encode()
        theirs = {"role": "system", "content": "You are a Revit assistant."}
        with FakeProvider(status=200, body=body) as fake:
            request = urllib.request.Request(
                self.base + "/v1/chat",
                data=json.dumps({"model": {"provider": PROVIDER, "base_url": fake.base_url,
                                           "model": "m"}, "message": "hi",
                                 "messages": [theirs, {"role": "user", "content": "hi"}]}).encode(),
                headers={"Authorization": "Bearer " + self.token,
                         "Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(request, timeout=20) as response:
                response.read()
            sent = fake.seen[-1]["messages"]
        systems = [m for m in sent if m.get("role") == "system"]
        # One system message, not two, and that is deliberate: llama-server answers 500 before a
        # single token on the 4B when a second system message arrives, measured on this box
        # (617dc6c6, cdc3e308). Folding every system block into the first message is what makes
        # the 4B answer at all, so this test asks what must survive the fold - the words - not
        # how many messages they arrived in.
        self.assertEqual(len(systems), 1,
                         "the system blocks are folded into one message; a second one 500s the 4B")
        folded = systems[0]["content"]
        self.assertTrue(folded.startswith("CONTINUUM:"), "ours is not first")
        self.assertIn(FORMATTING_CONTRACT, folded, "our own contract was dropped in the fold")
        # Verbatim, not paraphrased: the exact sentence the caller wrote is inside the fold, and
        # if anything ever rewrites it this fails.
        self.assertIn("You are a Revit assistant.", folded,
                      "the caller's own system message was changed or dropped")
        self.assertEqual(theirs["content"], "You are a Revit assistant.")
        # The conversation itself is untouched: the caller's user turn is still its own message.
        self.assertEqual([m.get("role") for m in sent[1:]], ["user"], sent[1:])
        self.assertEqual(sent[1].get("content"), "hi")


class RealStreamingTests(unittest.TestCase):
    """The stream must be a stream: first words while the model is still generating."""

    setUp = CallableThroughChatTests.setUp
    tearDown = CallableThroughChatTests.tearDown
    _stop = CallableThroughChatTests._stop
    call = CallableThroughChatTests.call
    row = CallableThroughChatTests.row
    chat = CallableThroughChatTests.chat

    def test_the_first_delta_arrives_before_the_provider_sends_its_last_one(self):
        fake = SlowStreamingProvider(pieces=("first", " second", " third"), gap=0.6)
        request_body = json.dumps({"model": {"provider": PROVIDER, "base_url": fake.base_url,
                                             "model": "m"}, "message": "hi"}).encode()
        with fake:
            request = urllib.request.Request(
                self.base + "/v1/chat", data=request_body,
                headers={"Authorization": "Bearer " + self.token,
                         "Content-Type": "application/json"}, method="POST")
            started = time.time()
            first_delta = done = None
            with urllib.request.urlopen(request, timeout=30) as response:
                for raw in response:
                    line = raw.decode().strip()
                    if not line.startswith("data: "):
                        continue
                    payload = json.loads(line[len("data: "):])
                    if payload.get("event") == "delta" and first_delta is None:
                        first_delta = time.time() - started
                    if payload.get("event") == "done":
                        done = time.time() - started
                        break
        self.assertIsNotNone(first_delta, "no delta ever reached the client")
        self.assertIsNotNone(done, "the stream never finished")
        # The provider sends three pieces 0.6s apart, so a reply cut into pieces after the fact
        # would put the first delta at the end. Real streaming puts it well before that.
        self.assertLess(first_delta, done - 0.8,
                        "the first delta arrived at %.2fs and done at %.2fs: that is not streaming"
                        % (first_delta, done))
        print("\nTIME TO FIRST DELTA %.3fs | TIME TO DONE %.3fs" % (first_delta, done))
