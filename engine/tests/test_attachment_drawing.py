"""A drawing attached to a chat reaches the reader, and a drawing it cannot read is set aside.

The chat's attachment path knew images and text only, so a DXF was either refused as an unknown
kind or inlined as its own bytes and sent to the model as text - the reader the drawing tools use
was never called. These tests drive the real route with a real DXF, a DWG that is not a drawing,
and a format nothing here reads.
"""
from __future__ import annotations

import base64
import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PROVIDER = "groq"
DXF = (Path(__file__).resolve().parents[1] / "continuum_mcp" / "programs" / "autodesk"
       / "examples" / "sample_plan.dxf")


class _Recorder:
    """A provider that records what the model was handed and answers one sentence."""

    def __init__(self):
        self.seen = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                outer.seen.append(body)
                if body.get("stream"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    for chunk in ({"choices": [{"delta": {"content": "تم."}, "finish_reason": None}]},
                                  {"choices": [{"delta": {}, "finish_reason": "stop"}]}):
                        self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
                    self.wfile.write(b"data: [DONE]\n\n")
                    return
                raw = json.dumps({"choices": [{"message": {"content": "تم."}, "finish_reason": "stop"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @property
    def base_url(self):
        return f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"


class DrawingAttachmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        from continuum_mcp.config import settings
        self._saved = {name: getattr(settings, name)
                       for name in ("data_dir", "key_store_dir", "run_log_dir", "runs_dir",
                                    "api_session_path", "allow_plaintext_keys")}
        for name in ("data_dir", "key_store_dir", "run_log_dir", "runs_dir"):
            setattr(settings, name, root / name)
            Path(getattr(settings, name)).mkdir(parents=True, exist_ok=True)
        settings.api_session_path = root / "session.json"
        settings.allow_plaintext_keys = True
        from continuum_mcp.server import build_api_server
        self.server = build_api_server()
        info = self.server.start()
        self.base, self.token = info["endpoint"], info["token"]
        self.recorder = _Recorder()
        self.addCleanup(self.server.stop)
        self.call("POST", f"/v1/providers/{PROVIDER}/key", {"key": "fixture_key_not_issued"})

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Authorization": "Bearer " + self.token}
        if data:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.read().decode()

    def chat(self, attachments, message="ما في هذا الملف؟"):
        raw = self.call("POST", "/v1/chat", {
            "model": {"provider": PROVIDER, "base_url": self.recorder.base_url, "model": "qwen3:0.6b"},
            "message": message, "attachments": attachments})
        events = [json.loads(line[6:]) for line in raw.splitlines()
                  if line.startswith("data: ") and "[DONE]" not in line]
        done = [e for e in events if e.get("event") == "done"][-1]
        return done, self.recorder.seen[-1]

    def test_a_real_dxf_is_read_by_the_reader_not_sent_as_text(self):
        done, body = self.chat([{"name": "sample_plan.dxf", "kind": "drawing",
                                 "data_b64": base64.b64encode(DXF.read_bytes()).decode()}])
        self.assertEqual(done.get("set_aside"), [], done.get("set_aside"))
        text = json.dumps(body.get("messages"), ensure_ascii=False)
        self.assertIn("[drawing: sample_plan.dxf]", text)
        self.assertIn("route dxf", text)
        self.assertNotIn("SECTION", text, "the DXF bytes were sent to the model as text")
        self.assertNotIn("[attachment:", text)

    def test_a_dwg_that_is_not_a_drawing_is_set_aside_with_its_reason(self):
        done, body = self.chat([{"name": "broken.dwg", "kind": "drawing",
                                 "data_b64": base64.b64encode(b"not a drawing" * 40).decode()}])
        aside = done.get("set_aside") or []
        self.assertEqual(len(aside), 1, aside)
        self.assertIn(aside[0]["reason"], ("drawing_read_failed", "dwg_no_converter"), aside)
        self.assertNotIn("not a drawing", json.dumps(body.get("messages"), ensure_ascii=False))

    def test_a_format_the_reader_does_not_know_is_named(self):
        done, _ = self.chat([{"name": "plan.step", "kind": "drawing",
                              "data_b64": base64.b64encode(b"x").decode()}])
        aside = done.get("set_aside") or []
        self.assertEqual(aside[0]["reason"], "unsupported_drawing", aside)


    def test_his_own_sentence_with_a_drawing_attached_reads_the_drawing(self):
        """«افتح الرسمة دي وقولي فيها إيه» - his words, with a drawing on them.

        «رسمة» is one of the image words, so this sentence was read as a request to generate a
        picture: the route answered image_intent and an empty reply, and the drawing he had just
        attached was never read. Amr writes «رسمة» in almost every sentence about his work, so
        this was not an edge case - it was the first thing he would try.
        """
        done, body = self.chat(
            [{"name": "sample_plan.dxf", "kind": "drawing",
              "data_b64": base64.b64encode(DXF.read_bytes()).decode()}],
            message="افتح الرسمة دي وقولي فيها إيه")
        self.assertTrue((done.get("text") or "").strip(), "the reply was empty")
        text = json.dumps(body.get("messages"), ensure_ascii=False)
        self.assertIn("[drawing: sample_plan.dxf]", text)
        self.assertIn("route dxf", text)

    def test_the_same_sentence_without_a_drawing_still_asks_for_a_picture(self):
        """The rule is the attachment, not the word: with nothing attached, «رسمة» is a picture."""
        raw = self.call("POST", "/v1/chat", {
            "model": {"provider": PROVIDER, "base_url": self.recorder.base_url, "model": "qwen3:0.6b"},
            "message": "ارسم لي رسمة لبيت"})
        events = [json.loads(line[6:]) for line in raw.splitlines()
                  if line.startswith("data: ") and "[DONE]" not in line]
        self.assertIn("image_intent", [e.get("event") for e in events], events)

    def test_a_format_the_reader_refuses_is_named_with_its_own_reason(self):
        """An IFC is a format the reader knows and cannot read here: say which, not "unknown"."""
        done, _ = self.chat([{"name": "model.ifc", "kind": "drawing",
                              "data_b64": base64.b64encode(b"ISO-10303-21;" * 4).decode()}])
        aside = done.get("set_aside") or []
        self.assertEqual(aside[0]["reason"], "ifc_needs_cloud", aside)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
