"""Asking whether a pid is alive must never be an instruction to end it.

On Windows `os.kill(pid, 0)` is `TerminateProcess(pid, 0)`, and 0 is CTRL_C_EVENT: the question
arrives as a console Ctrl-C to the process group. The engine asked it about itself from the state
file an earlier run left behind, and the Windows suite lost its own shell to it.

The Windows branch is exercised here with a stand-in for kernel32, because the branch that only
runs on one operating system is the branch nobody checks until it breaks a machine.
"""
from __future__ import annotations

import ctypes
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp import proc  # noqa: E402


class FakeKernel32:
    """OpenProcess / GetExitCodeProcess / CloseHandle, recording every call."""

    def __init__(self, handle=4242, exit_code=proc.STILL_ACTIVE, opens=True, reads=True):
        self.handle, self.exit_code, self.opens, self.reads = handle, exit_code, opens, reads
        self.calls = []

    def OpenProcess(self, access, inherit, pid):
        self.calls.append(("OpenProcess", access, pid))
        return self.handle if self.opens else 0

    def GetExitCodeProcess(self, handle, pointer):
        self.calls.append(("GetExitCodeProcess", handle))
        if not self.reads:
            return 0
        pointer._obj.value = self.exit_code
        return 1

    def CloseHandle(self, handle):
        self.calls.append(("CloseHandle", handle))
        return 1

    def closed(self):
        return [call[1] for call in self.calls if call[0] == "CloseHandle"]


class WindowsLivenessTests(unittest.TestCase):
    def setUp(self):
        # ctypes.get_last_error() is what the ACCESS_DENIED branch reads. On POSIX it exists and
        # returns 0, which is not ERROR_ACCESS_DENIED - the honest default for these tests.
        self.saved_error = 0

    def alive(self, api):
        return proc.windows_pid_alive(1234, api=api)

    def test_the_windows_question_never_reaches_os_kill(self):
        """The defect, stated as a test: if this path calls os.kill, the engine kills itself."""
        def explode(*_a, **_k):
            raise AssertionError("the liveness check called os.kill on Windows")

        saved = os.kill
        os.kill = explode
        try:
            alive = self.alive(FakeKernel32())
        finally:
            os.kill = saved
        self.assertTrue(alive)
        self.assertNotIn("os.kill", str(proc.windows_pid_alive.__code__.co_names))

    def test_a_running_process_is_alive_and_its_handle_is_closed(self):
        api = FakeKernel32(exit_code=proc.STILL_ACTIVE)
        self.assertTrue(self.alive(api))
        self.assertEqual(api.closed(), [api.handle], "the handle was not closed")

    def test_a_finished_process_is_not_alive_and_its_handle_is_closed(self):
        api = FakeKernel32(exit_code=0)
        self.assertFalse(self.alive(api))
        self.assertEqual(api.closed(), [api.handle])

    def test_no_handle_is_only_absence_when_the_error_says_so(self):
        api = FakeKernel32(opens=False)
        self.assertFalse(self.alive(api), "a pid that cannot be opened was called alive")
        # And the opposite: another user's process answers ACCESS_DENIED, which means alive.
        saved = proc._last_error
        proc._last_error = lambda: proc.ERROR_ACCESS_DENIED
        try:
            self.assertTrue(self.alive(FakeKernel32(opens=False)),
                            "another user's live process was called dead")
        finally:
            proc._last_error = saved

    def test_a_failed_read_is_not_alive_and_the_handle_is_still_closed(self):
        api = FakeKernel32(reads=False)
        self.assertFalse(self.alive(api))
        self.assertEqual(api.closed(), [api.handle])


class PidAliveTests(unittest.TestCase):
    def test_this_process_is_alive_and_an_impossible_pid_is_not(self):
        self.assertTrue(proc.pid_alive(os.getpid()))
        self.assertFalse(proc.pid_alive(2 ** 31 - 1))

    def test_a_non_number_is_not_a_live_process(self):
        self.assertFalse(proc.pid_alive("not a pid"))
        self.assertFalse(proc.pid_alive(0))
        self.assertFalse(proc.pid_alive(-1))

    def test_the_reclaim_path_asks_this_question_and_not_signal_zero(self):
        """`local_runtime._reclaim` is where the second copy of the bug lived."""
        source = (Path(proc.__file__).resolve().parent
                  / "local_runtime" / "server.py").read_text(encoding="utf-8")
        self.assertIn("pid_alive(pid)", source, "the reclaim path no longer asks the shared question")
        # Signal 0 is the form that hurt: on Windows it is TerminateProcess with CTRL_C_EVENT.
        # A real signal on the stop path (15) is a different call and is not what this guards.
        for form in ("os.kill(pid, 0)", "os.kill(int(pid), 0)"):
            self.assertNotIn(form, source,
                             "the reclaim path went back to asking with signal 0")


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
