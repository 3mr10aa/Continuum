"""The engine's Design Automation submissions go through the one DA core (F-20).

Evidence, not claims. Each test drives the program's own submit path against the
deterministic FakeTransport and then reads the job record it left on disk, so what is
asserted is what a person would find in `runs/<run_id>/da/<n>/job.json`.

The defect these tests exist for: the program used to POST a WorkItem straight
through the transport, which retried a 5xx (a retry is a second WorkItem), kept no
record of the attempt, and left nothing to recover from after a crash.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from continuum_mcp.da_core import SUBMISSION_ATTEMPTED, Job, record_service_status
from continuum_mcp.programs.autodesk.tools import da as DA
from continuum_mcp.programs.autodesk.tools import pipelines as P
from continuum_mcp.programs.autodesk.tools.aps import APS, FakeTransport, Response

TOOLS_DIR = Path(__file__).resolve().parents[1] / "continuum_mcp" / "programs" / "autodesk" / "tools"
PRESIGNED = ("https://dasprod-store.s3.us-east-1.amazonaws.com/workItem/ABC/out.dwg"
             "?X-Amz-Expires=3600&X-Amz-Signature=deadbeef&X-Amz-Security-Token=FwoGZXIvYXdzEBYaD")


class Recorder(FakeTransport):
    """FakeTransport that answers the WorkItem POST itself, counts it, and can read the
    job record at the instant the request is in flight."""

    def __init__(self, post_status=200, post_statuses=None, record_path=None):
        super().__init__()
        self.post_status = post_status
        self.post_statuses = list(post_statuses or [])
        self.record_path = record_path
        self.posts = 0
        self.seen_at_post = []

    def request(self, method, url, headers=None, body=None, timeout=120):
        if method == "POST" and url.endswith("/workitems"):
            self.posts += 1
            if self.record_path and Path(self.record_path).exists():
                self.seen_at_post.append(json.loads(Path(self.record_path).read_text(encoding="utf-8")))
            status = self.post_statuses.pop(0) if self.post_statuses else self.post_status
            if status != 200:
                return Response(status, b'{"error": "upstream"}')
        return super().request(method, url, headers, body, timeout)


class DaRecordTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="da-home-")
        self.env = patch.dict(os.environ, {"AUTODESK_MCP_HOME": self.home}, clear=False)
        self.env.start()
        self.run = P.Run("test")

    def tearDown(self):
        self.env.stop()

    def record_path(self, n=1):
        return Path(self.run.dir) / "da" / ("%02d" % n) / "job.json"

    def test_the_record_is_written_and_the_attempt_noted_before_the_post(self):
        transport = Recorder(record_path=self.record_path())
        wid, job = DA.submit(APS(transport), self.run, "nick.Activity+prod",
                             {"inputFile": {"url": "https://example.invalid/in.dwg"}})
        self.assertEqual(transport.posts, 1)
        self.assertEqual(str(job.path), str(self.record_path()))

        at_post = transport.seen_at_post[0]
        # The record says unknown before the bytes leave: what is on disk at the
        # moment of the POST is SUBMISSION_UNKNOWN, so a `cat job.json` after a kill
        # tells the truth without anything having to reconcile it first.
        self.assertEqual(at_post["state"], "SUBMISSION_UNKNOWN")
        self.assertIn(SUBMISSION_ATTEMPTED, [n["text"] for n in at_post["notes"]])
        self.assertIsNone(at_post["workitem"]["id"])

        stored = Job.load(str(job.path))
        self.assertEqual(stored.data["state"], "SUBMITTED")
        self.assertEqual(stored.workitem_id(), wid)
        self.assertEqual([h["state"] for h in stored.data["state_history"]],
                         ["PREPARED", "SUBMISSION_UNKNOWN", "SUBMITTED"])

    def test_a_5xx_is_not_retried_and_is_submission_unknown(self):
        transport = Recorder(post_status=502, record_path=self.record_path())
        with self.assertRaises(DA.SubmissionUnknown) as raised:
            DA.submit(APS(transport), self.run, "nick.Activity+prod", {})
        self.assertEqual(transport.posts, 1, "a 5xx POST must not be sent twice")
        stored = Job.load(str(self.record_path()))
        self.assertEqual(stored.data["state"], "SUBMISSION_UNKNOWN")
        self.assertEqual(stored.data["workitem"]["ambiguous_response"]["status"], 502)
        self.assertIn("Do not resubmit", raised.exception.instruction)
        self.assertEqual(raised.exception.record, str(self.record_path()))

    def test_a_429_is_retried_and_submits_once(self):
        transport = Recorder(post_statuses=[429], record_path=self.record_path())
        wid, job = DA.submit(APS(transport), self.run, "nick.Activity+prod", {})
        self.assertEqual(transport.posts, 2, "a 429 created nothing and may be retried")
        stored = Job.load(str(job.path))
        self.assertEqual(stored.data["state"], "SUBMITTED")
        self.assertEqual(stored.workitem_id(), wid)

    def test_stored_arguments_keep_no_signed_query(self):
        transport = Recorder()
        _, job = DA.submit(APS(transport), self.run, "nick.Activity+prod",
                           {"result": {"verb": "put", "url": PRESIGNED}})
        stored = Job.load(str(job.path)).data["arguments"]["result"]["url"]
        self.assertTrue(stored.startswith("https://dasprod-store.s3.us-east-1.amazonaws.com/workItem/ABC/out.dwg"))
        self.assertNotIn("X-Amz-Signature", stored)
        self.assertNotIn("FwoGZXIvYXdzEBYaD", stored)
        self.assertNotIn("3600", stored)

    def test_the_service_answer_lands_on_the_same_record(self):
        transport = Recorder()
        _, job = DA.submit(APS(transport), self.run, "nick.Activity+prod", {})
        DA.finish(job, "success")
        stored = Job.load(str(job.path))
        self.assertEqual(stored.data["state"], "TERMINAL")
        self.assertEqual(stored.data["workitem"]["service_status"], "success")

    def test_a_polling_timeout_is_a_note_not_a_verdict(self):
        transport = Recorder()
        _, job = DA.submit(APS(transport), self.run, "nick.Activity+prod", {})
        DA.finish(job, "timeoutWaiting")
        stored = Job.load(str(job.path))
        self.assertEqual(stored.data["state"], "SUBMITTED")
        self.assertTrue(any("timeoutWaiting" in n["text"] for n in stored.data["notes"]))

    def test_a_record_left_prepared_with_the_note_loads_as_unknown(self):
        transport = Recorder()
        _, job = DA.submit(APS(transport), self.run, "nick.Activity+prod", {})
        # what a kill between the note and the POST leaves behind
        job.data["state"] = "PREPARED"
        job.data["state_history"] = job.data["state_history"][:1]
        job.save()
        self.assertEqual(Job.load(str(job.path)).data["state"], "SUBMISSION_UNKNOWN")

    def test_the_program_has_one_submission_path(self):
        sources = {p.name: p.read_text(encoding="utf-8") for p in TOOLS_DIR.glob("*.py")}
        posts = [(name, line.strip()) for name, text in sources.items()
                 for line in text.splitlines() if "post_workitem(" in line
                 and not line.strip().startswith("def ")]
        legacy = [name for name, text in sources.items() if "submit_workitem" in text]
        self.assertEqual([name for name, _ in posts], ["da.py"], posts)
        self.assertEqual(legacy, [], "the unrecorded submit path must be gone")

    def test_the_extract_pipeline_leaves_a_record_behind(self):
        dwg = Path(self.home) / "drawing.dwg"
        dwg.write_bytes(b"PK\x03\x04not-a-real-dwg")
        # The extractor writes the file's own unit into entities.json, and the pipeline refuses an
        # extract that carries none instead of calling the numbers millimetres. The fake therefore
        # has to answer with the unit the real script writes, or it is faking an extract that
        # cannot happen.
        transport = FakeTransport()
        transport.workitem_outputs = {"JxExtractEntities": {
            "entities": json.dumps({"insunits": 4, "entities": []}).encode()}}
        result = P.dwg_extract(APS(transport), str(dwg))
        record = Path(self.home) / "runs" / result["run"] / "da" / "01" / "job.json"
        self.assertTrue(record.exists(), record)
        stored = Job.load(str(record))
        self.assertEqual(stored.data["state"], "TERMINAL")
        self.assertEqual(stored.data["workitem"]["service_status"], "success")
        self.assertEqual(stored.data["input"]["local_name"], "input.dwg")
        self.assertTrue(stored.data["input"]["sha256"])


if __name__ == "__main__":
    unittest.main()
