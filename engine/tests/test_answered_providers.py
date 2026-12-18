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
        self.fill()
        started = time.perf_counter()
        first = self.log.answered_providers()
        first_s = time.perf_counter() - started
        started = time.perf_counter()
        second = self.log.answered_providers()
        second_s = time.perf_counter() - started
        self.assertEqual(first, second)
        self.assertGreater(first_s, 0.005, "the first read did not touch 10,000 rows")
        self.assertLess(second_s, first_s / 4, f"the second read parsed again ({second_s:.4f}s)")

    def test_a_new_row_is_seen(self):
        self.fill(500)
        self.assertNotIn("gamma", self.log.answered_providers())
        self.log.append({"event": "model_call", "provider": "gamma", "answered": True})
        self.assertIn("gamma", self.log.answered_providers())


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
