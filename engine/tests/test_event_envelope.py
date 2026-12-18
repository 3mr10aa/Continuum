"""Every collected event carries the same envelope, written in one place.

Phase 1 of the blueprint starts here: an event that cannot be addressed cannot be deduplicated,
an event that cannot be grouped cannot be evidence for anything, and an event with no outcome is
a log line rather than an experience. The collector already redacted, fsynced and dated every
record; what it did not do was say which record this is, which action it belongs to, or how it
ended.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.collector import Collector  # noqa: E402

ENVELOPE = ("schema", "event_id", "ts", "kind", "session_id", "run_id", "correlation_id",
            "task_id", "outcome")


class EnvelopeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.collector = Collector(Path(self.temp.name) / "collector")

    def test_every_record_carries_the_whole_envelope(self):
        row = self.collector.record("reply", {"text": "hi"}, session_id="s1")
        for field in ENVELOPE:
            self.assertIn(field, row, f"the envelope has no {field}")
        self.assertEqual(row["schema"], Collector.SCHEMA)
        self.assertEqual(row["kind"], "reply")
        self.assertEqual(row["session_id"], "s1")

    def test_two_records_are_two_events(self):
        first = self.collector.record("reply", {"text": "one"})
        second = self.collector.record("reply", {"text": "two"})
        self.assertNotEqual(first["event_id"], second["event_id"],
                            "two records share one event id, so one of them cannot be addressed")

    def test_the_correlation_id_is_the_run_then_the_session_then_the_event(self):
        with_run = self.collector.record("reply", run_id="r1", session_id="s1")
        self.assertEqual(with_run["correlation_id"], "r1")
        with_session = self.collector.record("reply", session_id="s1")
        self.assertEqual(with_session["correlation_id"], "s1")
        alone = self.collector.record("reply")
        self.assertEqual(alone["correlation_id"], alone["event_id"],
                         "a record with nothing to group by is not grouped with anything else")
        explicit = self.collector.record("reply", run_id="r1", correlation_id="turn-7")
        self.assertEqual(explicit["correlation_id"], "turn-7")

    def test_an_outcome_is_not_assumed(self):
        row = self.collector.record("reply", {"text": "hi"})
        self.assertEqual(row["outcome"], "", "an unclassified event was given an outcome it did not earn")
        said = self.collector.record("reply", {"text": "hi"}, outcome="refusal")
        self.assertEqual(said["outcome"], "refusal")

    def test_a_payload_cannot_forge_the_envelope(self):
        row = self.collector.record("reply", {"event_id": "forged", "outcome": "success",
                                              "text": "hi"})
        self.assertNotEqual(row["event_id"], "forged")
        self.assertEqual(row["outcome"], "", "a payload gave itself an outcome")

    def test_the_envelope_survives_the_round_trip_to_disk(self):
        written = self.collector.record("reply", {"text": "hi"}, session_id="s1", outcome="success")
        read = [row for row in self.collector.read(session_id="s1") if row.get("event_id") == written["event_id"]]
        self.assertEqual(len(read), 1, "the record did not come back from the file")
        for field in ENVELOPE:
            self.assertEqual(read[0][field], written[field], f"{field} changed on the way to disk")


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
