"""GET /v1/providers reads the run log once, not twice, and not on every request.

`provider_rows()` asked "which providers answered?" of the last 10,000 rows on every request,
and `local_row()` asked it again: two full parses per GET /v1/providers, on a number that grows
with the log. `RunLog.answered_providers()` computes it once and keeps it until the files change.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.security.runlog import RunLog


class AnsweredProvidersTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log = RunLog(Path(self.tmp.name) / "runlog")

    def fill(self, rows=10000):
        for i in range(rows):
            self.log.append({"event": "model_call" if i % 3 == 0 else "tool_call",
                             "provider": "openai", "answered": i % 6 == 0})

    def test_it_answers_from_the_rows(self):
        self.log.append({"event": "model_call", "provider": "alpha", "answered": True})
        self.log.append({"event": "model_call", "provider": "beta", "answered": False})
        self.assertEqual(self.log.answered_providers(), {"alpha"})

    def test_the_second_read_does_not_parse_the_log_again(self):
        """Proved by changing the file behind the cache, not by a stopwatch.

        This used to time the two reads and require the second to be four times faster. A
        stopwatch on a shared machine measures the machine: it went red here with the first read
        at 4.97 ms against a 5 ms floor, on a read that had parsed all 10,000 rows. The question
        is whether the file is parsed again, and the way to see that is to make a second parse
        give a different answer: the same byte length and the same mtime, with the provider
        renamed, so a re-parse cannot return what the first read returned.
        """
        self.fill()
        first = self.log.answered_providers()
        self.assertEqual(first, {"openai"})
        path = next((Path(self.tmp.name) / "runlog").glob("run-*.jsonl"))
        before = path.stat()
        text = path.read_text(encoding="utf-8")
        swapped = text.replace('"openai"', '"zzzzzz"')
        self.assertNotEqual(swapped, text)
        self.assertEqual(len(swapped), len(text), "the swap changed the file's size")
        path.write_text(swapped, encoding="utf-8")
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        after = path.stat()
        self.assertEqual((after.st_size, after.st_mtime_ns), (before.st_size, before.st_mtime_ns),
                         "the file's stamp moved, so the test invalidated the cache itself")
        # The rows on disk now say `renamed`; this answer came from the cache, as it should.
        self.assertEqual(self.log.answered_providers(), first)
        # A row appended is seen on the next read; `test_a_new_row_is_seen` proves that on a log
        # this test has not rewritten behind the cache's back.

    def test_a_new_row_is_seen(self):
        self.fill(500)
        self.assertNotIn("gamma", self.log.answered_providers())
        self.log.append({"event": "model_call", "provider": "gamma", "answered": True})
        self.assertIn("gamma", self.log.answered_providers())


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
