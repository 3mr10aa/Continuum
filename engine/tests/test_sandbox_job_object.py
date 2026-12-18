"""The Windows job object: the cap, the tree kill, and the handle that was never closed.

The probe measured it: parent 8036, grandchild 5408, kill the sandbox child, parent_alive false,
grandchild_alive true. `_kill` called `process.kill()` and nothing else off POSIX, so a program
that started a child of its own left it running. And `_windows_job` returned a string, so the job
handle it created was never closed - one leak per sandbox run, on the success path as well.

Both are the same object, so they are one class now, and the kernel32 calls are a parameter: the
Windows branch is exercised here with a stand-in instead of being a branch nobody runs until it
breaks a machine.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.agent import sandbox  # noqa: E402


class FakeKernel32:
    def __init__(self, create=True, set_info=True, assign=True, terminate=True):
        self.create, self.set_info, self.assign, self.terminate_ok = create, set_info, assign, terminate
        self.calls = []

    def CreateJobObjectW(self, _attrs, _name):
        self.calls.append(("CreateJobObjectW",))
        return 555 if self.create else 0

    def SetInformationJobObject(self, handle, _class, _info, _size):
        self.calls.append(("SetInformationJobObject", handle))
        return 1 if self.set_info else 0

    def AssignProcessToJobObject(self, job, process_handle):
        self.calls.append(("AssignProcessToJobObject", job, process_handle))
        return 1 if self.assign else 0

    def TerminateJobObject(self, job, code):
        self.calls.append(("TerminateJobObject", job, code))
        return 1 if self.terminate_ok else 0

    def CloseHandle(self, handle):
        self.calls.append(("CloseHandle", handle))
        return 1

    def names(self):
        return [call[0] for call in self.calls]

    def closes(self):
        return [call[1] for call in self.calls if call[0] == "CloseHandle"]


class FakeProcess:
    def __init__(self, handle=99, pid=4321):
        self._handle, self.pid = handle, pid
        self.killed = 0

    def kill(self):
        self.killed += 1


class JobObjectTests(unittest.TestCase):
    def test_a_job_that_is_set_up_is_assigned_and_the_handle_is_closable(self):
        api, process = FakeKernel32(), FakeProcess()
        status, job = sandbox._windows_job(process, 64 * 1024 * 1024, api=api)
        self.assertEqual(status, "job_object")
        self.assertIsNotNone(job)
        self.assertIn(("AssignProcessToJobObject", 555, 99), api.calls)
        job.close()
        self.assertEqual(api.closes(), [555])
        job.close()
        self.assertEqual(api.closes(), [555], "the handle was closed twice")

    def test_a_failed_setup_closes_the_handle_it_opened(self):
        for kwargs, expected in (({"set_info": False}, "SetInformationJobObject failed"),
                                 ({"assign": False}, "AssignProcessToJobObject failed")):
            api = FakeKernel32(**kwargs)
            status, job = sandbox._windows_job(FakeProcess(), 1024, api=api)
            self.assertIn(expected, status)
            self.assertIsNone(job)
            self.assertEqual(api.closes(), [555], f"{expected}: the handle was leaked")

    def test_no_job_is_created_when_create_fails(self):
        api = FakeKernel32(create=False)
        status, job = sandbox._windows_job(FakeProcess(), 1024, api=api)
        self.assertIn("CreateJobObject failed", status)
        self.assertIsNone(job)
        self.assertEqual(api.closes(), [])

    def test_a_process_without_a_handle_closes_the_job_it_cannot_use(self):
        api = FakeKernel32()
        status, job = sandbox._windows_job(FakeProcess(handle=0), 1024, api=api)
        self.assertIn("no process handle", status)
        self.assertIsNone(job)
        self.assertEqual(api.closes(), [555])

    def test_killing_terminates_the_job_and_the_process(self):
        """The grandchild: only the job knows about it."""
        api, process = FakeKernel32(), FakeProcess()
        _status, job = sandbox._windows_job(process, 1024, api=api)
        api.calls.clear()
        sandbox._kill(process, job)
        self.assertIn("TerminateJobObject", api.names(),
                      "the tree was not terminated: a grandchild would survive the kill")
        self.assertEqual(process.killed, 1)

    def test_closing_the_job_after_a_kill_releases_the_handle(self):
        api, process = FakeKernel32(), FakeProcess()
        _status, job = sandbox._windows_job(process, 1024, api=api)
        sandbox._kill(process, job)
        job.close()
        self.assertEqual(api.closes(), [555])

    def test_a_job_that_cannot_terminate_still_lets_the_process_be_killed(self):
        api, process = FakeKernel32(terminate=False), FakeProcess()
        _status, job = sandbox._windows_job(process, 1024, api=api)
        sandbox._kill(process, job)
        self.assertEqual(process.killed, 1, "a failed job kill stopped the direct kill")


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
