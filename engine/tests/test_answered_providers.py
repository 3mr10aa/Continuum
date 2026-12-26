"""GET /v1/providers reads the run log once, not twice, and not on every request.

`provider_rows()` asked "which providers answered?" of the last 10,000 rows on every request,
and `local_row()` asked it again: two full parses per GET /v1/providers, on a number that grows
with the log. `RunLog.answered_providers()` computes it once and keeps it until the files change.
"""
from __future__ import annotations

import sys
import tempfile
import time
import unittest
from unittest import mock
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
        """Counted, not timed.

        This test used to prove "the first read touched 10,000 rows" by asserting it took more
        than five milliseconds and that the second read was four times faster. That is a
        measurement of the machine: the same commit passed on a laptop (three tests in 0.9s) and
        failed on the CI runner, where the first read finished in under five milliseconds. A test
        that fails on a faster machine reports the machine, not the code.

        So the proof is the number of parses. The read that has no cache parses the file once;
        the read that has one parses nothing; and the value it hands back is the same value, so a
        cache that returned something cheaper but wrong would still fail here.
        """
        self.fill()
        files = sorted(self.log.dir.glob("run-*.jsonl"))
        self.assertTrue(files, "the fixture wrote no log file")
        real_read_text = Path.read_text

        def counting(path, *a, **kw):
            reads.append(path.name)
            return real_read_text(path, *a, **kw)

        reads = []
        with mock.patch.object(Path, "read_text", counting):
            started = time.perf_counter()
            first = self.log.answered_providers()
            first_s = time.perf_counter() - started
            first_reads = list(reads)
            reads.clear()
            started = time.perf_counter()
            second = self.log.answered_providers()
            second_s = time.perf_counter() - started
            second_reads = list(reads)
        # The times are printed for a person reading the run, and asserted on nowhere.
        print(f"first read {first_s:.4f}s ({len(first_reads)} file reads), "
              f"second read {second_s:.4f}s ({len(second_reads)} file reads)")

        self.assertEqual(len(first_reads), len(files),
                         "the first read did not parse every log file")
        self.assertEqual(second_reads, [],
                         "the second read parsed the log again instead of using what it kept")
        self.assertEqual(first, second, "the cached read returned a different answer")
        self.assertEqual(first, {"openai"})

    def test_a_new_row_is_seen(self):
        self.fill(500)
        self.assertNotIn("gamma", self.log.answered_providers())
        self.log.append({"event": "model_call", "provider": "gamma", "answered": True})
        self.assertIn("gamma", self.log.answered_providers())


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
