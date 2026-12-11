"""The automation setting, read from the person's own words: his phrasings, and the ask-back.

Amr, 2026-12-11 09:20 (verbatim): "اعملها اوتوماتيك للمشروع او حتي للشات الواحد و ممكن تعدلها بطلب
او من الإعدادات ف اي لحظه"

"تعدلها بطلب" is the requirement here: the setting changes by asking, in his own words, at any
moment. So the words surface is not a closed list he has to remember; it reads the phrasings he
actually types, and when it cannot tell what he meant it asks a short question naming the two
scopes instead of guessing. An unmatched phrase is never read as "automatic".

The phrasings in this file come from his own messages in this project (verbatim):
  "اعملها اوتوماتيك للمشروع او حتي للشات الواحد و ممكن تعدلها بطلب او من الإعدادات ف اي لحظه"
  "خلي كل د يتعمل اوتوماتيك و نختبر انه نجح"
  "عايز اي حاجه تحصل بالليل تكتبها بس الموافقه تلقائي"
  "الموافقه طبعا هتكون موافقه قبول تلقائي وموافقه تلقائي ما تستناش مني"
  "اه طبعا الإصلاحات ال زي دي اعملها طبعا و بدون م تستني الموافقه"
  "خليها اوتوماتيك"
  "اوعي توقف شغل" (must not be read as a request at all)

Where a case names a scope in words he has not typed in one sentence, it is composed from his own
words: "للشات" from "او حتي للشات الواحد", plus the verb he uses for it. The English cases are
support, not seeded from him; he writes Arabic.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp.config import settings  # noqa: E402
from continuum_mcp.security.permission import PermissionDenied, PermissionGate  # noqa: E402

try:
    from continuum_mcp.security.permission import read_automation_words  # noqa: E402
except ImportError:  # the delivered tree has no words surface at all: fail each test, not collection
    def read_automation_words(*_args, **_kwargs):
        raise AssertionError("the delivered tree has no words surface: read_automation_words is missing")


class WordsTests(unittest.TestCase):
    """What his words mean, decided by a function I can call without a server."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.gate = PermissionGate(self.root / "grants.json")

    # -- he turns it on ---------------------------------------------------
    def test_his_project_phrase_sets_the_project(self):
        asked = read_automation_words("اعملها اوتوماتيك للمشروع", chat_id="chat-1")
        self.assertIsNotNone(asked)
        self.assertTrue(asked.understood, "his own sentence was not understood")
        self.assertTrue(asked.automatic)
        self.assertIsNone(asked.chat_id, "the project scope was read as a chat")

    def test_the_phrasings_he_types_turn_it_on(self):
        cases = [
            ("اعملها اوتوماتيك للمشروع", True, None),
            ("خلي كل حاجه تتعمل اوتوماتيك للمشروع", True, None),
            ("الموافقه تلقائي ما تستناش مني للمشروع", True, None),
            ("عايز اي حاجه تحصل بالليل تكتبها بس الموافقه تلقائي للمشروع", True, None),
            ("خليها اوتوماتيك", True, "chat-1"),
            ("خليها اوتوماتيك للشات", True, "chat-1"),
            ("اعملها بدون م تستني الموافقه", True, "chat-1"),
            ("make it automatic for the project", True, None),
            ("turn on automatic for this chat", True, "chat-1"),
        ]
        problems = []
        for phrase, automatic, chat_id in cases:
            asked = read_automation_words(phrase, chat_id="chat-1")
            if asked is None:
                problems.append("%r was not recognised as a request" % phrase)
            elif not asked.understood:
                problems.append("%r was not understood" % phrase)
            elif asked.automatic != automatic or asked.chat_id != chat_id:
                problems.append("%r -> automatic=%r scope=%r" % (phrase, asked.automatic, asked.chat_id))
        self.assertEqual(problems, [], "\n".join(problems))

    # -- he turns it off --------------------------------------------------
    def test_the_phrasings_he_types_turn_it_off(self):
        cases = [
            ("مش عايز اوتوماتيك للمشروع", None),
            ("اقفل الاوتوماتيك للشات", "chat-1"),
            ("بلاش اوتوماتيك", "chat-1"),
            ("الغي الاوتوماتيك للمشروع", None),
            ("turn off automatic for the project", None),
            ("disable automatic for this chat", "chat-1"),
        ]
        problems = []
        for phrase, chat_id in cases:
            asked = read_automation_words(phrase, chat_id="chat-1")
            if asked is None:
                problems.append("%r was not recognised as a request" % phrase)
            elif not asked.understood:
                problems.append("%r was not understood" % phrase)
            elif asked.automatic or asked.chat_id != chat_id:
                problems.append("%r -> automatic=%r scope=%r (read as turning it on)"
                                % (phrase, asked.automatic, asked.chat_id))
        self.assertEqual(problems, [], "\n".join(problems))

    # -- what it must not do ----------------------------------------------
    def test_mishroo_is_never_a_refusal(self):
        """"مشروع" contains "مش"; a substring test would read "for the project" as a refusal."""
        asked = read_automation_words("خليها اوتوماتيك للمشروع", chat_id="chat-1")
        self.assertTrue(asked.automatic, "the project word was read as a refusal")
        self.assertIsNone(asked.chat_id)
        self.assertFalse(read_automation_words("مش اوتوماتيك للمشروع", chat_id="chat-1").automatic)

    def test_a_message_about_something_else_is_not_a_request(self):
        problems = [phrase for phrase in ("ايه اللي في الورك سبيس؟", "اوعى توقف شغل", "اعملها", "تمام", "")
                    if read_automation_words(phrase, chat_id="chat-1") is not None]
        self.assertEqual(problems, [], "read as a request about automation: %r" % (problems,))

    def test_a_bare_trigger_asks_and_names_both_scopes(self):
        problems = []
        for phrase in ("اوتوماتيك", "automatic"):
            asked = read_automation_words(phrase, chat_id="chat-1")
            if asked is None:
                problems.append("%r was not recognised at all" % phrase)
            elif asked.understood:
                problems.append("%r was guessed at" % phrase)
            else:
                if "مشروع" not in asked.question:
                    problems.append("%r: the question does not name the project scope" % phrase)
                if "شات" not in asked.question:
                    problems.append("%r: the question does not name the chat scope" % phrase)
                if asked.phrase != phrase:
                    problems.append("%r: the question does not carry the phrase it did not understand" % phrase)
        # and a set marker with no scope is not a question: it is this chat
        asked = read_automation_words("خليها اوتوماتيك", chat_id="chat-1")
        if asked is None or not asked.understood or asked.chat_id != "chat-1":
            problems.append("a set marker with no scope did not default to this chat: %r" % (asked,))
        self.assertEqual(problems, [], "\n".join(problems))

    def test_both_scopes_named_asks_which_one(self):
        asked = read_automation_words(
            "اعملها اوتوماتيك للمشروع او حتي للشات الواحد و ممكن تعدلها بطلب او من الإعدادات ف اي لحظه",
            chat_id="chat-1")
        self.assertIsNotNone(asked)
        self.assertFalse(asked.understood, "a phrase naming both scopes was guessed at")
        self.assertIn("مشروع", asked.question)
        self.assertIn("شات", asked.question)

    def test_both_on_and_off_in_one_phrase_asks(self):
        asked = read_automation_words("مش عايز تشيل الاوتوماتيك للمشروع", chat_id="chat-1")
        self.assertIsNotNone(asked)
        self.assertFalse(asked.understood, "a phrase that both sets and clears was guessed at")

    # -- the record it writes, and the log that grows the list -------------
    def test_an_understood_phrase_writes_the_one_record(self):
        asked = read_automation_words("خليها اوتوماتيك للشات", chat_id="chat-9")
        self.gate.set_automation(automatic=asked.automatic, surface="person_words",
                                 chat_id=asked.chat_id, user_words=asked.phrase)
        self.assertTrue(self.gate.automation_allowed(chat_id="chat-9"))
        self.assertFalse(self.gate.automation_allowed(),
                         "a chat setting leaked into the project scope")
        self.assertFalse(self.gate.automation_allowed(chat_id="chat-8"))

    def test_an_unmatched_phrase_is_logged_with_its_time_and_chat(self):
        asked = read_automation_words("اوتوماتيك", chat_id="chat-3")
        self.gate.note_unmatched(asked)
        path = self.gate.unmatched_log
        self.assertTrue(path.exists(), "the phrase that was not understood left no trace")
        lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)
        self.assertIn("اوتوماتيك", lines[0], "the log does not carry the phrase as it was typed")
        self.assertIn("chat-3", lines[0], "the log does not carry the chat")
        self.assertRegex(lines[0], r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", "the log has no time")

    def test_the_unmatched_log_is_one_plain_line_per_phrase(self):
        for phrase in ("اوتوماتيك", "automatic", "مش عايز تشيل الاوتوماتيك للمشروع"):
            self.gate.note_unmatched(read_automation_words(phrase, chat_id="chat-1"))
        lines = [line for line in self.gate.unmatched_log.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(lines), 3, "phrases were merged or dropped")
        for phrase, line in zip(("اوتوماتيك", "automatic", "مش عايز تشيل الاوتوماتيك للمشروع"), lines):
            self.assertIn(phrase, line)

    def test_an_unmatched_phrase_never_turns_it_on(self):
        self.gate.set_automation(automatic=False, surface="settings")
        asked = read_automation_words("اوتوماتيك", chat_id="chat-1")
        self.assertFalse(asked.understood)
        self.gate.note_unmatched(asked)
        self.assertFalse(self.gate.automation_allowed(), "an unknown phrase switched it on")
        self.assertFalse(self.gate.automation_allowed(chat_id="chat-1"))


class WordsOverHttpTests(unittest.TestCase):
    """The chat route: a real phrase sets it, an unmatched one asks back and does not call a model."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir()
        settings.workspace_roots = str(self.ws)
        settings.allow_file_writes = True
        settings.filesystem_mode = "read_write"
        settings.allow_plaintext_keys = True
        settings.data_dir = self.root / "data"
        settings.key_store_dir = self.root / "keys"
        settings.run_log_dir = self.root / "runlog"
        settings.grants_path = self.root / "grants.json"
        settings.runs_dir = self.root / "runs"
        settings.models_catalog_path = self.root / "catalog.json"
        settings.providers_path = ROOT / "continuum_mcp" / "data" / "providers.json"
        self.gate = PermissionGate(settings.grants_path)

    def server(self):
        import http.client
        from continuum_mcp.http_api import ApiApp, ApiServer
        from continuum_mcp.orchestration.panel import Panel
        from continuum_mcp.security.runlog import RunLog
        from continuum_mcp.security.keystore import ProviderKeyStore

        calls = []

        class FakeCaller:
            def call(self, **kwargs):
                calls.append(kwargs)
                return {"provider": "p", "model": "m", "status": 200, "text": "answer", "usage": {}}

        log = RunLog(self.root / "runlog")
        keys = ProviderKeyStore(self.root / "keys", allow_plaintext=True)
        caller = FakeCaller()
        app = ApiApp(providers_path=settings.providers_path, key_store=keys, run_log=log,
                     permissions=self.gate, panel=Panel(caller, log, self.root / "runs", self.gate),
                     model_caller=caller)
        server = ApiServer(app, session_path=self.root / "session.json")
        self.addCleanup(server.stop)
        info = server.start()

        def post(path, body):
            conn = http.client.HTTPConnection("127.0.0.1", info["port"], timeout=10)
            conn.request("POST", path, body=json.dumps(body),
                         headers={"Authorization": "Bearer %s" % info["token"],
                                  "Content-Type": "application/json"})
            response = conn.getresponse()
            raw = response.read().decode()
            conn.close()
            return response.status, raw

        return post, calls

    def events(self, raw: str) -> list:
        """(name, payload) per frame, with the name read from inside the payload.

        The wire used to carry `event: <name>` on its own line; it now carries the name inside
        the data payload, which is the shape the shell parses.
        """
        out = []
        for block in raw.split("\n\n"):
            for line in block.splitlines():
                if line.startswith("data: "):
                    payload = json.loads(line[6:])
                    out.append((payload.get("event"), payload))
        return out

    def test_a_real_phrase_sets_it_from_the_chat(self):
        post, _calls = self.server()
        status, raw = post("/v1/chat", {"session_id": "chat-9", "message": "خليها اوتوماتيك للشات",
                                        "model": {"provider": "p", "base_url": "http://x", "model": "m"}})
        self.assertEqual(status, 200, raw)
        self.assertTrue(self.gate.automation_allowed(chat_id="chat-9"),
                        "he asked for this chat and the record was not written")
        self.assertFalse(self.gate.automation_allowed(), "the chat setting leaked into the project")

    def test_an_unmatched_phrase_asks_back_and_does_not_call_a_model(self):
        post, calls = self.server()
        status, raw = post("/v1/chat", {"session_id": "chat-9", "message": "اوتوماتيك",
                                        "model": {"provider": "p", "base_url": "http://x", "model": "m"}})
        self.assertEqual(status, 200, raw)
        events = self.events(raw)
        asked = [data for name, data in events if name == "question"]
        self.assertTrue(asked, "nothing was asked back: %s" % events)
        self.assertIn("مشروع", asked[0]["text"])
        self.assertIn("شات", asked[0]["text"])
        self.assertEqual(calls, [], "the model answered a question it was not asked")
        self.assertFalse(self.gate.automation_allowed(), "an unknown phrase switched it on")
        self.assertFalse(self.gate.automation_allowed(chat_id="chat-9"))
        self.assertTrue(self.gate.unmatched_log.exists(), "the unmatched phrase was not logged")


if __name__ == "__main__":
    unittest.main()
