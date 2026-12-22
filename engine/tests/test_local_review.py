"""The local model's work, written down for a provider to review.

His rule (23 Dec): every step the local model took while the machine had no network is
recorded, so when the providers and the connection come back they can review the work. These
tests hold the record to that: a step carries the time, the request, what went in, what came
out, the result and whether it needs review; the day's file is also a report the Reports tab
lists; a key is never written; and the line that says the connection came back is there.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp import local_review  # noqa: E402


class MaskTests(unittest.TestCase):
    def test_a_key_never_reaches_the_file(self):
        for secret in ("sk-abcdefghijklmnopqrstuvwx", "ghp_" + "a" * 24,
                       "github_pat_" + "b" * 24, "gsk_" + "c" * 24,
                       "AIza" + "d" * 30, "a" * 40):
            masked = local_review.mask(f"the key is {secret} and that is all")
            self.assertNotIn(secret, masked, masked)
            self.assertIn("***", masked, masked)

    def test_a_bearer_header_keeps_its_word_and_loses_its_token(self):
        masked = local_review.mask("Authorization: Bearer abcdef0123456789abcdef")
        self.assertIn("Bearer ***", masked)
        self.assertNotIn("abcdef0123456789abcdef", masked)

    def test_ordinary_text_is_untouched(self):
        said = "ارسم موديل من الرسمة اللي في الكور، فيها 5 حيطان"
        self.assertEqual(local_review.mask(said), said)


class RecordTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)

    def record(self, **kw):
        base = dict(data_dir=self.data, request="ارسم موديل", model="qwen3-0.6b-q4_k_m",
                    input_text="prompt", output_text="answer", result="answered",
                    provider_hint="groq", needs_review=True, offline=True,
                    usage={"total_tokens": 7})
        base.update(kw)
        return local_review.record_step(**base)

    def test_a_step_carries_the_facts_a_reviewer_needs(self):
        out = self.record()
        self.assertTrue(out["ok"], out)
        rows = local_review.steps(data_dir=self.data, day=out["day"])
        self.assertEqual(len(rows), 1)
        step = rows[0]
        for key in ("ts", "request", "model", "input", "output", "result",
                    "provider_hint", "needs_review", "usage"):
            self.assertIn(key, step)
        self.assertEqual(step["provider_hint"], "groq")
        self.assertTrue(step["needs_review"])
        self.assertEqual(step["usage"]["total_tokens"], 7)
        self.assertTrue(step["offline"])

    def test_the_day_is_also_a_report_the_reports_tab_lists(self):
        out = self.record()
        report = self.data / "reports" / f"{out['day']}-local-review.json"
        self.assertTrue(report.is_file(), report)
        payload = json.loads(report.read_text(encoding="utf-8"))
        self.assertIn(out["day"], payload["title"])
        self.assertEqual(payload["kind"], "local_review")
        self.assertEqual(payload["steps"], 1)
        self.assertEqual(payload["needs_review"], 1)
        self.assertIn("ارسم موديل", payload["answer"])

    def test_the_markdown_is_written_for_a_person(self):
        out = self.record()
        page = self.data / "local_review" / f"review-{out['day']}.md"
        self.assertTrue(page.is_file(), page)
        text = page.read_text(encoding="utf-8")
        self.assertIn("سجل شغل الموديل المحلي", text)
        self.assertIn("**المزود المسؤول**: groq", text)
        self.assertIn("محتاجة مراجعة", text)

    def test_a_key_in_the_request_or_the_answer_is_masked_in_every_file(self):
        secret = "sk-" + "z" * 24
        out = self.record(request=f"استخدم {secret}", output_text=f"تم بـ{secret}")
        for path in (self.data / "local_review" / f"steps-{out['day']}.jsonl",
                     self.data / "local_review" / f"review-{out['day']}.md",
                     self.data / "reports" / f"{out['day']}-local-review.json"):
            self.assertNotIn(secret, path.read_text(encoding="utf-8"), path)

    def test_the_connection_coming_back_is_a_line_of_its_own(self):
        out = self.record()
        back = local_review.mark_resumed(data_dir=self.data, provider_hint="groq")
        self.assertTrue(back["ok"], back)
        rows = local_review.steps(data_dir=self.data, day=out["day"])
        self.assertEqual(rows[-1]["event"], "resumed")
        self.assertTrue(rows[-1]["resumed_at"])
        payload = json.loads((self.data / "reports" / f"{out['day']}-local-review.json")
                             .read_text(encoding="utf-8"))
        self.assertTrue(payload["resumed_at"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
