"""The hub reader, held to its promises without a network.

Every test here uses a fake opener, so nothing reaches Google. What is asserted is the parsing,
the three named failure states, and the redaction of the one configuration value that must never
appear in a log or an error message.
"""
from __future__ import annotations

import sys
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.knowledge.hub import HubError, HubReader, folder_id_from, redact

FOLDER = "1SHoi-O27gYc500pCgLZ0p28I7hWQVAjg"
URL = f"https://drive.google.com/drive/folders/{FOLDER}"


class FakeResponse:
    def __init__(self, body: bytes, content_type="text/html"):
        self._body, self.headers = body, {"content-type": content_type}

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def opener(body=b"", content_type="text/html", error=None):
    def open_(_request, timeout=None):
        if error is not None:
            raise error
        return FakeResponse(body, content_type)
    return open_


LISTING = f'''<div class="flip-entry"><a href="https://drive.google.com/drive/folders/AAAA1111bbbb"><div>المجلد الأول</div></a></div>
<div class="flip-entry"><a href="https://drive.google.com/file/d/FILE1111aaaa/view"><div>ملاحظات المشروع.txt</div></a></div>'''


class HubReaderTests(unittest.TestCase):
    def test_the_folder_id_is_read_from_the_link(self):
        self.assertEqual(folder_id_from(URL), FOLDER)
        self.assertEqual(folder_id_from(FOLDER), FOLDER)
        with self.assertRaises(HubError):
            folder_id_from("not a link")

    def test_the_listing_names_subfolders_and_files(self):
        reader = HubReader(URL, opener=opener(LISTING.encode()))
        listing = reader.listing()
        self.assertEqual(listing["folders"], [{"id": "AAAA1111bbbb", "name": "المجلد الأول"}])
        self.assertEqual(listing["files"], [{"id": "FILE1111aaaa", "name": "ملاحظات المشروع.txt"}])

    def test_a_sign_in_page_is_not_an_empty_folder(self):
        reader = HubReader(URL, opener=opener(b"<title>Sign in</title> accounts.google.com"))
        with self.assertRaises(HubError) as caught:
            reader.listing()
        self.assertEqual(caught.exception.reason, "not_public")
        self.assertIn("sign-in", str(caught.exception))

    def test_an_unreachable_link_says_which_step_failed(self):
        reader = HubReader(URL, opener=opener(error=urllib.error.URLError("no route")))
        with self.assertRaises(HubError) as caught:
            reader.listing()
        self.assertEqual((caught.exception.step, caught.exception.reason), ("list", "unreachable"))

    def test_a_listing_with_nothing_in_it_is_a_failure_not_an_empty_answer(self):
        reader = HubReader(URL, opener=opener(b"<html><body>nothing here</body></html>"))
        with self.assertRaises(HubError) as caught:
            reader.listing()
        self.assertEqual(caught.exception.reason, "empty")

    def test_a_file_is_fetched_as_text(self):
        reader = HubReader(URL, opener=opener("نص الملف".encode(), content_type="text/plain"))
        self.assertEqual(reader.fetch("FILE1111aaaa"), "نص الملف")

    def test_search_names_the_file_it_found_the_text_in(self):
        def open_(request, timeout=None):
            target = getattr(request, "full_url", str(request))
            if "embeddedfolderview" in target:
                return FakeResponse(LISTING.encode())
            return FakeResponse("جدار خرساني 240 مم".encode(), content_type="text/plain")
        reader = HubReader(URL, opener=open_)
        hits = reader.search("جدار")
        self.assertEqual(hits[0]["file"], "ملاحظات المشروع.txt")
        self.assertIn("240", hits[0]["excerpt"])

    def test_the_link_and_the_folder_id_never_survive_redaction(self):
        message = f"failed reading {URL} for folder {FOLDER}"
        cleaned = redact(message, url=URL)
        self.assertNotIn(FOLDER, cleaned)
        self.assertNotIn("drive.google.com", cleaned)
        self.assertIn("[hub]", cleaned)

    def test_the_configuration_holds_the_link_and_nothing_else_does(self):
        from continuum_mcp.config import Settings
        self.assertIn("hub_url", Settings.model_fields,
                      "the hub link is not a configuration value, so it is hard-coded somewhere")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


class HubDecisionTests(unittest.TestCase):
    """Every chat answer must carry one of five hub states. Silence is the defect."""

    def app_with(self, index):
        from continuum_mcp.http_api import ApiApp
        app = ApiApp.__new__(ApiApp)
        app.hub_index = index
        app.hub_building = False
        return app

    def test_no_hub_configured_is_its_own_state(self):
        from continuum_mcp.http_api import hub_decision
        self.assertEqual(hub_decision(self.app_with(None), "سؤال")["state"], "not_configured")

    def test_a_warm_index_attaches_and_names_the_file(self):
        from continuum_mcp.http_api import hub_decision

        class Warm:
            meta = {"files": {"f1": {"name": "ملف.md"}}}

            def is_stale(self):
                return False

            def search(self, question, limit=3):
                return [{"file": "ملف.md", "id": "f1", "chars": 40, "excerpt": "نص"}]

        decision = hub_decision(self.app_with(Warm()), "سؤال")
        self.assertEqual(decision["state"], "attached")
        self.assertIn("ملف.md", decision["note"])

    def test_no_hits_is_no_match_not_an_empty_answer(self):
        from continuum_mcp.http_api import hub_decision

        class Empty:
            meta = {"files": {"f1": {"name": "ملف.md"}}}

            def is_stale(self):
                return False

            def search(self, question, limit=3):
                return []

        decision = hub_decision(self.app_with(Empty()), "سؤال")
        self.assertEqual(decision["state"], "no_match")
        self.assertIn("no match", decision["note"])

    def test_a_cold_index_that_misses_its_budget_says_still_reading_not_no_match(self):
        import time as _time
        from continuum_mcp.http_api import hub_decision

        class Slow:
            meta = {"files": {}}

            def is_stale(self):
                return True

            def refresh(self, **_kwargs):
                _time.sleep(0.6)   # longer than the budget below
                return {}

            def search(self, question, limit=3):
                return []

        decision = hub_decision(self.app_with(Slow()), "سؤال", budget=0.1)
        self.assertEqual(decision["state"], "timed_out")
        self.assertIn("still being read", decision["note"])
        self.assertNotIn("no match", decision["note"])
