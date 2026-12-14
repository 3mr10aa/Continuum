#!/usr/bin/env python3
"""adsk_da_client.py - a runnable client for the AutoCAD Design Automation route.

Written 2026-12-07 for Amr's Autodesk MCP line, to answer item 1 and item 2 of
the competing-implementation brief (0.3): submit a WorkItem, poll to a terminal
state, fetch artefacts, and keep service_state and operation_verdict as two
independent fields, recording a defect when they disagree.

Design rules this file obeys, and where each comes from:

  * A pass condition never reads stdout. The verdict is computed from
    downloaded artefacts: the marker log and the saved DWG. (brief v4, 5.5:
    "Autodesk does not document how console output is captured ... Never on
    stdout, and never on the engine's claim of success.")
  * The LISP handler is *error*, not vl-catch-all-apply. (brief v4, 5.5:
    measured; the vl-catch-all-apply wrapper hung for 62 seconds.)
  * No MASSPROP step anywhere. (brief v4, 5.5: five attempts, all silent for
    60 s, then killed.)
  * The script file holds setup and one load; logic lives in LISP. (brief v4, 5.5:
    a .scr cannot stop on error; each space feeds the next prompt.)
  * The job record is written to disk before the POST, and no code path in this
    file resubmits after an ambiguous failure. There is no --force, no --retry,
    no automatic second POST. (item 2 of 0.3.)
  * No secret is written to disk, printed, or logged. Credentials are read from
    the environment only.

Usage: see RUN.md. Summary:

  python3 adsk_da_client.py submit  --dwg input.dwg --outdir runs/r1 [--dry-run]
  python3 adsk_da_client.py poll    --job runs/r1/job.json
  python3 adsk_da_client.py verdict --job runs/r1/job.json
  python3 adsk_da_client.py recover --job runs/r1/job.json

States (the brief's set, unchanged):
  PREPARED, SUBMISSION_UNKNOWN, SUBMITTED, POLLING, TERMINAL,
  VERDICT_UNAVAILABLE, ABANDONED
"""

import argparse
import base64
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

CLIENT_VERSION = "0.1.1"

BASE = "https://developer.api.autodesk.com"
DA = BASE + "/da/us-east/v3"
AUTH_URL = BASE + "/authentication/v2/token"

# Scope set: token read/write, bucket create/read, DA code.
SCOPES = "code:all data:read data:write data:create bucket:create bucket:read"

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
    # (adskhub-7eb607c). Theirs is stricter than my first version: an unknown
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


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


# ---------------------------------------------------------------- job record


