import json, os, sys, threading, secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8791
TOKEN = secrets.token_urlsafe(32)
PROVIDERS = [
    {"id":"groq","name":"Groq","key_url":"https://console.groq.com/keys","has_key":False,"callable":True,"state":"verified"},
    {"id":"openai","name":"OpenAI","key_url":"https://platform.openai.com/api-keys","has_key":False,"callable":True,"state":"verified"},
    {"id":"google-ai-studio","name":"Google AI Studio","key_url":"https://aistudio.google.com/app/apikey","has_key":False,"callable":True,"state":"verified"},
    {"id":"mistral","name":"Mistral","key_url":"https://console.mistral.ai/api-keys","has_key":False,"callable":True,"state":"verified"},
    {"id":"cerebras","name":"Cerebras","key_url":"https://cloud.cerebras.ai","has_key":False,"callable":False,"state":"gated"},
    {"id":"typhoon","name":"Typhoon","key_url":"https://opentyphoon.ai","has_key":False,"callable":False,"state":"homepage_only"},
]

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _auth(self):
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            self._json(401, {"error":{"code":"unauthorized","message":"missing or bad token"}}); return False
        host = self.headers.get("Host","")
        if not host.startswith("127.0.0.1"):
            self._json(403, {"error":{"code":"permission_denied","message":"host not allowed"}}); return False
        return True
    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type","application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if not self._auth(): return
        if self.path.startswith("/v1/providers"):
            self._json(200, {"providers": PROVIDERS}); return
        if self.path.startswith("/health"):
            self._json(200, {"ok": True}); return
        self._json(404, {"error":{"code":"not_found","message":"no such route"}})
    def do_POST(self):
        if not self._auth(): return
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path.startswith("/v1/providers/") and self.path.endswith("/key"):
            key = body.get("key","")
            if not key:
                self._json(400, {"error":{"code":"bad_request","message":"empty key"}}); return
            import hashlib
            fp = hashlib.sha256(key.encode()).hexdigest()[:8]
            for p in PROVIDERS:
                if p["id"] in self.path:
                    p["has_key"] = True
            self._json(200, {"fingerprint": fp, "protection": "dpapi", "state": "verified"}); return
        if self.path.startswith("/v1/chat"):
            self.send_response(200)
            self.send_header("Content-Type","text/event-stream")
            self.send_header("Cache-Control","no-cache")
            self.end_headers()
            for piece in ["جاهز", " للاختبار"]:
                self.wfile.write(("data: " + json.dumps({"event":"delta","text":piece}, ensure_ascii=False) + "\n\n").encode())
                self.wfile.flush()
            self.wfile.write(("data: " + json.dumps({"event":"done","message_id":"m-1","run_id":"r-1","tokens":7}, ensure_ascii=False) + "\n\n").encode())
            self.wfile.flush()
            return
        self._json(404, {"error":{"code":"not_found","message":"no such route"}})

os.makedirs("/tmp/stub", exist_ok=True)
srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
with open("/tmp/stub/session.json","w") as f:
    json.dump({"endpoint": f"http://127.0.0.1:{PORT}", "port": PORT, "token": TOKEN, "created_at": "2026-12-10T23:00:00Z"}, f)
print("stub up", PORT, flush=True)
srv.serve_forever()
