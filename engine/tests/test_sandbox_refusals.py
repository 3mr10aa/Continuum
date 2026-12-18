"""A refusal is the same refusal on every platform.

The Windows suite ran `import os; os.fork()` inside code mode and got "module os has no attribute
fork" - an AttributeError where the sandbox's own PermissionError belongs. The attempt was refused
either way, but a model reads the refusal and corrects itself from it, and "no such attribute" is
not a sentence about the sandbox at all.

The audit hook refuses the operations that exist on the platform it runs on. This holds the other
half: the ones that do not exist here get the same refusal, from the same words.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.agent import sandbox  # noqa: E402


class FakeOs:
    """A platform without fork, the way Windows is."""

    def __init__(self):
        self.system_calls = 0

    def system(self, *_a):
        self.system_calls += 1
        return "ran"


def _install(module, names=("fork",)):
    namespace = {}
    exec(sandbox._ABSENT_OPERATION_STUBS, namespace)      # the exact source the child runs
    namespace["_refuse_absent_operations"](module, names)
    return namespace


class AbsentOperationTests(unittest.TestCase):
    def test_an_operation_this_platform_lacks_is_refused_in_the_sandboxs_words(self):
        fake = FakeOs()
        self.assertFalse(hasattr(fake, "fork"))
        _install(fake, ("fork",))
        with self.assertRaises(PermissionError) as caught:
            fake.fork()
        self.assertIn("os.fork is not allowed in the sandbox", str(caught.exception))

    def test_an_operation_that_exists_here_is_not_replaced(self):
        fake = FakeOs()
        _install(fake, ("fork", "system"))
        self.assertEqual(fake.system(), "ran", "an operation the platform has was replaced")
        self.assertEqual(fake.system_calls, 1)

    def test_the_child_installs_the_stubs_before_it_runs_the_program(self):
        source = sandbox._CHILD_SOURCE
        install_at = source.index("_refuse_absent_operations(os, (")
        run_at = source.index("exec(compiled")
        self.assertLess(install_at, run_at,
                        "the stubs are installed after the program has already run")

    def test_the_same_attempt_is_refused_through_the_real_sandbox(self):
        outcome = sandbox.run_python("import os\nresult = os.fork()", lambda name, args: (True, None))
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.error_type, "PermissionError", outcome.error)
        self.assertIn("not allowed in the sandbox", outcome.error)


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
