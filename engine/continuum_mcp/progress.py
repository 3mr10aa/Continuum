"""What a long read is doing, written where the page can read it.

A drawing of 25,000 primitives takes 71 to 120 seconds to read on the machine this is built on,
and the page used to wait for it in silence behind one number. A person watching a blank page for
two minutes cannot tell a slow read from a hung one, and neither could the gate: the frame step
failed twice with nothing on the screen to say where the read had stopped.

So the read says what it is doing, in two places at once:

* a stage (`convert`, `read`, `walls`, `model`) with a count where a count exists, published as
  the work crosses each boundary and, inside the record loop, every `EVERY` records;
* the last thing it said, kept in a file under the data directory, keyed by the request the page
  sent. A file and not memory because the reader runs on the server's worker thread while the
  page polls over HTTP, and two threads reading one dict is a race the page would see as a
  stage that jumps backwards.

Nothing here decides when to give up. The cap belongs to the caller that waits, in one named
constant, and the message it prints names the stage this module last recorded - which is the
whole point of keeping it.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

#: How often the record loop reports inside one file. Small enough that a two-minute read shows
#: movement every couple of seconds, large enough that the reporting is not the work.
EVERY = 2000

#: The first write failure is said out loud, once: a report is not the work, but a report that
#: cannot be written and says nothing is worse than no report at all.
_said_why = False


def _directory() -> Path:
    """Where the records live: the data directory, beside the journal and the session."""
    root = os.environ.get("CONTINUUM_DATA_DIR") or os.path.join(
        os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Continuum", "data")
    folder = Path(root) / "progress"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _path(request: str) -> Path:
    safe = "".join(ch for ch in str(request or "") if ch.isalnum() or ch in "-_")[:80]
    return _directory() / (safe + ".json")


def publish(request: str, stage: str, count: int | None = None,
            total: int | None = None, note: str = "") -> None:
    """Record what the read is doing. Never raises: a report is not the work."""
    if not request:
        return
    record = {"request": request, "stage": stage, "count": count, "total": total,
              "note": note, "at": round(time.time(), 3)}
    global _said_why
    try:
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                             dir=str(_directory()), encoding="utf-8")
        try:
            json.dump(record, handle, ensure_ascii=False)
            handle.flush()
            # A rename onto a file another process has open fails on Windows, and the page polls
            # this very file once a second: the atomic write lost that race and the record was
            # never replaced, so the read reported `stage=unknown` for its whole 124 seconds
            # (run 52236527412, step 96). Three tries over a third of a second, then the file is
            # written in place: the page already treats an unparsable record as unreadable, so a
            # single half-written read is survivable and a record that never lands is not.
            placed = False
            for attempt in range(3):
                try:
                    os.replace(handle.name, _path(request))
                    placed = True
                    break
                except OSError:
                    if attempt == 2:
                        break
                    time.sleep(0.1)
            if not placed:
                with open(_path(request), "w", encoding="utf-8") as direct:
                    direct.write(json.dumps(record, ensure_ascii=False))
        finally:
            if not handle.closed:
                handle.close()
    except OSError as error:
        # Silence here is how a page shows a blank strip for a whole read and nobody can say why.
        # The engine's heartbeat said `stage=unknown` for 124 seconds of a real read (run
        # 52236527412, step 96) because this write had failed and the failure was swallowed.
        if not _said_why:
            _said_why = True
            print(f"geometry: progress could not be written to {_directory()}: {error}",
                  file=sys.stderr, flush=True)


def read(request: str) -> dict:
    """The last thing the read said, or a record that says nothing was said yet."""
    if not request:
        return {"request": "", "stage": "unknown", "count": None, "total": None,
                "note": "no request id was given, so there is no progress to read"}
    try:
        with open(_path(request), encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {"request": request, "stage": "unknown", "count": None, "total": None,
                "note": "this request has not reported a stage yet"}


def clear(request: str) -> None:
    """Forget a finished request, so the next read with the same id starts clean."""
    if not request:
        return
    try:
        os.unlink(_path(request))
    except OSError:
        pass


#: How often a read that is still going says so in the engine's own log. Five seconds is short
#: enough that a read which is climbing and a read which has stopped look different in one run,
#: and long enough that the line is not the work.
HEARTBEAT = 5.0


class heartbeat:
    """Print the read's stage and count every few seconds while it runs.

    The page gave up at 120 seconds on his plan and the engine had never said whether it was
    still reading or had stopped: `arrived` and `reading` were 58 ms apart and the next line was
    the answer. A count that climbs says the read is working and slow; a count frozen at one
    number says it is stuck, and the two need different fixes. This is the line that tells them
    apart, in the engine's own log, without asking the page to wait for anything.
    """

    def __init__(self, request: str, every: float | None = None):
        self.request = request
        self.every = HEARTBEAT if every is None else every
        self.started = time.time()
        self._done = threading.Event()
        self.thread: threading.Thread | None = None

    def __enter__(self):
        if not self.request or self.every <= 0:
            return self
        self.thread = threading.Thread(target=self._run, daemon=True, name="geometry-heartbeat")
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self._done.set()
        if self.thread is not None:
            self.thread.join(timeout=1.0)
        return False

    def _run(self) -> None:
        while not self._done.wait(self.every):
            elapsed = int((time.time() - self.started) * 1000)
            record = read(self.request)
            stage = record.get("stage") or "unknown"
            count = record.get("count")
            # The name of the count, so the number can be read without knowing the stages: the
            # record loop counts primitives, the model stage counts walls.
            name = "prims" if stage in ("convert", "open", "read") else (
                "walls" if stage == "walls" else "count")
            if stage == "recognise":
                name = "walls"
            said = "none" if count is None else str(count)
            print(f"geometry: progress stage={stage} {name}={said} elapsed={elapsed}ms",
                  file=sys.stderr, flush=True)
            if stage == "unknown" and elapsed <= int(self.every * 2000):
                # Said once, early: `unknown` means no record could be read, and the reader of
                # the log needs the folder to know whether the read is silent or the page is
                # looking somewhere else.
                print(f"geometry: progress folder {_directory()}", file=sys.stderr, flush=True)
