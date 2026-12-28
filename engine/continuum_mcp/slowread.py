"""Where a slow read is spending its time, sampled while it runs.

His plan reads in 71 to 115 seconds against a 120 second wait, and 97.5 of those seconds
sit inside `recognise` (run 52222598630, step 96: `read: Overall_Plan.dwg prims=25244` at
04:46:27, `plan: Overall_Plan.dwg counts=...` at 04:48:04). A 26,000-primitive drawing
taking a minute and a half is not the file being big: 26-3 reads 35,301 primitives in 2.2
seconds to open and 6.5 to recognise. Something in the recognition grows faster than the
drawing does, and guessing which loop it is has already cost three runs.

So the read samples its own stack while it runs. A thread reads the calling thread's frame
chain every 50 ms and keeps the leaf function of each sample; a read that ends under the
threshold says nothing and prints nothing, and the overhead is one frame walk per 50 ms -
nothing next to a 90 second loop. What it prints is the hot function with its file and
line, so the next change is aimed at a measured line instead of a suspicion.

This measures; it does not decide. A hot line here is a line to read, not a fix.
"""
from __future__ import annotations

import os
import sys
import threading
import time
import traceback

# A read under this many seconds is not slow enough to be worth a profile. Overridable so a
# local file can be sampled too: `CONTINUUM_SLOWREAD_SECS=1` profiles a 6 second read.
DEFAULT_SECS = 20.0
PERIOD = 0.05
TOP = 12


def _threshold() -> float:
    raw = os.environ.get("CONTINUUM_SLOWREAD_SECS")
    if not raw:
        return DEFAULT_SECS
    try:
        return float(raw)
    except ValueError:
        return DEFAULT_SECS


class _Sampler(threading.Thread):
    def __init__(self, thread_id: int):
        super().__init__(daemon=True, name="slowread")
        self.thread_id = thread_id
        self.samples: list[tuple[str, str, int]] = []
        self._done = threading.Event()

    def run(self) -> None:
        while not self._done.wait(PERIOD):
            frame = sys._current_frames().get(self.thread_id)
            if frame is None:
                continue
            # The frame a thread is in right now is the innermost one, which is what the thread
            # is spending its time on. Walking to the outermost frame would name the module and
            # say nothing, so the leaf is the sample and its caller is kept for context.
            self.samples.append((frame.f_code.co_filename, frame.f_code.co_name, frame.f_lineno))

    def finish(self) -> None:
        self._done.set()
        self.join(timeout=1.0)


class sampled:
    """Sample the current thread's stack for the duration of a `with` block."""

    def __init__(self, what: str):
        self.what = what
        self.started = 0.0
        self.sampler: _Sampler | None = None

    def __enter__(self):
        self.started = time.time()
        if _threshold() <= 0:
            return self
        self.sampler = _Sampler(threading.get_ident())
        self.sampler.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        elapsed = time.time() - self.started
        if self.sampler is None:
            return False
        self.sampler.finish()
        if elapsed < _threshold():
            return False
        self._report(elapsed)
        return False

    def _report(self, elapsed: float) -> None:
        samples = self.sampler.samples if self.sampler else []
        if not samples:
            print(f"profile: {self.what} took {elapsed * 1000:.0f} ms and was not sampled",
                  file=sys.stderr, flush=True)
            return
        counts: dict[tuple[str, str, int], int] = {}
        for key in samples:
            counts[key] = counts.get(key, 0) + 1
        print(f"profile: {self.what} took {elapsed * 1000:.0f} ms, {len(samples)} samples "
              f"every {PERIOD * 1000:.0f} ms", file=sys.stderr, flush=True)
        for (filename, name, line), count in sorted(counts.items(), key=lambda item: -item[1])[:TOP]:
            share = 100.0 * count / len(samples)
            print(f"profile: {share:5.1f}%  {name}  {filename}:{line}", file=sys.stderr, flush=True)
