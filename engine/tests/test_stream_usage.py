"""The counter is a number the engine measured, or it is not shown at all.

What was broken: the local reply's stream carried no token counts, so the screen said
"0 توكن" under an answer that used 62 tokens. OpenAI-compatible servers - llama-server
among them - send the usage block in the last chunk only when the request asks for it
with stream_options.include_usage, and the engine never asked.
"""
import http.server
import json
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from continuum_mcp.security import RunLog  # noqa: E402
from continuum_mcp.security.model_call import ModelCaller, STREAM_USAGE_PROVIDER  # noqa: E402


class FakeStream(http.server.BaseHTTPRequestHandler):
    """A stream that reports usage only when the request asked for it, like the real one."""

    def log_message(self, *_a):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        self.server.seen.append(body)
        wants_usage = bool((body.get("stream_options") or {}).get("include_usage"))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        chunks = [{"choices": [{"delta": {"content": "مرحبا"}}]}]
        if wants_usage:
            chunks.append({"choices": [], "usage": {"prompt_tokens": 47, "completion_tokens": 15,
                                                    "total_tokens": 62}})
        for chunk in chunks:
            self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def _serve():
    server = http.server.HTTPServer(("127.0.0.1", 0), FakeStream)
    server.seen = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _collect(caller, provider, port):
    return list(caller.stream(provider=provider, base_url=f"http://127.0.0.1:{port}/v1",
                              model="m", messages=[{"role": "user", "content": "hi"}],
                              keyless=True))


def test_the_local_stream_asks_for_usage_and_the_count_is_real(tmp_path):
    server = _serve()
    try:
        caller = ModelCaller(None, RunLog(tmp_path / "runlog"))
        frames = _collect(caller, STREAM_USAGE_PROVIDER, server.server_address[1])
    finally:
        server.shutdown()
    body = server.seen[-1]
    assert body.get("stream_options") == {"include_usage": True}, body
    finish = [payload for kind, payload in frames if kind == "finish"][0]
    assert finish["usage"].get("total_tokens") == 62, finish["usage"]


def test_a_server_on_this_machine_is_asked_for_usage_whatever_it_is_called(tmp_path):
    """A llama.cpp the person started themselves is the local server, by address.

    The field used to go only to the engine's own provider id, so a run that drove the same
    server through a plain provider entry got no usage block and the prompt's token count was
    absent from the log.
    """
    server = _serve()
    try:
        caller = ModelCaller(None, RunLog(tmp_path / "runlog"))
        _collect(caller, "some-hosted-gateway", server.server_address[1])
    finally:
        server.shutdown()
    body = server.seen[-1]
    assert body["stream_options"] == {"include_usage": True}, body
    assert body["stream"] is True


def test_a_server_somewhere_else_is_left_exactly_as_it_was():
    """An address on the local network is somebody else's machine, not this one."""
    from continuum_mcp.security.model_call import asks_for_stream_usage

    assert asks_for_stream_usage("groq", "https://api.groq.com/v1") is False
    assert asks_for_stream_usage("groq", "http://192.168.1.9:8080/v1") is False
    assert asks_for_stream_usage("groq", "http://127.0.0.1:8080/v1") is True
    assert asks_for_stream_usage("groq", "http://localhost:8080/v1") is True
    assert asks_for_stream_usage("groq", "http://[::1]:8080/v1") is True
    assert asks_for_stream_usage(STREAM_USAGE_PROVIDER, "https://api.groq.com/v1") is True


def test_the_stream_usage_provider_is_the_engines_own():
    """Two spellings of the same provider id would silently switch the fix off."""
    from continuum_mcp.local_runtime import LOCAL_PROVIDER_ID

    assert STREAM_USAGE_PROVIDER == LOCAL_PROVIDER_ID
