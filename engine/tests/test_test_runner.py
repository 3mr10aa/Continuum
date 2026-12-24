# SPDX-License-Identifier: GPL-3.0-or-later
"""The test runner: it must account for a hang and for a module that cannot import.

These tests exist because the runner's own failure mode is the one this tree keeps hitting:
a suite that reports a green word while not having run, or a run that stops and says
nothing about where. Both are reproduced here on purpose, in a temporary folder, with a
test that hangs and a module that will not import.
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "tools" / "run-tests.py"

HANGING = '''
import time, unittest

class Sample(unittest.TestCase):
    def test_it_passes(self):
        self.assertTrue(True)

    def test_it_hangs(self):
        time.sleep(60)

    def test_it_also_passes(self):
        self.assertTrue(True)
'''

BROKEN = '''
import a_module_that_does_not_exist   # noqa: F401

def test_nothing():
    pass
'''


def _run(folder: Path, *extra) -> tuple[int, dict]:
    done = subprocess.run([sys.executable, str(RUNNER), "--start", str(folder),
                           "--pattern", "test_*.py", "--json"] + list(extra),
                          capture_output=True, text=True, timeout=120)
    return done.returncode, json.loads(done.stdout)


class RunnerTests(unittest.TestCase):
    def test_a_hanging_test_is_named_and_the_run_continues(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "test_sample.py").write_text(HANGING, encoding="utf-8")
            code, report = _run(Path(tmp), "--per-test", "2", "--budget", "60")
        self.assertEqual(code, 1)                                   # not a pass
        self.assertEqual(report["discovered"], 3)
        self.assertEqual(report["ran"], 2)                          # the other two still ran
        self.assertEqual(report["did_not_finish"], ["test_sample.Sample.test_it_hangs"])
        self.assertEqual(report["errors"], 0)
        self.assertEqual(report["failures"], 0)
        self.assertIn("test_it_hangs", report["stacks"]["test_sample.Sample.test_it_hangs"])

    def test_a_module_that_cannot_import_is_counted_not_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "test_broken.py").write_text(BROKEN, encoding="utf-8")
            code, report = _run(Path(tmp), "--per-test", "10", "--budget", "30")
        self.assertEqual(code, 1)
        self.assertEqual(len(report["could_not_open"]), 1)
        self.assertIn("a_module_that_does_not_exist", report["could_not_open"][0]["why"])

    def test_the_summary_line_carries_all_of_it(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("continuum_run_tests", RUNNER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        line = module.summary_line({
            "discovered": 569, "could_not_open": [{"id": "x"}], "ran": 561, "skipped": 6,
            "errors": 1, "failures": 1, "did_not_finish": ["test_a.A.test_b"], "not_run": [],
            "wall_seconds": 148.2})
        for part in ("569 discovered", "1 could not open", "561 ran", "6 skipped",
                     "1 errors", "1 failures", "did not finish", "148.2 s wall"):
            self.assertIn(part, line)
