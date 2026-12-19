"""The hub a fresh install actually has: a folder on this machine.

No public link, no network, no credential - and the same three calls the Drive reader answers,
so the index, the decision and the note above the answer are the same code either way. What is
asserted here is the state a person meets on a first run, and that a locator is only ever a unit
the document really has: a page where the text carries page breaks, a line range where it does not.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.knowledge.hub import HubError, LocalFolderReader, hub_context, local_hub, locator_for
from continuum_mcp.knowledge.hub_index import HubIndex

GUIDE = """# الأساسات

القاعدة المسلحة سمكها 600 مم في المشروع ده.

## الأعمدة

الأعمدة قطاعها 30 في 60 سم.
"""

PAGED = "صفحة أولى بلا كلام مهم\n\fصفحة تانية فيها سمك القاعدة 600 مم\n"


class LocalFolderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "knowledge"
        self.root.mkdir()
        (self.root / "دليل المشروع.md").write_text(GUIDE, encoding="utf-8")
        (self.root / "مذكرة.txt").write_text("ملاحظات عامة عن الموقع.\n", encoding="utf-8")
        self.data = Path(self.tmp.name) / "data"

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_folder_lists_its_text_files_and_refuses_to_climb_out(self):
        reader = LocalFolderReader(self.root)
        listing = reader.listing()
        self.assertEqual(sorted(f["name"] for f in listing["files"]),
                         ["دليل المشروع.md", "مذكرة.txt"])
        with self.assertRaises(HubError) as caught:
            reader.fetch("../outside.txt")
        self.assertEqual(caught.exception.reason, "outside")

    def test_a_question_matching_a_document_comes_back_with_the_document_and_its_locator(self):
        """The state a first run meets: matched, named, quoted, and placed - not `not_configured`."""
        from continuum_mcp.http_api import hub_decision

        index = HubIndex(LocalFolderReader(self.root), data_dir=self.data)
        index.refresh()

        class App:
            hub_index = index
            hub_building = False

        decision = hub_decision(App(), "سمك القاعدة كام؟")
        self.assertEqual(decision["state"], "attached")
        first = decision["attached"][0]
        self.assertEqual(first["file"], "دليل المشروع.md")
        self.assertIn("600", first["excerpt"])
        self.assertEqual(first["locator"]["kind"], "lines")
        self.assertEqual(first["locator"]["from"], 3)
        self.assertEqual(first["locator"]["heading"], "الأساسات")
        # The note the model reads says where, in the same words.
        self.assertIn("دليل المشروع.md (lines 3-5, under 'الأساسات')", decision["note"])

    def test_a_page_locator_comes_only_from_a_real_page_break(self):
        paged = locator_for(PAGED, "سمك القاعدة")
        self.assertEqual(paged, {"kind": "page", "page": 2})
        # The same words in a file with no page breaks get a line range, never a page number.
        plain = locator_for(GUIDE, "سمك القاعدة")
        self.assertEqual(plain["kind"], "lines")
        self.assertNotIn("page", plain)

    def test_an_empty_folder_is_not_configured_rather_than_no_match(self):
        """`no_match` would tell him his documents were searched when there were none to search."""
        from continuum_mcp.http_api import hub_decision

        empty = Path(self.tmp.name) / "empty"
        empty.mkdir()
        self.assertIsNone(local_hub(empty))
        self.assertIsNone(local_hub(Path(self.tmp.name) / "missing"))

        class App:
            hub_index = None
            hub_building = False

        self.assertEqual(hub_decision(App(), "أي سؤال")["state"], "not_configured")

    def test_the_context_note_names_the_document_and_where_in_it(self):
        context = hub_context(LocalFolderReader(self.root), "سمك القاعدة")
        self.assertEqual(context["error"], "")
        self.assertEqual(context["attached"][0]["file"], "دليل المشروع.md")
        self.assertEqual(context["attached"][0]["locator"]["kind"], "lines")
