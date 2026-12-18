"""A chat request that arrives twice is answered once.

The chat route is where a retry costs money. A dropped connection, a shell that retries on a
timeout, a person pressing send twice - all of them arrive as the same request, and every one
used to be a fresh call to the provider. The second answer was paid for and read by nobody.

The stream is stored as it is emitted, and a repeat replays those exact bytes. These tests drive
real requests through the real route to a fake provider that counts its calls, so "nothing was
spent" is the provider's own count and not a flag the engine set for itself.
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
ANSWER = json.dumps({"choices": [{"message": {"content": "answer"}}],
                     "usage": {"total_tokens": 3}}).encode()


class FakeProvider:
    """A local provider that counts the calls made to it."""

    def __init__(self, status=200, body=ANSWER, delay=0.0):
        self.status, self.body, self.delay = status, body, delay
        self.seen = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                outer.seen.append(json.loads(self.rfile.read(length) or b"{}"))
                if outer.delay:
                    time.sleep(outer.delay)
                self.send_response(outer.status)
                self.send_header("Content-Type", "application/json")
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


class ChatReplayTests(unittest.TestCase):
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
        self.call("POST", f"/v1/providers/{PROVIDER}/key", {"key": "fixture_key_not_issued"})
        # This file is about the stream store, not about the fallback chain. On a machine with a
        # route to a keyless provider the failing turn can be rescued by a fallback, and then a
        # replay is the correct answer - which made the failure test pass or fail depending on the
        # network the suite happened to run on. The chain is emptied here, so "the provider
        # failed" means the turn failed, on every machine.
        from continuum_mcp import keyless
        self._keyless = (list(keyless.CHAIN), keyless.chain_for)
        keyless.CHAIN = []
        keyless.chain_for = lambda _text: []

    def _stop(self):
        try:
            self.server.stop()
        except Exception:
            pass
        saved = getattr(self, "_keyless", None)
        if saved is not None:
            from continuum_mcp import keyless
            keyless.CHAIN, keyless.chain_for = saved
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
                return response.status, response.read().decode(), dict(response.headers)
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode(), dict(error.headers)

    def chat(self, base_url, message="hi", **extra):
        body = {"model": {"provider": PROVIDER, "base_url": base_url, "model": "m"},
                "message": message, "session_id": "s1"}
        body.update(extra)
        return self.call("POST", "/v1/chat", body)

    # -- the defect ------------------------------------------------------------------------
    def test_the_same_request_twice_calls_the_provider_once(self):
        with FakeProvider() as fake:
            first = self.chat(fake.base_url)
            second = self.chat(fake.base_url)
        self.assertEqual(first[0], 200, first[1])
        self.assertEqual(second[0], 200, second[1])
        self.assertEqual(len(fake.seen), 1,
                         f"the provider was called {len(fake.seen)} times for one request")
        self.assertEqual(second[1], first[1], "the replay is not the same stream")
        self.assertIn("X-Continuum-Replay", second[2])
        self.assertNotIn("X-Continuum-Replay", first[2])

    def test_a_different_message_is_a_different_request(self):
        with FakeProvider() as fake:
            self.chat(fake.base_url, message="one")
            self.chat(fake.base_url, message="two")
        self.assertEqual(len(fake.seen), 2, "a different question was collapsed into the first")

    def test_an_explicit_request_id_makes_a_retry_the_same_action(self):
        with FakeProvider() as fake:
            self.chat(fake.base_url, message="one", request_id="abc")
            self.chat(fake.base_url, message="one, reworded", request_id="abc")
        self.assertEqual(len(fake.seen), 1,
                         "a caller that said it was retrying was charged twice")

    def test_a_request_in_flight_is_refused_rather_than_sent_twice(self):
        with FakeProvider(delay=1.5) as fake:
            results = {}

            def post(tag):
                results[tag] = self.chat(fake.base_url)

            first = threading.Thread(target=post, args=("first",))
            first.start()
            time.sleep(0.4)
            second = threading.Thread(target=post, args=("second",))
            second.start()
            first.join(30)
            second.join(30)
        codes = sorted(result[0] for result in results.values())
        self.assertEqual(codes, [200, 409], results)
        self.assertEqual(len(fake.seen), 1, "the in-flight request was sent to the provider twice")
        refused = next(r for r in results.values() if r[0] == 409)[1]
        self.assertEqual(json.loads(refused)["error"]["code"], "in_flight")

    def test_a_call_that_failed_is_a_real_attempt_next_time(self):
        """The contract is that a failure is not stored as an answer - not what the failure says.

        An earlier version of this test asserted the word "error" in the first response, which is
        not the engine's promise: a 500 sends it down the fallback chain, and what that chain ends
        with depends on what is configured on the machine. The count of calls to the provider is
        what this test is about.
        """
        with FakeProvider(status=500, body=b'{"error": "upstream"}') as fake:
            first = self.chat(fake.base_url)
            second = self.chat(fake.base_url)
        self.assertEqual(first[0], 200, first[1])
        self.assertNotIn("X-Continuum-Replay", first[2])
        self.assertEqual(second[0], 200, second[1])
        self.assertNotIn("X-Continuum-Replay", second[2],
                         "a failure was stored and replayed as if it had answered")
        self.assertEqual(len(fake.seen), 2,
                         "a request that never answered was replayed as if it had")

    def test_a_stream_the_client_abandoned_is_replayed_not_bought_again(self):
        """The provider answered and may have billed for it; the client stopped reading."""
        store = self.server.app.streams
        body = {"model": {"provider": PROVIDER, "model": "m"}, "message": "gone", "session_id": "s9"}
        claim = store.claim(body)
        self.assertEqual(claim["state"], "new")
        store.append(claim["key"], json.dumps({"event": "delta", "text": "half an ans"}))
        store.settle(claim["key"], "aborted")
        again = store.claim(body)
        self.assertEqual(again["state"], "done")
        self.assertTrue(again["incomplete"])
        self.assertEqual(len(again["events"]), 1)


class SettleRuleTests(unittest.TestCase):
    """The decision, on its own: a stream that answered nothing is not an answer."""

    def test_a_stream_that_answered_nothing_is_deleted_so_the_retry_is_real(self):
        from continuum_mcp.http_api import stream_settle_status
        self.assertEqual(stream_settle_status(False), "error")

    def test_a_stream_whose_answer_started_arriving_is_kept(self):
        from continuum_mcp.http_api import stream_settle_status
        self.assertEqual(stream_settle_status(True), "aborted")

    def test_the_error_outcome_really_deletes_the_record(self):
        from continuum_mcp.security.stream_store import StreamStore
        import tempfile
        body = {"message": "hi", "session_id": "s1"}
        with tempfile.TemporaryDirectory() as tmp:
            store = StreamStore(Path(tmp) / "streams")
            claim = store.claim(body)
            store.append(claim["key"], '{"event": "notice"}')
            store.settle(claim["key"], "error")
            self.assertEqual(store.claim(body)["state"], "new",
                             "a deleted record came back as a replay")


class StreamStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name) / "streams"

    def test_a_finished_stream_is_kept_across_a_restart(self):
        from continuum_mcp.security.stream_store import StreamStore

        body = {"message": "hi", "session_id": "s1", "model": {"provider": "p", "model": "m"}}
        first = StreamStore(self.dir)
        claim = first.claim(body)
        first.append(claim["key"], '{"event": "delta", "text": "ans"}')
        first.settle(claim["key"], "done")
        # A new process reads the same directory.
        second = StreamStore(self.dir)
        again = second.claim(body)
        self.assertEqual(again["state"], "done")
        self.assertEqual(again["events"], ['{"event": "delta", "text": "ans"}'])

    def test_a_stream_that_never_settled_stops_blocking_after_its_window(self):
        from continuum_mcp.security.stream_store import StreamStore

        body = {"message": "hi", "session_id": "s1"}
        store = StreamStore(self.dir, stale_after=0.0)
        self.assertEqual(store.claim(body)["state"], "new")
        time.sleep(0.05)
        again = store.claim(body)
        self.assertEqual(again["state"], "done", "a killed process blocked its request forever")
        self.assertTrue(again["incomplete"])

    def test_the_identity_ignores_the_order_the_body_was_written_in(self):
        from continuum_mcp.security.stream_store import key_for

        one = {"message": "hi", "session_id": "s1", "model": {"provider": "p", "model": "m"}}
        two = {"model": {"model": "m", "provider": "p"}, "session_id": "s1", "message": "hi"}
        self.assertEqual(key_for(one), key_for(two))
        self.assertNotEqual(key_for(one), key_for({**one, "message": "hi again"}))


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
