"""The progress bridge: a report that cannot be delivered is named, never swallowed.

Why this file exists: an ingest that reports three progress events delivered one, in full-suite
order only, and the work looked like it had simply stopped. The cause that time was a test
fixture leak, not this bridge - but the reason it took a bisect to find is that a delivery
failure had no name and no record. These tests hold the bridge to that.
"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.progress_bridge import (ProgressDeliveryError, record_and_continue,
                                           sync_progress_from)


class FakeRunLog:
    def __init__(self):
        self.rows = []

    def append(self, row):
        self.rows.append(row)


class LiveLoopTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_live_loop_receives_every_report_in_order(self):
        seen = []

        async def report(value, total, message):
            seen.append((value, total, message))

        deliver = sync_progress_from(asyncio.get_running_loop(), report)
        await asyncio.to_thread(lambda: [deliver(i, 3, f"step {i}") for i in (1, 2, 3)])
        self.assertEqual(seen, [(1, 3, "step 1"), (2, 3, "step 2"), (3, 3, "step 3")])

    async def test_a_closed_loop_is_a_named_error_not_a_missing_event(self):
        loop = asyncio.new_event_loop()
        loop.close()

        async def report(value, total, message):  # never reached
            raise AssertionError("the report should not run on a closed loop")

        deliver = sync_progress_from(loop, report)
        with self.assertRaises(ProgressDeliveryError) as caught:
            deliver(2, 3, "Created embeddings")
        self.assertIn("2/3", str(caught.exception),
                      "the error does not say which report was lost")

    async def test_a_client_side_failure_is_a_named_error_carrying_the_reason(self):
        async def report(value, total, message):
            raise ValueError("the client hung up")

        deliver = sync_progress_from(asyncio.get_running_loop(), report)
        with self.assertRaises(ProgressDeliveryError) as caught:
            await asyncio.to_thread(deliver, 1, 3, "Extracted source text")
        self.assertIn("the client hung up", str(caught.exception))

    async def test_a_working_loop_leaves_no_record_behind(self):
        seen = []

        async def report(value, total, message):
            seen.append(value)

        log = FakeRunLog()
        deliver = record_and_continue(sync_progress_from(asyncio.get_running_loop(), report), log)
        await asyncio.to_thread(deliver, 1, 1, "done")
        self.assertEqual(seen, [1])
        self.assertEqual(log.rows, [], "a delivered report was recorded as undelivered")

    async def test_cancellation_is_not_relabelled(self):
        async def report(value, total, message):
            raise asyncio.CancelledError()

        deliver = sync_progress_from(asyncio.get_running_loop(), report)
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.to_thread(deliver, 1, 3, "Cancelled by the person")


class KeepWorkingTests(unittest.TestCase):
    def test_the_work_survives_a_dead_loop_and_the_gap_is_recorded_once(self):
        loop = asyncio.new_event_loop()
        loop.close()

        async def report(value, total, message):
            raise AssertionError("never reached")

        log = FakeRunLog()
        deliver = record_and_continue(sync_progress_from(loop, report), log, source="notes.txt")
        for value in (1, 2, 3):
            deliver(value, 3, f"step {value}")  # must not raise: the report is not the work
        self.assertEqual(len(log.rows), 1, "the gap was recorded %d times" % len(log.rows))
        self.assertEqual(log.rows[0]["event"], "progress_undelivered")
        self.assertEqual(log.rows[0]["source"], "notes.txt")
        self.assertIn("1/3", log.rows[0]["reason"])



if __name__ == "__main__":  # pragma: no cover
    unittest.main()
