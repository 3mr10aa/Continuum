"""The retry proved end to end, with a real socket: nothing is listening at first.

This is not a fake transport. The port is closed when the call starts, so httpx raises the
same ConnectError he saw; the server comes up while the app is between attempts, and the
same call finishes with an answer. That is the shape of the failure he reported - a socket
that was not there for a second and was there afterwards.
"""
import http.server
import os
import socket
import sys
import threading
import time

# Run it from anywhere: this file sits one level under the engine package.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from continuum_mcp.security import model_call as mc


class _Keystore:
    def load(self, provider):
        return "k"


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("content-length") or 0)
        self.rfile.read(length)
        body = (
            'data: {"choices":[{"delta":{"content":"تم"}}]}\n\n'
            "data: [DONE]\n\n"
        ).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def main():
    port = _free_port()

    def later():
        # The socket appears while the call is between attempts, which is the real shape of
        # an intermittent ConnectError.
        time.sleep(1.0)
        http.server.HTTPServer(("127.0.0.1", port), _Handler).serve_forever()

    threading.Thread(target=later, daemon=True).start()

    runlog = []
    caller = mc.ModelCaller(_Keystore(), runlog)
    started = time.time()
    events = list(caller.stream(
        provider="groq", base_url=f"http://127.0.0.1:{port}/v1", model="allam-2-7b",
        messages=[{"role": "user", "content": "قارن بين الخرسانة العادية والمسلحة في جدول"}],
        api_key="k", purpose="chat",
    ))
    elapsed = round(time.time() - started, 2)

    deltas = [payload for kind, payload in events if kind == "delta"]
    finish = [payload for kind, payload in events if kind == "finish"][0]
    print("deltas:", deltas)
    print("answered:", finish["answered"], "text:", repr(finish["text"]))
    print("seconds:", elapsed)
    for row in runlog:
        print("runlog:", row.get("event"), "attempt", row.get("attempt"), row.get("error"),
              "attempts", row.get("attempts"), "recovered", row.get("recovered"))


if __name__ == "__main__":
    main()
