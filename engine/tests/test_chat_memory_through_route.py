"""The memory, proved through the route: turn two is handed turn one.

Everything here goes through the real engine and the real `/v1/chat` stream to a fake provider,
because the defect was in the route: the pieces existed (a collector that wrote replies, an index
that held arena runs) and the chat path read none of them.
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

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PROVIDER = "groq"
ANSWER = json.dumps({"choices": [{"message": {"content": "تم"}}]}).encode()


class FakeProvider:
    def __init__(self, status=200, body=b""):
        self.status, self.body, self.seen = status, body, []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                outer.seen.append(json.loads(self.rfile.read(length) or b"{}"))
                self.send_response(outer.status)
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


class ChatMemoryThroughTheRouteTests(unittest.TestCase):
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
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode()

    def ask(self, fake, message, session_id="conv-1"):
        body = {"model": {"provider": PROVIDER, "base_url": fake.base_url, "model": "m"},
                "message": message}
        if session_id:
            body["session_id"] = session_id
        return self.call("POST", "/v1/chat", body)

    def collector_rows(self):
        from continuum_mcp.config import settings
        rows = []
        for path in (Path(settings.run_log_dir) / "collector").glob("*.jsonl"):
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    rows.append(json.loads(line))
        return rows

    def test_turn_two_is_handed_turn_one(self):
        with FakeProvider(body=ANSWER) as fake:
            status, _ = self.ask(fake, "كام عنصر في الدور التاني؟")
            self.assertEqual(status, 200)
            first = fake.seen[-1]["messages"]
            self.assertFalse(any("This conversation so far" in (m.get("content") or "")
                                 for m in first),
                             "the first turn was handed a memory of turns that had not happened")
            status, _ = self.ask(fake, "كمّل")
            self.assertEqual(status, 200)
            second = fake.seen[-1]["messages"]
        block = next((m["content"] for m in second
                      if m.get("role") == "system" and "This conversation so far" in m.get("content", "")), "")
        self.assertTrue(block, "the second turn carried no memory of the first")
        self.assertIn("كام عنصر في الدور التاني؟", block)
        self.assertIn("he asked:", block)

    def test_the_instructions_are_first_and_the_persons_own_words_last(self):
        with FakeProvider(body=ANSWER) as fake:
            self.ask(fake, "أهلاً")
            sent = fake.seen[-1]["messages"]
        self.assertEqual(sent[0]["role"], "system")
        from continuum_mcp.instructions import FORMATTING_CONTRACT
        self.assertIn(FORMATTING_CONTRACT, sent[0]["content"],
                      "the formatting contract is no longer in the system block")
        leading = []
        for row in sent:
            if row.get("role") != "system":
                break
            leading.append(row["content"])
        self.assertTrue(any("CONTINUUM" in c for c in leading),
                        "the model was not told what it is")
        self.assertEqual(sent[-1]["role"], "user")
        self.assertEqual(sent[-1]["content"], "أهلاً")
        joined = "\n".join(m["content"] for m in sent if m.get("role") == "system")
        self.assertIn("how the conversation starts", joined.lower())
        self.assertIn("يا بشمهندس", joined)

    def test_the_turn_and_the_instructions_are_both_in_the_log(self):
        with FakeProvider(body=ANSWER) as fake:
            self.ask(fake, "سؤال أول")
            self.ask(fake, "سؤال تاني")
        rows = self.collector_rows()
        turns = [r for r in rows if r.get("kind") == "turn"]
        self.assertEqual([t["question"] for t in turns], ["سؤال أول", "سؤال تاني"])
        self.assertTrue(all(t.get("session_id") == "conv-1" for t in turns))
        notes = [r for r in rows if r.get("kind") == "instructions"]
        self.assertTrue(notes, "the instructions were never recorded")
        self.assertTrue(notes[0].get("hash"))
        self.assertIn("CONTINUUM", notes[0].get("text", ""))
        # Written once, hashed every turn: the log does not grow by the whole block each time.
        self.assertEqual(sum(1 for n in notes if n.get("text")), 1)

    def test_a_second_conversation_does_not_read_the_first_as_its_own(self):
        with FakeProvider(body=ANSWER) as fake:
            self.ask(fake, "سؤال في محادثة أولى", session_id="conv-a")
            self.ask(fake, "سؤال في محادثة تانية", session_id="conv-b")
            sent = fake.seen[-1]["messages"]
        block = next((m["content"] for m in sent
                      if m.get("role") == "system" and "Earlier conversations" in m.get("content", "")), "")
        self.assertTrue(block, "the earlier conversation was not offered at all")
        self.assertIn("سؤال في محادثة أولى", block)
        self.assertNotIn("This conversation so far", block)

    def test_a_turn_with_no_session_id_still_answers_and_remembers_nothing(self):
        with FakeProvider(body=ANSWER) as fake:
            status, _ = self.ask(fake, "بلا جلسة", session_id="")
            self.assertEqual(status, 200)
        turns = [r for r in self.collector_rows() if r.get("kind") == "turn"]
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0].get("session_id"), "")


if __name__ == "__main__":
    unittest.main()


class TheBlockIsALedgerTests(ChatMemoryThroughTheRouteTests):
    """A turn's own words reach the next turn once - in the transcript - and not twice."""

    ANSWER = json.dumps({"choices": [{"message": {
        "content": "الجواب المميز رقم 4242"}}]}).encode()

    def test_the_earlier_answer_is_not_handed_to_the_next_turn(self):
        with FakeProvider(body=self.ANSWER) as fake:
            status, _ = self.ask(fake, "سؤال أول عن الجدول")
            self.assertEqual(status, 200)
            status, _ = self.ask(fake, "سؤال تاني")
            self.assertEqual(status, 200)
            second = fake.seen[-1]["messages"]
        block = next((m["content"] for m in second
                      if m.get("role") == "system" and "This conversation so far" in m.get("content", "")), "")
        self.assertTrue(block, "the second turn carried no memory of the first")
        self.assertIn("سؤال أول عن الجدول", block, "what the earlier turn was asked was lost")
        self.assertIn("he asked:", block)
        self.assertNotIn("4242", block,
                         "the earlier reply's words were handed over a second time")
