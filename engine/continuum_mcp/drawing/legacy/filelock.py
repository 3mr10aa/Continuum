#!/usr/bin/env python3
"""One exclusive lock across processes, on Windows and on POSIX.

The project map and the plan records are read-modify-write files: two writers interleaving a read
and a write lose one of the two changes. `questions.py` serialised that with `fcntl.flock`, which
does not exist on Windows, so the module could not even be imported there - the server died at
import time on the only machine it is meant to run on.

Windows locks a byte range of an open file with `msvcrt.locking` instead. Both are advisory locks
held by the open file, released when it closes or when the process dies, which is the guarantee the
callers need: one writer inside the span, no writer left holding it after a crash.

Both platforms take the lock the same way here - try without blocking, sleep, retry until the
deadline - so the behaviour a caller sees is the same on both: it waits, and past the deadline it
raises LockTimeout rather than hanging for ever.
"""
import contextlib
import os
import time

if os.name == "nt":
    import msvcrt
else:
    import fcntl

POLL_SECONDS = 0.02
DEFAULT_TIMEOUT = 30.0


class LockTimeout(RuntimeError):
    """The lock could not be taken inside the caller's deadline."""


def _take(handle, timeout):
    deadline = None if timeout is None else time.time() + timeout
    while True:
        try:
            if os.name == "nt":
                # One byte at the start of the lock file. A region past the end of an empty file
                # is a legal lock on Windows, so the file needs no content.
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError as busy:
            if deadline is not None and time.time() >= deadline:
                raise LockTimeout("could not take " + str(getattr(handle, "name", "the lock")) +
                                  " within " + str(timeout) + "s: " + str(busy))
            time.sleep(POLL_SECONDS)


def _release(handle):
    if os.name == "nt":
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def exclusive(path, timeout=DEFAULT_TIMEOUT):
    """Hold the lock named by path for the span of the with-block."""
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    handle = open(path, "a+b")
    try:
        _take(handle, timeout)
        try:
            yield handle
        finally:
            _release(handle)
    finally:
        handle.close()


def platform():
    """Which primitive is in force, so a report can say what ran and what did not."""
    return "msvcrt.locking" if os.name == "nt" else "fcntl.flock"
