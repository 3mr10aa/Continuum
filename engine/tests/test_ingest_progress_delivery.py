"""An ingest must finish even when nobody is left to hear its progress.

The ingest runs in a worker thread and reports through a synchronous callback that hands the
report back to the client's event loop. If that loop is gone - the client disconnected, or a
caller drove the tool with a loop it had already finished with - the report has nowhere to go.
The work must not be shortened or killed by its own reporting, and the missing events must
leave a record instead of looking like the work simply stopped.
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.knowledge.ingestion import KnowledgeService
from continuum_mcp.progress_bridge import record_and_continue, sync_progress_from
from tests.test_phase4_contracts import FakeEmbedder, FakeStore


class FakeRunLog:
    def __init__(self):
        self.rows = []

    def append(self, row):
        self.rows.append(row)


class IngestProgressDeliveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.data = root / "data"
        self.data.mkdir()
        self.source = root / "notes.txt"
        self.source.write_text("one local source with enough words to chunk", encoding="utf-8")
        self.store = FakeStore()
        self.service = KnowledgeService(self.store, FakeEmbedder(), data_dir=self.data)

    async def test_a_live_loop_receives_every_report(self):
        seen = []

        async def report(value, total, message):
            seen.append(message)

        log = FakeRunLog()
        deliver = record_and_continue(
            sync_progress_from(asyncio.get_running_loop(), report), log, source="notes.txt")
        result = await asyncio.to_thread(self.service.ingest_file, self.source, progress=deliver)
        self.assertGreater(result["chunks_indexed"], 0)
        self.assertGreaterEqual(len(seen), 3, f"only {len(seen)} progress events were delivered")
        self.assertEqual(log.rows, [])

    async def test_a_closed_loop_does_not_shorten_the_ingest(self):
        closed = asyncio.new_event_loop()
        closed.close()

        async def report(value, total, message):  # pragma: no cover - never reached
            raise AssertionError("the report ran on a closed loop")

        log = FakeRunLog()
        deliver = record_and_continue(
            sync_progress_from(closed, report), log, source="notes.txt")
        result = await asyncio.to_thread(self.service.ingest_file, self.source, progress=deliver)
        self.assertGreater(result["chunks_indexed"], 0,
                           "the ingest was shortened because its progress could not be delivered")
        self.assertEqual(self.store.records["continuum_text"] != [], True,
                         "nothing was written to the store")
        self.assertEqual(len(log.rows), 1, "the undelivered progress was not recorded exactly once")
        self.assertEqual(log.rows[0]["event"], "progress_undelivered")
        self.assertIn("closed", log.rows[0]["reason"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
