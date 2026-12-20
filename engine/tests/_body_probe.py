"""Print the request body the engine's own chat route sends, for two model ids.

Built to answer one question with the engine's own code path, not a copy of it: what does the
engine actually put on the wire? The provider is a local server that records the body and answers
with a plain sentence, so nothing here decides what the engine sends.
"""
import json
import sys
import tempfile
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PROVIDER = "groq"
SEEN = []


class Recorder:
    def __init__(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                SEEN.append(body)
                payload = {"choices": [{"message": {"content": "تم."}, "finish_reason": "stop"}]}
                if body.get("stream"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    for chunk in ({"choices": [{"delta": {"content": "تم."}, "finish_reason": None}]},
                                  {"choices": [{"delta": {}, "finish_reason": "stop"}]}):
                        self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
                    self.wfile.write(b"data: [DONE]\n\n")
                    return
                raw = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @property
    def base_url(self):
        return f"http://127.0.0.1:{self.port}/v1"


def main():
    root = Path(tempfile.mkdtemp())
    from continuum_mcp.config import settings
    for name in ("data_dir", "key_store_dir", "run_log_dir", "runs_dir"):
        setattr(settings, name, root / name)
        Path(getattr(settings, name)).mkdir(parents=True, exist_ok=True)
    settings.grants_path = root / "grants.json"
    settings.api_session_path = root / "session.json"
    settings.allow_plaintext_keys = True
    from continuum_mcp.server import build_api_server
    server = build_api_server()
    info = server.start()
    base, token = info["endpoint"], info["token"]
    recorder = Recorder()

    def call(method, path, body=None):
        headers = {"Authorization": "Bearer " + token}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(base + path, data=data, headers=headers, method=method)
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read().decode()

    call("POST", f"/v1/providers/{PROVIDER}/key", {"key": "fixture_key_not_issued"})

    for model_id in ("qwen3:0.6b", "some-large-model"):
        SEEN.clear()
        status, raw = call("POST", "/v1/chat",
                           {"model": {"provider": PROVIDER, "base_url": recorder.base_url,
                                      "model": model_id},
                            "message": "اعرض لي رسم الحوائط"})
        body = SEEN[0] if SEEN else {}
        tools = body.get("tools") or []
        messages = body.get("messages") or []
        system = [m for m in messages if m.get("role") == "system"]
        print(f"=== model id: {model_id}  (http {status})")
        print("  body keys:", sorted(body.keys()))
        print("  tools sent:", len(tools), [t.get("function", {}).get("name") for t in tools][:6])
        print("  tool_choice:", body.get("tool_choice"))
        print("  max_tokens:", body.get("max_tokens"))
        print("  stream:", body.get("stream"))
        print("  messages:", len(messages), [m.get("role") for m in messages])
        for m in system:
            text = m.get("content") or ""
            print("  system prompt chars:", len(text),
                  "| names tools.run:", "tools.run" in text,
                  "| names any tool:", any(t.get("function", {}).get("name") in text for t in tools))
        print("  user message:", (messages[-1].get("content") if messages else "")[:80])
    server.stop()


if __name__ == "__main__":
    main()
