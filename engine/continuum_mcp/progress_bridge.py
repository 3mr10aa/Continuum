"""Carrying a synchronous worker's progress to the client's event loop.

The ingest path runs in a worker thread (`asyncio.to_thread`) and reports progress through a
callback that must be synchronous. The report therefore crosses back to the event loop with
`run_coroutine_threadsafe`. Three things can go wrong there, and all three used to be silent:

* the loop is closed - the client went away, or a test drove the tool with a loop it had
  already finished with;
* the loop is running but the client never gets to the coroutine, so `future.result` waits
  until its timeout;
* the client's own progress handler raises (a cancelled request is the common one).

A report is not the work. So a failure to deliver one is raised here as a named error,
`ProgressDeliveryError`, and the caller decides: `record_and_continue` keeps the work going
and writes one line to the run log, so the work is never killed by its own reporting and the
missing events are never a mystery either.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
from typing import Any, Callable

ProgressCallback = Callable[[int, int, str], None]
AsyncProgress = Callable[..., Any]


class ProgressDeliveryError(RuntimeError):
    """A progress report did not reach the client's event loop.

    Named so it can never be mistaken for a failure of the work being reported on.
    """


def sync_progress_from(loop: asyncio.AbstractEventLoop, report: AsyncProgress, *,
                       timeout: float = 10.0) -> ProgressCallback:
    """Build the synchronous callback a worker thread calls to report progress.

    Raises `ProgressDeliveryError` when the report cannot be delivered, and lets the client's
    own `CancelledError` through unchanged so cancellation still means cancellation.
    """
    def deliver(value: int, total: int, message: str) -> None:
        # Checked before the coroutine exists: handing a coroutine to a dead loop leaves an
        # object nobody will ever await, and a warning in the worker thread is not a report.
        if loop.is_closed():
            raise ProgressDeliveryError(
                f"progress {value}/{total} was not delivered: the client's event loop is closed")
        if not loop.is_running():
            raise ProgressDeliveryError(
                f"progress {value}/{total} was not delivered: the client's event loop is not running")
        pending = report(value, total, message)
        try:
            future = asyncio.run_coroutine_threadsafe(pending, loop)
        except RuntimeError as exc:  # closed between the check and the hand-off
            pending.close()
            raise ProgressDeliveryError(
                f"progress {value}/{total} was not delivered: {exc}") from exc
        try:
            future.result(timeout=timeout)
        except concurrent.futures.TimeoutError as exc:
            future.cancel()
            raise ProgressDeliveryError(
                f"progress {value}/{total} was not delivered within {timeout:g}s") from exc
        except concurrent.futures.CancelledError as exc:
            # The client cancelled its own request. That is cancellation, not a delivery fault,
            # so it keeps its name: the ingest path already knows what to do with it.
            raise asyncio.CancelledError() from exc
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            raise ProgressDeliveryError(
                f"progress {value}/{total} failed in the client: {exc}") from exc

    return deliver


def record_and_continue(deliver: ProgressCallback, run_log: Any, *,
                        source: str = "ingest") -> ProgressCallback:
    """Wrap a delivery callback so the work survives a dead loop, and the gap is recorded once.

    The first failure is written to the run log as `progress_undelivered` with the reason; the
    work continues. Later failures are not written again, because a hundred identical rows say
    nothing a single one did not.
    """
    state = {"recorded": False}

    def report(value: int, total: int, message: str) -> None:
        try:
            deliver(value, total, message)
        except ProgressDeliveryError as exc:
            if not state["recorded"]:
                state["recorded"] = True
                try:
                    run_log.append({"event": "progress_undelivered", "source": source,
                                    "reason": str(exc)})
                except Exception:
                    pass  # a run log that cannot be written must not stop the work either

    return report
