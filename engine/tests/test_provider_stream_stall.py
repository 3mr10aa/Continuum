"""A provider that opens a stream and then says nothing is a dead provider, not a slow model.

Measured on 26 December: a 401 from one provider sent the turn down the chain to a provider that
answered `text/event-stream` and then stalled, and the chat waited sixty seconds with the window
showing a spinner - the client's own timeout is what ended it, not the engine. The read had no
ceiling of its own, because httpx's read timeout applies to each chunk and the first chunk never
arrived.

Two tests, and they pull in opposite directions on purpose: the silent provider must be given up
on in a bounded time, and the slow one must be waited for. A fix that only satisfies the first is
a fix that cuts every slow model.
"""
from __future__ import annotations

import json
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.security.model_call import (  # noqa: E402
    LOCAL_PROVIDER, LOCAL_STREAM_READ_SECONDS, ModelCallError, ModelCaller, STREAM_READ_SECONDS,
)

PROVIDER = "stalltest"


class FakeStream:
    """A provider that answers `text/event-stream` and then does what the test says."""

    def __init__(self, chunks, gap=0.0, first_gap=None):
        self.chunks, self.gap, self.first_gap = chunks, gap, first_gap
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    if outer.first_gap:
                        time.sleep(outer.first_gap)
                    for chunk in outer.chunks:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                        if outer.gap:
                            time.sleep(outer.gap)
                except Exception:  # noqa: BLE001 - the reader closed the stream, which is the point
                    pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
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


def chunk(text):
    return ("data: " + json.dumps({"choices": [{"delta": {"content": text}}]}) + "\n\n").encode()


class StreamStallTests(unittest.TestCase):
    def caller(self):
        class Keys:
            def load(self, provider):
                return "k"

        class Log(list):
            def append(self, item):
                super().append(item)

        return ModelCaller(Keys(), Log(), timeout=60.0)

    def test_a_stream_that_never_starts_is_given_up_on_in_bounded_time(self):
        started = time.monotonic()
        with FakeStream([], first_gap=30.0) as fake:
            with self.assertRaises(ModelCallError) as caught:
                list(self.caller().stream(provider=PROVIDER, base_url=fake.base_url, model="m",
                                          messages=[{"role": "user", "content": "hi"}],
                                          api_key="k"))
        took = time.monotonic() - started
        self.assertIn("stalled", str(caught.exception))
        # The first-byte deadline plus the poll the watchdog makes, and nothing near the
        # sixty seconds the read used to wait.
        self.assertLess(took, STREAM_READ_SECONDS + 5.0,
                        f"waited {took:.1f}s for a stream that never started")
        self.assertGreater(took, STREAM_READ_SECONDS - 5.0,
                        f"gave up after {took:.1f}s, before the first-byte deadline")

    def test_the_local_model_may_be_quiet_for_forty_seconds_and_still_answer(self):
        """Loading is work, not silence. The local server sends nothing for the length of the
        load, and a hosted ceiling applied to it would cut the model off mid-load - the exact
        failure that made the engine give up on the local model before."""
        pieces = [chunk("loaded "), chunk("and "), chunk("answering"), b"data: [DONE]\n\n"]
        started = time.monotonic()
        with FakeStream(pieces, first_gap=40.0) as fake:
            events = list(self.caller().stream(provider=LOCAL_PROVIDER, base_url=fake.base_url,
                                               model="m",
                                               messages=[{"role": "user", "content": "hi"}],
                                               api_key="k"))
        took = time.monotonic() - started
        text = "".join(data for kind, data in events if kind == "delta")
        self.assertEqual(text, "loaded and answering",
                         "the local model was cut off while it was still loading")
        self.assertGreaterEqual(took, 40.0, "the fake provider did not actually stay quiet")
        self.assertGreater(LOCAL_STREAM_READ_SECONDS, STREAM_READ_SECONDS)

    def test_a_slow_stream_that_keeps_sending_is_waited_for(self):
        pieces = [chunk("slow "), chunk("but "), chunk("complete"),
                  b"data: [DONE]\n\n"]
        with FakeStream(pieces, gap=1.0) as fake:
            events = list(self.caller().stream(provider=PROVIDER, base_url=fake.base_url,
                                               model="m",
                                               messages=[{"role": "user", "content": "hi"}],
                                               api_key="k"))
        text = "".join(data for kind, data in events if kind == "delta")
        self.assertEqual(text, "slow but complete",
                         "a stream that kept sending was cut off as if it had stalled")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
