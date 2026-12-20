"""The automatic retry on a real connection failure, with nothing mocked in the transport.

The retry was written for the failure Amr met in a real chat: a ConnectError in the middle of a
conversation, right after a message that had gone through. It had never been shown working,
because it waits for an intermittent network failure. These two tests produce the failure for real
- one against a port with nothing listening, one against a server that drops the first connection
and answers the second - and read what the log says about attempts and what the person is told.
"""
from __future__ import annotations

import http.server
import socket
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from continuum_mcp.security import RunLog  # noqa: E402
from continuum_mcp.security.model_call import (  # noqa: E402
    STREAM_ATTEMPTS,
    STREAM_RETRY_BACKOFF,
    ModelCallError,
    ModelCaller,
)


class _Keystore:
    def load(self, provider):  # pragma: no cover - every call passes a key
        return "k"


def _closed_port() -> int:
    """A port on this machine with nothing listening: a real refused connection."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def test_a_refused_connection_is_retried_and_the_log_says_how_many_times(tmp_path):
    log = RunLog(tmp_path / "runlog")
    caller = ModelCaller(_Keystore(), log)
    started = time.time()
    with pytest.raises(ModelCallError) as caught:
        list(caller.stream(provider="groq", base_url=f"http://127.0.0.1:{_closed_port()}/v1",
                           model="m", messages=[{"role": "user", "content": "hi"}],
                           keyless=True, api_key="k"))
    elapsed = time.time() - started

    rows = log.read(limit=200)
    retries = [r for r in rows if r.get("event") == "model_call_retry"]
    assert len(retries) == STREAM_ATTEMPTS - 1, retries
    assert [r["attempt"] for r in retries] == list(range(1, STREAM_ATTEMPTS)), retries
    assert all(r["error"] in ("ConnectError", "ConnectTimeout", "RemoteProtocolError") for r in retries), retries

    # The waits between attempts are the configured ones, and they really happened.
    assert elapsed >= sum(STREAM_RETRY_BACKOFF[:STREAM_ATTEMPTS - 1]) * 0.9, elapsed

    # What reaches the person is the engine's own sentence, not a raw traceback.
    assert isinstance(caught.value, ModelCallError)
    assert caught.value.status is None or isinstance(caught.value.status, int)


class _DropsFirstThenStreams(http.server.BaseHTTPRequestHandler):
    seen = 0

    def log_message(self, *a):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        type(self).seen += 1
        if type(self).seen == 1:
            # The connection goes away with no answer at all: what an intermittent network does.
            self.close_connection = True
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            return
        body = (b'data: {"choices":[{"delta":{"content":"\xd8\xaa\xd9\x85"},"finish_reason":null}]}\n\n'
                b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'
                b"data: [DONE]\n\n")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_a_first_attempt_that_fails_does_not_stop_the_answer(tmp_path):
    handler = type("H", (_DropsFirstThenStreams,), {"seen": 0})
    server = http.server.HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        log = RunLog(tmp_path / "runlog")
        caller = ModelCaller(_Keystore(), log)
        frames = list(caller.stream(provider="groq",
                                    base_url=f"http://127.0.0.1:{server.server_address[1]}/v1",
                                    model="m", messages=[{"role": "user", "content": "hi"}],
                                    keyless=True, api_key="k"))
    finally:
        server.shutdown()

    deltas = [text for kind, payload in frames if kind == "delta" for text in [payload]]
    assert "".join(deltas) == "تم", frames
    assert handler.seen == 2, handler.seen
    rows = log.read(limit=200)
    assert any(r.get("event") == "model_call_retry" and r.get("attempt") == 1 for r in rows), rows
    assert not any(r.get("event") == "model_call" and r.get("answered") is False and r.get("attempt") == 2
                   for r in rows), "the second attempt was recorded as a failure"



def test_one_run_holds_the_whole_retry_story(tmp_path):
    """Attempts, waits, the final sentence, and a failure that recovers - in one place.

    Three cases the retry is judged on, and none of them is read from the code:
      1. how many attempts a dead provider gets, and that each one is in the log;
      2. the waits between them, measured on the clock rather than read from the constant;
      3. what reaches the person when the last attempt also fails;
      4. the case he actually met - the first attempt fails, the second answers.
    The connection failures are real: a port with nothing listening, and a server that drops the
    first connection and streams the second.
    """
    # 1 and 2 and 3: nothing listening at all.
    log = RunLog(tmp_path / "runlog")
    caller = ModelCaller(_Keystore(), log)
    started = time.time()
    with pytest.raises(ModelCallError) as caught:
        list(caller.stream(provider="groq", base_url=f"http://127.0.0.1:{_closed_port()}/v1",
                           model="m", messages=[{"role": "user", "content": "hi"}],
                           keyless=True, api_key="k"))
    elapsed = time.time() - started

    rows = log.read(limit=200)
    retries = [r for r in rows if r.get("event") == "model_call_retry"]
    assert len(retries) == STREAM_ATTEMPTS - 1, retries
    assert [r["attempt"] for r in retries] == list(range(1, STREAM_ATTEMPTS)), retries
    assert all(r["of"] == STREAM_ATTEMPTS for r in retries), retries

    # The waits are the configured ones, on the clock: at least the sum, and not a timeout's worth.
    waited = sum(STREAM_RETRY_BACKOFF[:STREAM_ATTEMPTS - 1])
    assert waited <= elapsed < waited + 5.0, (waited, elapsed)

    # What the person is told, in the engine's own words, naming the failure rather than a trace.
    message = str(caught.value)
    assert "stream failed" in message and "ConnectError" in message, message
    assert "groq/m" in message, message

    # 4: the first attempt dies, the second answers, and the answer arrives whole.
    handler = type("H", (_DropsFirstThenStreams,), {"seen": 0})
    server = http.server.HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    recovered_log = RunLog(tmp_path / "runlog2")
    try:
        recovered = ModelCaller(_Keystore(), recovered_log)
        began = time.time()
        frames = list(recovered.stream(provider="groq",
                                       base_url=f"http://127.0.0.1:{server.server_address[1]}/v1",
                                       model="m", messages=[{"role": "user", "content": "hi"}],
                                       keyless=True, api_key="k"))
        took = time.time() - began
    finally:
        server.shutdown()
    assert "".join(p for kind, p in frames if kind == "delta") == "تم", frames
    assert handler.seen == 2, handler.seen
    # One wait, the first one, and the answer came after it rather than after a timeout.
    assert STREAM_RETRY_BACKOFF[0] <= took < STREAM_RETRY_BACKOFF[0] + 5.0, took
    # The row the log keeps for the call that recovered says so, in one line: attempts 2, and
    # recovered true, so a person reading the log can tell it from a clean call.
    done = [r for r in recovered_log.read(limit=200)
            if r.get("event") == "model_call" and r.get("answered") is True]
    assert done and done[-1]["attempts"] == 2 and done[-1]["recovered"] is True, done
