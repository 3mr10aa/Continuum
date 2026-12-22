"""The one Design Automation core: the job record and the single submission path.

Why this file exists (audit finding F-20). The write-ahead job record that made the
console client trustworthy lived only in `client/adsk_da_client.py`, and the engine's
own Design Automation tools submitted WorkItems without it: no record of the attempt,
a transport that retried a POST on 5xx (which may already have created a WorkItem),
and after a crash nothing but a lesson line. Two implementations of the one dangerous
step is the defect. This module is the one implementation, and both sides import it:
the engine's Autodesk program (`programs/autodesk/tools/da.py`) and the standalone
console client (`client/adsk_da_client.py`).

What it enforces, and where each rule came from:

* The record is written before the POST, and every transition is persisted with a
  time and a reason before the next network call.
* `submit_once` notes "submission attempted" and only then sends. A process killed
  between those two lines leaves a record that loads as SUBMISSION_UNKNOWN, never
  PREPARED (`Job.reconcile`).
* One POST. A caller may retry a 429, which created nothing. A 5xx, a timeout or any
  other ambiguous answer is SUBMISSION_UNKNOWN, and recovery is looking the WorkItem
  up by its JobTag - not sending a second one.
* Nothing stored carries a credential: bearer tokens, signed-URL queries and session
  tokens are stripped before a note, an argument set or a report body is written.

It imports nothing outside the standard library and nothing from the rest of the
application, because the standalone client imports it from a plain checkout with no
packages installed. Keep it that way: an import added here becomes a dependency of
the client too.
"""

import hashlib
import json
import os
import re
import uuid
from datetime import datetime, timezone

#: Version of the record format this module writes. Bumped when a field changes meaning.
RECORD_VERSION = "1.1.0"

#: The exact note `submit_once` writes immediately before the POST, and the only
#: evidence on disk that a WorkItem may exist.
SUBMISSION_ATTEMPTED = "submission attempted"

STATES = [
    "PREPARED",
    "SUBMISSION_UNKNOWN",
    "SUBMITTED",
    "POLLING",
    "TERMINAL",
    "VERDICT_UNAVAILABLE",
    "ABANDONED",
]

# Legal transitions. Anything else raises rather than being written.
LEGAL = {
    # Aligned 2026-12-07 to adskhub/jobrecord.py ALLOWED in the other account's tree
    # (adskhub-7eb607c). Theirs is stricter than the first version: an unknown
    # submission may only move forward by reconciliation, never be abandoned, and
    # a job cannot be abandoned from PREPARED or from VERDICT_UNAVAILABLE.
    "PREPARED": {"SUBMISSION_UNKNOWN", "SUBMITTED"},
    "SUBMISSION_UNKNOWN": {"SUBMITTED"},
    "SUBMITTED": {"POLLING", "TERMINAL", "VERDICT_UNAVAILABLE", "ABANDONED"},
    "POLLING": {"POLLING", "TERMINAL", "VERDICT_UNAVAILABLE", "ABANDONED"},
    "TERMINAL": {"VERDICT_UNAVAILABLE"},
    "VERDICT_UNAVAILABLE": set(),
    "ABANDONED": set(),
}

#: Service statuses after which a WorkItem will not change again.
TERMINAL_STATUSES = {
    "success",
    "cancelled",
    "failedLimitProcessingTime",
    "failedDownload",
    "failedInstructions",
    "failedUpload",
    "failedUploadOptional",
}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


REDACTED = "[redacted]"

# Aligned 2026-12-07 to adskhub/redact.py in the other account's tree (266607c):
# the same ordered patterns, because their first real WorkItem had a provider
# error body echo the bearer token back. Anything stored keeps its shape and
# loses the secret: a report is evidence, a signature in it is not.
_REDACT = (
    re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=\-]+", re.IGNORECASE),
    re.compile(r"(Basic\s+)[A-Za-z0-9+/=]+", re.IGNORECASE),
    re.compile(r"(access_token=)[^&\s\"']+", re.IGNORECASE),
    re.compile(r"(X-Amz-Signature=)[A-Fa-f0-9]+"),
    re.compile(r"(X-Amz-Credential=)[^&\s\"']+"),
    re.compile(r"(X-Amz-Security-Token=)[^&\s\"']+"),
    re.compile(r"(Signature=)[A-Za-z0-9%+/=]+"),
    re.compile(r"(signedUrl\"?\s*[:=]\s*\"?)[^\s\"',]+", re.IGNORECASE),
)

