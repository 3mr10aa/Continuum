"""Whether a pid names a live process. The one place that question is asked.

It is one function because the question has two answers and only one of them is portable.

On POSIX, `os.kill(pid, 0)` is the liveness check: it sends no signal and the errno says whether
the process exists. On Windows it is not that at all. `os.kill` there is `TerminateProcess` with
the signal number as the exit code, so `os.kill(pid, 0)` asks the operating system to terminate
the process it was asked about - and CTRL_C_EVENT is 0, so it arrives as a console Ctrl-C to the
process group.

This file has been learned twice. `http_api._pid_alive` carries the lesson from the session file:
the old body was `os.kill(pid, 0)` and asking whether the engine was alive killed it. Then
`local_runtime._reclaim` was found with the same body, on the path that adopts a server an earlier
run left behind - and the Windows suite wrote its own pid into the state file, so the engine asked
about itself and took pytest's shell down with it.

The Windows question is asked with OpenProcess + GetExitCodeProcess, and the handle is closed on
every path. The kernel32 call is a parameter so the Windows branch can be exercised on any
platform with a stand-in, rather than being a branch nobody runs until it breaks a machine.
"""
from __future__ import annotations

import os

# Read once, and flippable in a test: the Windows branch is the one that hurt, and a branch that
# only runs on one operating system is a branch nobody checks.
_IS_WINDOWS = os.name == "nt"

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259
ERROR_ACCESS_DENIED = 5
ERROR_INVALID_PARAMETER = 87


def _kernel32():
    """The Windows API, loaded once. Only ever called on the Windows branch."""
    import ctypes
    from ctypes import wintypes

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.OpenProcess.restype = wintypes.HANDLE
    api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    api.GetExitCodeProcess.restype = wintypes.BOOL
    api.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    api.CloseHandle.restype = wintypes.BOOL
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    return api


def _last_error() -> int:
    """The error from the last failed call. A seam, because it does not exist off Windows."""
    import ctypes

    getter = getattr(ctypes, "get_last_error", None)
    return int(getter()) if getter is not None else 0


def windows_pid_alive(pid: int, api=None) -> bool:
    """The Windows answer, with the API injectable so it can be tested anywhere."""
    import ctypes

    api = api if api is not None else _kernel32()
    handle = api.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        # Absence of a handle is not absence of a process. A process owned by another user
        # answers ACCESS_DENIED, which means it is alive and must not be overwritten; only
        # INVALID_PARAMETER means the pid is gone.
        return _last_error() == ERROR_ACCESS_DENIED
    try:
        code = ctypes.c_ulong()
        if not api.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE
    finally:
        api.CloseHandle(handle)


def pid_alive(pid) -> bool:
    """Whether this pid names a live process, asked the way this platform answers it."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if _IS_WINDOWS:
        return windows_pid_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # The process exists and belongs to someone else.
        return True
    except OSError:
        return False
    return True