class Job:
    """The on-disk job record. Written before any POST; every transition is
    persisted with its reason and time before the next network call."""

    def __init__(self, path, data):
        self.path = path
        self.data = data

    @classmethod
    def create(cls, outdir, args):
        os.makedirs(outdir, exist_ok=True)
        job = {
            "job_id": "job-" + uuid.uuid4().hex[:16],
            "client_version": CLIENT_VERSION,
            "created_at": now(),
            "state": "PREPARED",
            "state_history": [],
            "resubmit_permitted": False,
            "engine": args.engine,
            "activity_id": args.activity,
            "appbundle": args.appbundle,
            "input": {
                "path": os.path.abspath(args.dwg),
                "bytes": os.path.getsize(args.dwg),
                "sha256": sha256_file(args.dwg),
                "local_name": "input.dwg",
            },
            "outputs": {
                "dwg_local_name": "out.dwg",
                "marker_local_name": "aa_markers.log",
            },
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
            return cls(path, json.load(f))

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
        self.data["notes"].append({"at": now(), "text": redact(text)})
        self.save()


# ---------------------------------------------------------------------- http


OSS_REGION = None  # set from --region / APS_REGION; OSS v2 wants x-ads-region


def http(method, url, token=None, body=None, headers=None, raw=False, timeout=120):
    hdrs = dict(headers or {})
    if token:
        hdrs["Authorization"] = "Bearer " + token
    if OSS_REGION and "/oss/v2" in url:
        hdrs.setdefault("x-ads-region", OSS_REGION)
    data = None
    if body is not None:
        if isinstance(body, (dict, list)):
            data = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        elif isinstance(body, bytes):
            data = body
        else:
            data = body.encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            payload = r.read()
            status = r.status
            hdrs_out = dict(r.headers)
    except urllib.error.HTTPError as e:
        payload = e.read()
        status = e.code
        hdrs_out = dict(e.headers)
    if raw:
        return status, hdrs_out, payload
    text = payload.decode("utf-8", "replace")
    try:
        return status, hdrs_out, json.loads(text) if text.strip() else None
    except json.JSONDecodeError:
        return status, hdrs_out, text


def get_token():
    """Two-legged token. Client id and secret come from the environment and are
    never written to disk, printed, or included in any artefact."""
    cid = os.environ.get("APS_CLIENT_ID")
    secret = os.environ.get("APS_CLIENT_SECRET")
    if not cid or not secret:
        raise SystemExit(
            "missing credentials: set APS_CLIENT_ID and APS_CLIENT_SECRET in the "
            "environment. Nothing was sent and nothing was written."
        )
    basic = base64.b64encode(("%s:%s" % (cid, secret)).encode()).decode()
    body = urllib.parse.urlencode(
        {"grant_type": "client_credentials", "scope": SCOPES}
    ).encode()
    status, _, payload = http(
        "POST",
        AUTH_URL,
        body=body,
        headers={
            "Authorization": "Basic " + basic,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    if status != 200 or not isinstance(payload, dict) or "access_token" not in payload:
        raise SystemExit("token request failed: HTTP %s (%s)" % (status, payload))
    return payload["access_token"]


def ensure_bucket(token, bucket):
    status, _, payload = http("GET", "%s/oss/v2/buckets/%s/details" % (BASE, bucket), token)
    if status == 200:
        return
    body = {"bucketKey": bucket, "policyKey": "transient"}
    # OSS v2 requires a region on bucket creation; which one an app is provisioned
    # for is not discoverable before the call, so the documented values are tried
    # in order and the first one that creates the bucket is kept for every later
    # OSS call in this process.
    global OSS_REGION
    attempts = [OSS_REGION] if OSS_REGION else [None, "EMEA", "US"]
    last = None
    for region in attempts:
        OSS_REGION = region
        status, _, payload = http("POST", BASE + "/oss/v2/buckets", token, body)
        if status in (200, 409):
            return
        last = (status, payload)
        if status != 400 or "region" not in str(payload).lower():
            break
    raise SystemExit("bucket create failed: HTTP %s (%s)" % last)


def upload_object(token, bucket, key, path):
    """Signed S3 upload: ask for one URL, PUT the bytes, then complete the upload
    with the uploadKey. (OSS reference: signeds3upload GET/POST.)

    Measured 2026-12-07: an object key that contains "/" must be percent-encoded
    as %2F. Sent raw, the same call answers 404 "the requested resource does not
    exist" for every region, which reads like a missing bucket and is not one.
    """
    q = urllib.parse.urlencode({"minutesExpiration": 10})
    status, _, payload = http(
        "GET",
        "%s/oss/v2/buckets/%s/objects/%s/signeds3upload?%s"
        % (BASE, bucket, urllib.parse.quote(key, safe=""), q),
        token,
    )
    if status != 200:
        raise SystemExit("signeds3upload failed: HTTP %s (%s)" % (status, payload))
    url = payload["urls"][0]
    upload_key = payload["uploadKey"]
    with open(path, "rb") as f:
        data = f.read()
    status, _, _ = http(
        "PUT", url, body=data, headers={"Content-Type": "application/octet-stream"}
    )
    if status not in (200, 201):
        raise SystemExit("S3 PUT failed: HTTP %s" % status)
    status, _, payload = http(
        "POST",
        "%s/oss/v2/buckets/%s/objects/%s/signeds3upload"
        % (BASE, bucket, urllib.parse.quote(key, safe="")),
        token,
        {"uploadKey": upload_key},
    )
    if status not in (200, 201):
        raise SystemExit("upload completion failed: HTTP %s (%s)" % (status, payload))


def signed_url(token, bucket, key, access, minutes=60):
    """A signed OSS url, the form a WorkItem argument takes.

    Aligned 2026-12-07 to adskhub/adapters/console.py `_signed` in the other
    account's tree: POST .../signed?access=Read|Write, not the S3-presigned
    signeds3download form my first version used. Theirs is the measured one.
    """
    assert access in ("Read", "Write")
    status, _, payload = http(
        "POST",
        "%s/oss/v2/buckets/%s/objects/%s/signed?access=%s&useCdn=false"
        % (BASE, bucket, urllib.parse.quote(key, safe=""), access),
        token,
        {"minutesExpiration": minutes, "singleUse": False},
    )
    if status != 200:
        raise SystemExit("signed url (%s) failed: HTTP %s (%s)" % (access, status, payload))
    url = str((payload or {}).get("signedUrl") or "")
    if not url:
        raise SystemExit("the storage service returned no signed %s url for %s" % (access, key))
    return url


# -------------------------------------------------------------- DA entities


def ensure_activity(token, activity_id, engine, appbundle, marker_name, dwg_name):
    """Create the Activity if it is absent.

    The console job needs no DLL: the .scr and the .lsp are inputs, so /al is
    omitted when no appbundle is named. When one is named (the mass-report route
    in 03-mass-report), it is loaded with /al, which is the documented pattern.
    """
    cmd = '$(engine.path)\\accoreconsole.exe /i "$(args[InputFile].path)"'
    if appbundle:
        cmd += ' /al "$(appbundles[%s].path)"' % appbundle
    cmd += ' /s "$(args[Script].path)"'
    body = {
        "id": activity_id,
        "description": "adsk_da_client: console job with an artefact-based verdict",
        "engine": engine,
        "commandLine": [cmd],
        "parameters": {
            "InputFile": {"verb": "get", "localName": "input.dwg", "required": True},
            "Script": {"verb": "get", "localName": "job.scr", "required": True},
            "Lisp": {"verb": "get", "localName": "job.lsp", "required": True},
            "JobTag": {"verb": "read", "required": False},
            "OutputDwg": {"verb": "put", "localName": dwg_name, "required": False},
            "MarkerLog": {"verb": "put", "localName": marker_name, "required": False},
        },
    }
    if appbundle:
        body["appbundles"] = [appbundle]
    status, _, payload = http("POST", DA + "/activities", token, body)
    if status in (200, 201):
        return "created"
    if status == 409:
        return "exists"
    raise SystemExit("activity create failed: HTTP %s (%s)" % (status, payload))


def submit_workitem(token, activity_id, input_url, script_url, lisp_url, output_url,
                    marker_url, job_tag, region=None):
    body = {
        "activityId": activity_id,
        "arguments": {
            "InputFile": {"url": input_url},
            "Script": {"url": script_url},
            "Lisp": {"url": lisp_url},
            "JobTag": {"value": job_tag},
            "OutputDwg": {"url": output_url},
            "MarkerLog": {"url": marker_url},
        },
    }
    headers = {}
    if region:
        headers["x-ads-region"] = region
    return http("POST", DA + "/workitems", token, body, headers)


def get_workitem(token, workitem_id):
    return http("GET", "%s/workitems/%s" % (DA, workitem_id), token)


# ---------------------------------------------------------------- artefacts


def compute_verdict(job, outdir, service_status):
    """The verdict comes from artefacts only. Returns (verdict, evidence)."""
    ev = []
    marker_path = os.path.join(outdir, job.data["outputs"]["marker_local_name"])
    dwg_path = os.path.join(outdir, job.data["outputs"]["dwg_local_name"])
    verdict = "unproven"

    marker_text = None
    if os.path.exists(marker_path):
        with open(marker_path, "r", encoding="utf-8", errors="replace") as f:
            marker_text = f.read()
        ev.append(
            {
                "kind": "marker_log",
                "path": marker_path,
                "bytes": os.path.getsize(marker_path),
                "sha256": sha256_file(marker_path),
                "content": marker_text.strip()[:2000],
            }
        )
    else:
        ev.append({"kind": "marker_log", "path": marker_path, "missing": True})

    if os.path.exists(dwg_path):
        ev.append(
            {
                "kind": "output_dwg",
                "path": dwg_path,
                "bytes": os.path.getsize(dwg_path),
                "sha256": sha256_file(dwg_path),
            }
        )
    else:
        ev.append({"kind": "output_dwg", "path": dwg_path, "missing": True})

    if marker_text is None:
        return "unproven", ev

    has_start = "START:script" in marker_text
    has_ok = "OK:script" in marker_text
    has_end = "END:1" in marker_text
    fail_lines = [ln for ln in marker_text.splitlines() if ln.strip().startswith("FAIL:")]
    dwg_ok = os.path.exists(dwg_path) and os.path.getsize(dwg_path) > 0

    if fail_lines:
        verdict = "failed"
        ev.append({"kind": "rule", "rule": "marker contains FAIL:", "result": fail_lines})
    elif has_start and has_ok and has_end and dwg_ok:
        verdict = "succeeded"
        ev.append({"kind": "rule", "rule": "START+OK+END and a non-empty DWG", "result": True})
    else:
        verdict = "failed"
        ev.append(
            {
                "kind": "rule",
                "rule": "START+OK+END and a non-empty DWG",
                "result": False,
                "detail": {"start": has_start, "ok": has_ok, "end": has_end, "dwg": dwg_ok},
            }
        )

    # A service status is not evidence about the operation; it is recorded beside it.
    if service_status == "success" and verdict == "failed":
        ev.append(
            {
                "kind": "defect",
                "code": "service_success_operation_failed",
                "detail": "the service reported success; the artefacts say the step failed",
            }
        )
    if service_status in TERMINAL_STATUSES and service_status != "success" and verdict == "succeeded":
        ev.append(
            {
                "kind": "defect",
                "code": "service_failure_operation_succeeded",
                "detail": "the service reported %s; the artefacts show the work done" % service_status,
            }
        )
    return verdict, ev


def record_verdict(job, outdir, service_status):
    verdict, ev = compute_verdict(job, outdir, service_status)
    job.data["verdict"]["service_state"] = service_status
    job.data["verdict"]["operation_verdict"] = verdict
    job.data["verdict"]["evidence"] = ev
    defects = [e for e in ev if e.get("kind") == "defect"]
    job.data["verdict"]["defect"] = defects[0] if defects else None
    job.data["artefacts"] = [
        {k: e[k] for k in ("kind", "path", "bytes", "sha256") if k in e}
        for e in ev
        if e["kind"] in ("marker_log", "output_dwg") and not e.get("missing")
    ]
    if verdict == "unproven":
        job.transition("VERDICT_UNAVAILABLE", "artefacts insufficient to judge the operation")
    else:
        job.save()
    return verdict


# -------------------------------------------------------------------- modes


def cmd_submit(args):
    outdir = os.path.abspath(args.outdir)
    job = Job.create(outdir, args)

    # Payload generation happens before anything is sent, so a dry run and a real
    # run produce the same bytes on disk.
    from console_payload import write_payload  # local module, same folder

    payload = write_payload(outdir, job.data["job_id"])

    if args.dry_run:
        job.data["workitem"]["planned_request"] = {
            "activityId": args.activity,
            "arguments": {
                "InputFile": {"url": "<signed OSS download URL for input.dwg>"},
                "Script": {"url": "<signed OSS download URL for job.scr>"},
                "Lisp": {"url": "<signed OSS download URL for job.lsp>"},
                "JobTag": {"value": job.data["job_id"]},
                "OutputDwg": {"url": "<signed OSS upload URL for out.dwg>"},
                "MarkerLog": {"url": "<signed OSS upload URL for aa_markers.log>"},
            },
        }
        job.note("dry run: payload written, nothing sent, no credentials required")
        print(json.dumps({"job": job.path, "state": job.data["state"],
                          "payload": payload, "dry_run": True}, indent=2))
        return 0

    global OSS_REGION
    OSS_REGION = args.region or None
    token = get_token()
    # DA v3 activity ids are {clientId}.{name}+{alias}. Measured 2026-12-07: an
    # unprefixed id is rejected with "Invalid input: prod. Expected to be empty."
    cid = os.environ.get("APS_CLIENT_ID", "")
    name, _, alias = args.activity.partition("+")
    base_id = name if not cid or name.startswith(cid + ".") else cid + "." + name
    job.data["activity_id"] = base_id + ("+" + alias if alias else "")
    job.save()
    bucket = args.bucket
    ensure_bucket(token, bucket)

    upload_object(token, bucket, job.data["job_id"] + "/input.dwg", args.dwg)
    upload_object(token, bucket, job.data["job_id"] + "/job.scr", payload["scr"])
    upload_object(token, bucket, job.data["job_id"] + "/job.lsp", payload["lsp"])
    input_url = signed_url(token, bucket, job.data["job_id"] + "/input.dwg", "Read")
    script_url = signed_url(token, bucket, job.data["job_id"] + "/job.scr", "Read")
    lisp_url = signed_url(token, bucket, job.data["job_id"] + "/job.lsp", "Read")
    output_url = signed_url(token, bucket, job.data["job_id"] + "/out.dwg", "Write")
    marker_url = signed_url(token, bucket, job.data["job_id"] + "/aa_markers.log", "Write")

    ensure_activity(token, base_id, args.engine, args.appbundle,
                    job.data["outputs"]["marker_local_name"],
                    job.data["outputs"]["dwg_local_name"])

    # An Activity is created unversioned and the service answers with +$LATEST.
    # Measured 2026-12-07: POSTing an id that already carries "+prod" is rejected
    # with "Invalid input: prod. Expected to be empty." The alias is a separate
    # object, so it is created explicitly and $LATEST is used if that is refused.
    activity_ref = base_id + "+$LATEST"
    if alias:
        # The path takes the unqualified activity name; the reference takes the
        # qualified one. Measured 2026-12-07: the qualified name in the path is
        # rejected with "Cannot parse id."
        unqualified = base_id.split(".", 1)[1] if "." in base_id else base_id
        status, _, payload = http(
            "POST", "%s/activities/%s/aliases" % (DA, unqualified), token,
            {"id": alias, "version": 1},
        )
        if status in (200, 201):
            activity_ref = base_id + "+" + alias
            job.note("activity alias %s created on %s" % (alias, base_id))
        elif status == 409:
            activity_ref = base_id + "+" + alias
            job.note("activity alias %s already existed on %s" % (alias, base_id))
        else:
            job.note("activity alias %s refused (HTTP %s: %s); using +$LATEST"
                     % (alias, status, redact(payload)))
    job.data["workitem"]["activity_ref"] = activity_ref
    job.save()

    # From here on, an ambiguous outcome is SUBMISSION_UNKNOWN and the client
    # stops. There is no code path that posts a second WorkItem for this job.
    #
    # The record says UNKNOWN before the bytes leave, not after the answer (F-19).
    # A process killed between the POST and the response used to leave PREPARED on
    # disk, and recover then answered "No recovery action applies to state
    # PREPARED" about a WorkItem the service may have accepted and be running.
    # Written and flushed first, so the window where the disk lies is closed.
    job.transition(
        "SUBMISSION_UNKNOWN",
        "POST about to be sent: the outcome is unknown until the service answers",
    )
    job.note("submission attempted")
    try:
        status, _, resp = submit_workitem(
            token, activity_ref, input_url, script_url, lisp_url, output_url,
            marker_url, job.data["job_id"], args.region
        )
    except Exception as e:  # network error: we do not know whether it landed
        job.transition("SUBMISSION_UNKNOWN", "POST raised %s" % type(e).__name__)
        print(json.dumps({"job": job.path, "state": "SUBMISSION_UNKNOWN",
                          "detail": redact(e)}, indent=2))
        return 3

    if status in (200, 201) and isinstance(resp, dict) and resp.get("id"):
        job.data["workitem"]["id"] = resp["id"]
        job.data["workitem"]["submitted_at"] = now()
        job.transition("SUBMITTED", "service returned a WorkItem id")
    else:
        job.transition("SUBMISSION_UNKNOWN", "POST returned HTTP %s without an id" % status)
        job.data["workitem"]["ambiguous_response"] = {
            "status": status, "body": redact(json.dumps(resp, ensure_ascii=False))
        }
        job.save()
        print(json.dumps({"job": job.path, "state": "SUBMISSION_UNKNOWN",
                          "http_status": status}, indent=2))
        return 3

    return cmd_poll(args, job_path=job.path)


def cmd_poll(args, job_path=None):
    job = Job.load(job_path or args.job)
    outdir = os.path.dirname(os.path.abspath(job.path))
    wid = job.data["workitem"]["id"]
    if not wid:
        raise SystemExit("job has no WorkItem id; state is %s" % job.data["state"])
    token = get_token()

    delay = args.initial_delay
    deadline = time.time() + args.timeout
    status_value = None
    while True:
        status, _, resp = get_workitem(token, wid)
        job.data["workitem"]["polls"] += 1
        job.data["workitem"]["last_poll_at"] = now()
        if status == 200 and isinstance(resp, dict):
            status_value = resp.get("status")
            job.data["workitem"]["service_status"] = status_value
            # Stored redacted: the presigned report URL carries X-Amz-Security-Token
            # and an X-Amz-Signature. Measured 2026-12-07 on the first live run:
            # written raw, it put a live credential in the job record. The record
            # keeps the URL's shape and loses the secret.
            job.data["workitem"]["report_url"] = redact(resp.get("reportUrl"))
            if job.data["state"] == "SUBMITTED":
                job.transition("POLLING", "first poll: %s" % status_value)
            else:
                job.save()
            # Fetch the report as soon as it is offered: it is fetched and stored,
            # never held as a link. (brief v4, 5.2: the lifetime is contradictory.)
            # Re-fetch on every poll and keep the latest body: the lifetime is
            # contradictory in Autodesk's pages, so no number is relied on.
            if resp.get("reportUrl"):
                fetch_report(job, outdir, resp["reportUrl"])
            if status_value in TERMINAL_STATUSES:
                break
        else:
            job.note("poll returned HTTP %s" % status)
        if time.time() > deadline:
            job.note("polling stopped at the client timeout; the WorkItem is still %s" % status_value)
            return 4
        time.sleep(delay)
        delay = min(delay * 1.6, 20)

    job.transition("TERMINAL", "service status %s" % status_value)
    download_artefacts(job, outdir, token, args.bucket)
    verdict = record_verdict(job, outdir, status_value)
    print(json.dumps({
        "job": job.path,
        "state": job.data["state"],
        "workitem_id": wid,
        "service_state": status_value,
        "operation_verdict": verdict,
        "defect": job.data["verdict"]["defect"],
        "artefacts": job.data["artefacts"],
    }, indent=2))
    return 0 if verdict == "succeeded" else 1


def fetch_report(job, outdir, url):
    status, _, payload = http("GET", url, raw=True)
    path = os.path.join(outdir, "workitem-report.txt")
    body = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)
    with open(path, "w", encoding="utf-8") as f:
        f.write(redact(body))
    job.data["workitem"]["report_fetched_at"] = now()
    job.data["workitem"]["report_path"] = path
    job.data["workitem"]["report_http_status"] = status
    job.data["workitem"]["report_fetches"] = job.data["workitem"].get("report_fetches", 0) + 1
    job.save()


def download_artefacts(job, outdir, token, bucket):
    """Pull the two output objects. A missing object is recorded as missing, not
    as a failure of the operation: the verdict decides that from what exists."""
    for key, name in (
        (job.data["job_id"] + "/out.dwg", job.data["outputs"]["dwg_local_name"]),
        (job.data["job_id"] + "/aa_markers.log", job.data["outputs"]["marker_local_name"]),
    ):
        try:
            url = signed_url(token, bucket, key, "Read", 30)
            status, _, payload = http("GET", url, raw=True)
            if status == 200:
                path = os.path.join(outdir, name)
                with open(path, "wb") as f:
                    f.write(payload)
                job.note("downloaded %s (%d bytes)" % (name, len(payload)))
        except SystemExit as e:
            job.note("artefact %s not downloadable: %s" % (name, e))
    job.save()


def cmd_verdict(args):
    job = Job.load(args.job)
    outdir = os.path.dirname(os.path.abspath(job.path))
    service_status = job.data["workitem"].get("service_status")
    verdict, ev = compute_verdict(job, outdir, service_status)
    print(json.dumps({
        "job": job.path,
        "state": job.data["state"],
        "service_state": service_status,
        "operation_verdict": verdict,
        "evidence": ev,
    }, indent=2))
    return 0 if verdict == "succeeded" else 1


def cmd_recover(args):
    """What to do about a job whose submission outcome is unknown. This command
    reads and reports. It cannot submit: there is no flag, and no branch, that
    posts a WorkItem from here."""
    job = Job.load(args.job)
    state = job.data["state"]
    out = {
        "job": job.path,
        "state": state,
        "workitem_id": job.data["workitem"]["id"],
        "resubmit_permitted": False,
        "instruction": None,
    }
    if state == "SUBMISSION_UNKNOWN":
        out["instruction"] = (
            "Do not resubmit. Look in the APS account for a WorkItem carrying "
            "JobTag=%s (the tag is sent as a WorkItem argument and echoed into the "
            "marker log). If one exists, set workitem.id in this file by hand and "
            "run: poll --job %s. If none exists after the account is checked, "
            "record ABANDONED and start a new job with a new job id." % (job.data["job_id"], job.path)
        )
    elif state in ("SUBMITTED", "POLLING"):
        out["instruction"] = "Run: poll --job %s" % job.path
    elif state == "TERMINAL":
        out["instruction"] = "Run: verdict --job %s" % job.path
    elif state == "PREPARED":
        out["instruction"] = (
            "Nothing was sent: PREPARED is written before any network call and the "
            "state moves to SUBMISSION_UNKNOWN before the POST leaves, so no "
            "WorkItem can exist for this job. Start it with the submit command."
        )
    else:
        out["instruction"] = "No recovery action applies to state %s" % state
    print(json.dumps(out, indent=2))
    return 0


def main():
    p = argparse.ArgumentParser(description="AutoCAD Design Automation client")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("submit")
    s.add_argument("--dwg", required=True)
    s.add_argument("--outdir", required=True)
    s.add_argument("--activity", default="adsk_mcp_console_job+prod")
    s.add_argument("--appbundle", default="", help="optional; only when a DLL must load")
    s.add_argument("--engine", default="Autodesk.AutoCAD+26_0")
    s.add_argument("--bucket", default=os.environ.get("APS_BUCKET", "adsk_mcp_handover"))
    s.add_argument("--region", default=os.environ.get("APS_REGION"))
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--timeout", type=int, default=900)
    s.add_argument("--initial-delay", type=float, default=2.0)
    s.set_defaults(func=cmd_submit)

    for name, fn in (("poll", cmd_poll), ("verdict", cmd_verdict), ("recover", cmd_recover)):
        q = sub.add_parser(name)
        q.add_argument("--job", required=True)
        q.add_argument("--bucket", default=os.environ.get("APS_BUCKET", "adsk_mcp_handover"))
        q.add_argument("--timeout", type=int, default=900)
        q.add_argument("--initial-delay", type=float, default=2.0)
        q.set_defaults(func=fn)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