# 2026-12-09: a presigned link is a credential in its own right, so a URL that gets
# stored keeps its address and loses its query whole. Replacing the token and the
# signature left the shape of a live link in stored reports; the rule now is
# scheme, host and path, with a marker where the query was so a reader knows
# something was removed.
_URL_WITH_QUERY = re.compile(r"(https?://[^\s\"'<>?#]+)\?[^\s\"'<>#]*")
QUERY_STRIPPED = "?[query stripped]"


def redact(value):
    """Strip credentials, and every URL query, from anything that gets stored."""
    out = "" if value is None else str(value)
    for pattern in _REDACT:
        out = pattern.sub(lambda m: m.group(1) + REDACTED, out)
    out = _URL_WITH_QUERY.sub(lambda m: m.group(1) + QUERY_STRIPPED, out)
    return out


def redact_obj(value):
    """`redact` applied through a structure: the form a WorkItem's arguments take."""
    if isinstance(value, dict):
        return {k: redact_obj(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_obj(v) for v in value]
    if isinstance(value, str):
        return redact(value)
    return value


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


class Job:
    """The on-disk job record. Written before any POST; every transition is
    persisted with its reason and time before the next network call."""

    def __init__(self, path, data):
        self.path = path
        self.data = data

    @classmethod
    def create(cls, outdir, engine="", activity="", appbundle="", input_path=None,
               arguments=None, outputs=None, local_name="input.dwg",
               writer=RECORD_VERSION):
        """Write a PREPARED record. `input_path` is the one file the job sends when
        there is one; `arguments` is the WorkItem argument set for jobs whose inputs
        are not a single drawing (stored redacted: a presigned URL is a credential)."""
        os.makedirs(outdir, exist_ok=True)
        job = {
            "job_id": "job-" + uuid.uuid4().hex[:16],
            "client_version": writer,
            "created_at": now(),
            "state": "PREPARED",
            "state_history": [],
            "resubmit_permitted": False,
            "engine": engine,
            "activity_id": activity,
            "appbundle": appbundle,
            "input": (
                {
                    "path": os.path.abspath(input_path),
                    "bytes": os.path.getsize(input_path),
                    "sha256": sha256_file(input_path),
                    "local_name": local_name,
                }
                if input_path
                else None
            ),
            "arguments": redact_obj(arguments) if arguments is not None else None,
            "outputs": outputs or {},
            "workitem": {
                "id": None,
                "submitted_at": None,
                "last_poll_at": None,
                "polls": 0,
                "service_status": None,
                "report_url": None,
                "report_fetched_at": None,
                "report_path": None,
            },
            "artefacts": [],
            "verdict": {
                "service_state": None,
                "operation_verdict": None,
                "evidence": [],
                "defect": None,
            },
            "notes": [],
        }
        path = os.path.join(outdir, "job.json")
        j = cls(path, job)
        j.transition("PREPARED", "record written before any network call")
        return j

    @classmethod
    def load(cls, path):
        with open(path, encoding="utf-8") as f:
            job = cls(path, json.load(f))
        job.reconcile()
        return job

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def transition(self, new_state, reason):
        cur = self.data["state"]
        if new_state != cur and new_state not in LEGAL.get(cur, set()):
            raise SystemExit(
                "illegal transition %s -> %s (%s)" % (cur, new_state, reason)
            )
        self.data["state"] = new_state
        self.data["state_history"].append(
            {"state": new_state, "at": now(), "reason": reason}
        )
        self.save()

    def note(self, text):
        self.data.setdefault("notes", []).append({"at": now(), "text": redact(text)})
        self.save()

    def submission_attempted(self):
        return any(
            isinstance(n, dict) and n.get("text") == SUBMISSION_ATTEMPTED
            for n in self.data.get("notes") or []
        )

    def reconcile(self):
        """A record that says a submission was attempted is never read as PREPARED.

        `submit_once` writes the note and only then POSTs, so a process killed
        between the two leaves PREPARED on disk while a WorkItem may already exist.
        Loading is the first moment that record is read again, so the promotion
        happens here and is persisted: PREPARED -> SUBMISSION_UNKNOWN is a legal
        transition (LEGAL), and SUBMISSION_UNKNOWN is the state whose recovery
        instruction is "do not resubmit". Returns True when the state was promoted.
        """
        if self.data.get("state") != "PREPARED" or not self.submission_attempted():
            return False
        self.transition(
            "SUBMISSION_UNKNOWN",
            "loaded with a %r note: the POST may have reached the service"
            % SUBMISSION_ATTEMPTED,
        )
        return True

    def workitem_id(self):
        return (self.data.get("workitem") or {}).get("id")


def submit_once(job, post):
    """Note the attempt, send exactly once, and record what came back.

    `post()` performs the single POST and returns `(status, payload)`. It may retry a
    429 (nothing was created); it must not retry anything else, because a 5xx, a
    timeout or a dropped connection may have created the WorkItem already.

    Returns `{"submitted", "state", "status", "workitem_id", "error"}`. Nothing here
    raises on a service answer: an ambiguous answer is a state, not an exception, and
    the record is what carries it.
    """
    job.note(SUBMISSION_ATTEMPTED)
    # The record says UNKNOWN before the bytes leave, not after the answer (F-19).
    # The note alone is enough for a reader that knows the rule and calls
    # reconcile(); it is not enough for `cat job.json`, which is how the artefact is
    # judged. Written and flushed here, so the file on disk tells the truth to any
    # reader at every instant. reconcile() stays as the safety net for a record whose
    # note was written by an older build.
    job.transition(
        "SUBMISSION_UNKNOWN",
        "POST about to be sent: the outcome is unknown until the service answers",
    )
    try:
        status, payload = post()
    except Exception as error:  # network error: we do not know whether it landed
        job.transition("SUBMISSION_UNKNOWN", "POST raised %s" % type(error).__name__)
        return {"submitted": False, "state": "SUBMISSION_UNKNOWN", "status": None,
                "workitem_id": None, "error": redact(error)}

    if status in (200, 201) and isinstance(payload, dict) and payload.get("id"):
        job.data["workitem"]["id"] = payload["id"]
        job.data["workitem"]["submitted_at"] = now()
        job.transition("SUBMITTED", "service returned a WorkItem id")
        return {"submitted": True, "state": "SUBMITTED", "status": status,
                "workitem_id": payload["id"], "error": None}

    job.data["workitem"]["ambiguous_response"] = {
        "status": status,
        "body": redact(json.dumps(payload, ensure_ascii=False, default=str)),
    }
    job.transition("SUBMISSION_UNKNOWN", "POST returned HTTP %s without an id" % status)
    return {"submitted": False, "state": "SUBMISSION_UNKNOWN", "status": status,
            "workitem_id": None, "error": None}


def record_service_status(job, status):
    """Record what the service said about the WorkItem, on the same record.

    A terminal status moves the record to TERMINAL; anything else is a note, so a
    polling timeout is visible as a timeout and not as a verdict. No verdict is
    invented here: what the artefacts prove is the caller's question.
    """
    if not job:
        return None
    job.data["workitem"]["service_status"] = status
    job.data["workitem"]["last_poll_at"] = now()
    if status in TERMINAL_STATUSES:
        job.transition("TERMINAL", "service status %s" % status)
    elif status:
        job.note("service status %s when polling stopped" % status)
    return status


def recovery_instruction(job):
    """What to do about this record, in one sentence a person can act on.

    The same text reaches a person from the client's `recover` command and from the
    engine's failure message, so there is one answer rather than two.
    """
    state = job.data.get("state")
    if state == "SUBMISSION_UNKNOWN":
        return (
            "Do not resubmit. Look in the APS account for a WorkItem carrying "
            "JobTag=%s (the tag is sent as a WorkItem argument and echoed into the "
            "marker log). If one exists, set workitem.id in this file by hand and "
            "run: poll --job %s. If none exists after the account is checked, "
            "record ABANDONED and start a new job with a new job id."
            % (job.data.get("job_id"), job.path)
        )
    if state in ("SUBMITTED", "POLLING"):
        return "Run: poll --job %s" % job.path
    if state == "TERMINAL":
        return "Run: verdict --job %s" % job.path
    return "No recovery action applies to state %s" % state
