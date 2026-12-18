"""The guard on the guard: the release step must be able to fail.

A runner that carries its own matcher prints its own number whatever the product does, so it
protects nothing. This holds the outcomes the release step depends on: no matcher is a refusal, a
stand-in that changes nothing fails the repaired half, a stand-in that imitates the corruption we
shipped fails the untouched half, a stand-in that repairs only the three passes both, and the
shipped matcher is the one the numbers come from.
"""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

ENGINE = Path(__file__).resolve().parent.parent
RUNNER = ENGINE / "scripts" / "run_glossary_guard.py"
FIXTURE = ENGINE / "tests" / "glossary_guard.json"


def _run(*args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(ENGINE), str(ENGINE / "tests")])
    return subprocess.run([sys.executable, str(RUNNER), "--fixture", str(FIXTURE), *args],
                          capture_output=True, text=True, env=env, cwd=str(ENGINE))


class TheGuardCanFailTests(unittest.TestCase):
    def test_without_a_matcher_it_refuses_and_runs_nothing(self):
        result = _run()
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("no matcher given", result.stderr)
        self.assertNotIn("unchanged", result.stdout, "it ran the cases without a matcher")

    def test_a_module_that_does_not_exist_is_a_refusal_not_a_pass(self):
        result = _run("--matcher", "not_a_module:rewrite")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("Refusing to run against a stand-in", result.stderr)

    def test_a_stand_in_that_changes_nothing_now_fails(self):
        # The half that makes the other half mean something: four cases must come back repaired,
        # so a matcher that does nothing cannot pass the fixture.
        result = _run("--matcher", "guard_stub_noop:rewrite")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("repaired  0/4", result.stdout)
        self.assertIn("untouched 52/52", result.stdout)

    def test_a_stand_in_that_imitates_the_corruption_fails_on_the_untouched_half(self):
        result = _run("--matcher", "guard_stub_old_matcher:rewrite")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("untouched 42/52", result.stdout)
        self.assertIn("gained Latin letters", result.stdout)

    def test_a_stand_in_that_repairs_only_the_three_passes_both_halves(self):
        result = _run("--matcher", "guard_stub_repair:rewrite")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("repaired  4/4", result.stdout)
        self.assertIn("untouched 52/52", result.stdout)

    def test_the_shipped_matcher_is_the_one_that_counts(self):
        result = _run("--matcher", "continuum_mcp.terms_correct:apply")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("matcher=continuum_mcp.terms_correct:apply", result.stdout)
        self.assertIn("repaired  4/4", result.stdout)
        self.assertIn("untouched 52/52", result.stdout)


if __name__ == "__main__":
    unittest.main()
