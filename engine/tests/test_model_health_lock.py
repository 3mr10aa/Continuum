"""model_health.json is read-modify-write, so two writers must not interleave.

The defect: `_record_model()` read the whole file, changed one row and wrote it back with no
lock. Two runs that finished at the same moment both read the map as it was, and the later write
dropped the earlier provider's row - so the record of which model ids answer 404 quietly forgot
half of what it had learned. The write also went through `except Exception: pass`, so a failure
was silent.

The read is slowed down here on purpose. Without a lock every thread reads the same snapshot and
one row survives; the sleep makes that happen every time instead of once in a while.
"""
from __future__ import annotations

import json
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp import http_api


class FakeLog:
    def __init__(self):
        self.rows = []

    def append(self, row):
        self.rows.append(row)


class FakeApp:
    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)
        self.run_log = FakeLog()


class ModelHealthLockTests(unittest.TestCase):
    def test_concurrent_writers_keep_every_row(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            app = FakeApp(tmp)
            real_read = http_api._read_health

            def slow_read(inner_app):
                data = real_read(inner_app)
                time.sleep(0.05)      # widen the window between reading and writing
                return data

            http_api._read_health = slow_read
            try:
                providers = [f"p{index}" for index in range(8)]
                threads = [threading.Thread(target=http_api._record_model,
                                            args=(app, name, "m", False, 404))
                           for name in providers]
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join(30)
            finally:
                http_api._read_health = real_read

            written = json.loads((Path(tmp) / "model_health.json").read_text(encoding="utf-8"))
            self.assertEqual(sorted(written), sorted(providers),
                             "a concurrent write lost a provider's row")
            self.assertEqual(app.run_log.rows, [], "a write failed and said nothing")

    def test_a_failed_write_is_logged_rather_than_swallowed(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            app = FakeApp(tmp)
            # A data_dir that is a file, not a directory: mkdir fails, so the write cannot happen.
            blocker = Path(tmp) / "blocked"
            blocker.write_text("not a directory", encoding="utf-8")
            app.data_dir = blocker
            http_api._record_model(app, "alpha", "m", True, 200)
            events = [row.get("event") for row in app.run_log.rows]
            self.assertIn("model_health_write_failed", events)


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
