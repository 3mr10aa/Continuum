"""Design Automation through the one DA core.

Every WorkItem this program submits goes through `continuum_mcp.da_core.submit_once`:
a job record written before the POST, one POST, and SUBMISSION_UNKNOWN instead of a
guess when the answer is ambiguous. The record lives with the run that caused it,
`runs/<run_id>/da/<n>/job.json`, so the run journal and the record are one trail.

Before this module (audit finding F-20) the program submitted straight through the
transport: a 5xx on the POST was retried, which can create a second WorkItem; no
record of the attempt was kept; and after a crash there was nothing to recover from
but a lesson line.

What this module does not do: decide what a run proved. The client's artefact verdict
(START/OK/END markers and a saved DWG) is about its own console activity; a Revit or
extract run proves itself from its own outputs. The record here carries the submission
and the service's answer, and the caller records the rest.
"""
from __future__ import annotations

from pathlib import Path

from ....da_core import Job, record_service_status, recovery_instruction, submit_once
from . import __version__

WRITER = "continuum-mcp autodesk " + __version__


class SubmissionUnknown(RuntimeError):
    """The POST may have created a WorkItem. Nothing here resubmits; the record says why."""

    def __init__(self, job, detail=""):
        self.job = job
        self.record = str(job.path)
        self.instruction = recovery_instruction(job)
        super().__init__(
            "submission outcome unknown (%s); the record is %s. %s"
            % (detail or "no id came back", self.record, self.instruction)
        )


def _record_dir(run) -> Path:
    """The next free record directory inside the run: da/01, da/02, ..."""
    base = Path(run.dir) / "da"
    base.mkdir(parents=True, exist_ok=True)
    n = len([p for p in base.iterdir() if p.is_dir()]) + 1
    d = base / ("%02d" % n)
    d.mkdir(parents=True, exist_ok=True)
    return d


def submit(aps, run, activity_qid: str, arguments: dict, engine: str = "",
           appbundle: str = "", input_path: str | None = None):
    """Submit one WorkItem with a record behind it. Returns (workitem_id, job)."""
    job = Job.create(
        str(_record_dir(run)),
        engine=engine,
        activity=activity_qid,
        appbundle=appbundle,
        input_path=input_path,
        arguments=arguments,
        writer=WRITER,
    )
    run.step("act", "da_record", job=job.data["job_id"], record=str(job.path),
             activity=activity_qid)
    outcome = submit_once(job, lambda: aps.post_workitem(activity_qid, arguments))
    run.step("act", "da_submission", job=job.data["job_id"], state=outcome["state"],
             workitem=outcome["workitem_id"], http=outcome["status"])
    if not outcome["submitted"]:
        raise SubmissionUnknown(job, outcome.get("error") or "HTTP %s" % outcome["status"])
    return outcome["workitem_id"], job


def finish(job, status):
    """Put the service's final answer on the same record. No verdict is invented."""
    return record_service_status(job, status)
