#!/usr/bin/env python3
"""da_harness.py - ten Design Automation runs against a service that is not Autodesk.

Why this exists: the audit's acceptance for the live DA path is ten runs, one of them a
deliberate failure and one an unknown send, with the verdict judged from the artefacts by
hash rather than from an HTTP status. Running those ten live spends the owner's credits
on his own Autodesk account, which is frozen until he says otherwise. Everything the runs
would test is testable without the service: the client's one submission path, its record,
its polling, and the verdict rule. So this harness substitutes the service at the one
seam the client already has - `http()` - and runs the real client code end to end.

What this proves: the client's behaviour against a service that answers as scripted.
What it does not prove: anything about Autodesk. No request leaves this process.

Run:  python3 da_harness.py --outdir ../tests
Writes da-harness.json and one directory per run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import adsk_da_client as c  # noqa: E402

GOOD_MARKERS = "START:script\nOK:script\nEND:1\n"
FAILED_MARKERS = "START:script\nFAIL:the script stopped at line 12\nEND:1\n"
PARTIAL_MARKERS = "START:script\n"
GOOD_DWG = b"PK\x03\x04a drawing the console wrote"
REPORT = b'{"Status": "success", "Report": "console job finished"}'

# Each run is one job. `post` is what the service answers to the WorkItem POST:
# "ok" returns an id, "500" is a server error, "noid" is a 200 with no id in it.
SCENARIOS = [
    dict(name="01-clean-success", post="ok", service_status="success",
         markers=GOOD_MARKERS, dwg=GOOD_DWG,
         expect=dict(state="TERMINAL", verdict="succeeded", defect=None, posts=1)),
    dict(name="02-service-success-operation-failed", post="ok", service_status="success",
         markers=FAILED_MARKERS, dwg=GOOD_DWG,
         expect=dict(state="TERMINAL", verdict="failed",
                     defect="service_success_operation_failed", posts=1)),
    dict(name="03-deliberate-service-failure-artefacts-good", post="ok",
         service_status="failedInstructions", markers=GOOD_MARKERS, dwg=GOOD_DWG,
         expect=dict(state="TERMINAL", verdict="succeeded",
                     defect="service_failure_operation_succeeded", posts=1)),
    dict(name="04-nothing-came-back", post="ok", service_status="success",
         markers=None, dwg=None, expect_unproven=True,
         expect=dict(state="VERDICT_UNAVAILABLE", verdict="unproven", defect=None, posts=1)),
    dict(name="05-markers-ok-no-drawing", post="ok", service_status="success",
         markers=GOOD_MARKERS, dwg=None,
         expect=dict(state="TERMINAL", verdict="failed", defect=None, posts=1)),
    dict(name="06-unknown-send-500", post="500", service_status=None,
         markers=None, dwg=None,
         expect=dict(state="SUBMISSION_UNKNOWN", verdict=None, defect=None, posts=1)),
    dict(name="07-unknown-send-no-id", post="noid", service_status=None,
         markers=None, dwg=None,
         expect=dict(state="SUBMISSION_UNKNOWN", verdict=None, defect=None, posts=1)),
    dict(name="08-still-running-at-the-client-timeout", post="ok", service_status="inprogress",
         markers=None, dwg=None,
         expect=dict(state="POLLING", verdict=None, defect=None, posts=1, exit=4)),
    dict(name="09-drawing-is-not-a-drawing", post="ok", service_status="success",
         markers=GOOD_MARKERS, dwg=b"",
         expect=dict(state="TERMINAL", verdict="failed", defect=None, posts=1)),
    dict(name="10-markers-stop-halfway", post="ok", service_status="success",
         markers=PARTIAL_MARKERS, dwg=GOOD_DWG,
         expect=dict(state="TERMINAL", verdict="failed", defect=None, posts=1)),
]


class FakeService:
    """The service, answering from a script and writing down every call it received."""

    def __init__(self, scenario):
        self.scenario = scenario
        self.calls = []
        self.posts = 0

    def http(self, method, url, token=None, body=None, headers=None, raw=False, timeout=120):
        self.calls.append((method, url))
        if method == "POST" and url.endswith("/workitems"):
            self.posts += 1
            kind = self.scenario["post"]
            if kind == "500":
                return 500, {}, {"error": "the service is having a bad day"}
            if kind == "noid":
                return 200, {}, {"status": "accepted"}
            return 200, {}, {"id": "wi-" + self.scenario["name"]}
        if method == "GET" and "/workitems/" in url:
            payload = {"status": self.scenario["service_status"], "reportUrl": "fake://report"}
            return 200, {}, payload
        if "/aliases" in url:
            return 200, {}, {"id": "prod", "version": 1}
        if url == "fake://report":
            return 200, {}, REPORT
        if url.startswith("fake://artefact/"):
            name = url.rsplit("/", 1)[-1]
            # None means the object is not in the store at all, which is different
            # from an empty object: a missing marker log is what makes a verdict
            # unproven rather than failed.
            markers = self.scenario["markers"]
            data = {
                "out.dwg": self.scenario["dwg"],
                "aa_markers.log": None if markers is None else markers.encode("utf-8"),
            }.get(name)
            if data is None:
                return 404, {}, b"no such object"
            return 200, {}, data
        raise AssertionError("the client asked for something the harness does not answer: %s %s"
                             % (method, url))


def run_one(scenario, outdir):
    d = os.path.join(outdir, scenario["name"])
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    dwg = os.path.join(d, "input.dwg")
    with open(dwg, "wb") as f:
        f.write(b"fixture-input")

    service = FakeService(scenario)
    real = {name: getattr(c, name) for name in
            ("get_token", "ensure_bucket", "upload_object", "signed_url",
             "ensure_activity", "http")}
    real_payload = sys.modules.get("console_payload")

    class _Payload:
        @staticmethod
        def write_payload(out, job_id):
            return {"scr": "script", "lsp": "lisp"}

    try:
        sys.modules["console_payload"] = _Payload
        c.get_token = lambda: "fake-token"
        c.ensure_bucket = lambda *a, **k: None
        c.upload_object = lambda *a, **k: None
        c.ensure_activity = lambda *a, **k: None
        # Every artefact download goes to the fake object store, keyed by the last
        # path segment, so the bytes the verdict hashes are the bytes it was given.
        c.signed_url = lambda token, bucket, key, access, minutes=10: "fake://artefact/" + key.rsplit("/", 1)[-1]
        c.http = service.http
        args = argparse.Namespace(
            dwg=dwg, outdir=d, activity="adsk_mcp_console_job+prod", appbundle="",
            engine="Autodesk.AutoCAD+26_0", bucket="fake-bucket", region=None,
            dry_run=False, timeout=5, initial_delay=0.05, new_record=True,
        )
        exit_code = c.cmd_submit(args)
    finally:
        for name, fn in real.items():
            setattr(c, name, fn)
        if real_payload is not None:
            sys.modules["console_payload"] = real_payload
        else:
            sys.modules.pop("console_payload", None)

    record = json.load(open(os.path.join(d, "job.json"), encoding="utf-8"))
    verdict = record.get("verdict") or {}
    evidence = verdict.get("evidence") or []
    defects = [e for e in evidence if e.get("kind") == "defect"]

    # The artefacts are judged by hash: recompute each one from the file on disk and
    # compare it with what the record says, so a record that carries a hash nothing on
    # disk matches is a failure of this run.
    hashes = []
    for entry in record.get("artefacts") or []:
        path = entry.get("path")
        if not path or not os.path.exists(path):
            hashes.append({"path": path, "on_disk": False})
            continue
        digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
        hashes.append({"path": os.path.basename(path), "recorded": entry.get("sha256"),
                       "on_disk": digest, "match": digest == entry.get("sha256")})

    return {
        "run": scenario["name"],
        "exit": exit_code,
        "posts": service.posts,
        "state": record.get("state"),
        "service_status": (record.get("workitem") or {}).get("service_status"),
        "verdict": verdict.get("operation_verdict"),
        "defect": defects[0]["code"] if defects else None,
        "artefact_hashes": hashes,
        "call_count": len(service.calls),
        "calls": ["%s %s" % (m, u) for m, u in service.calls[:10]],
        "expected": scenario["expect"],
    }


def judge(row):
    want = row["expected"]
    problems = []
    if row["state"] != want["state"]:
        problems.append("state %s, expected %s" % (row["state"], want["state"]))
    if "exit" in want and row["exit"] != want["exit"]:
        problems.append("exit %s, expected %s" % (row["exit"], want["exit"]))
    if row["posts"] != want["posts"]:
        problems.append("%d posts, expected %d" % (row["posts"], want["posts"]))
    if want["verdict"] is not None and row["verdict"] != want["verdict"]:
        problems.append("verdict %s, expected %s" % (row["verdict"], want["verdict"]))
    if want["defect"] is not None and row["defect"] != want["defect"]:
        problems.append("defect %s, expected %s" % (row["defect"], want["defect"]))
    for entry in row["artefact_hashes"]:
        if entry.get("on_disk") is False:
            problems.append("artefact %s is not on disk" % entry.get("path"))
        elif entry.get("match") is False:
            problems.append("artefact %s: recorded hash does not match the file"
                            % entry.get("path"))
    row["pass"] = not problems
    row["problems"] = problems
    return row


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--outdir", default=".")
    args = p.parse_args()
    os.makedirs(args.outdir, exist_ok=True)

    rows = [judge(run_one(s, args.outdir)) for s in SCENARIOS]
    passed = sum(1 for r in rows if r["pass"])
    result = {
        "suite": "design automation against a scripted service",
        "runs": len(rows),
        "passed": passed,
        "failed": len(rows) - passed,
        "note": "No request left this process: the service is substituted at the client's "
                "own http() seam. This is evidence about the client's behaviour, and no "
                "evidence about Autodesk. The ten live runs still need the owner's account.",
        "rows": rows,
    }
    path = os.path.join(args.outdir, "da-harness.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(json.dumps({k: result[k] for k in ("suite", "runs", "passed", "failed")}, indent=2))
    for row in rows:
        if not row["pass"]:
            print(" ", row["run"], "->", "; ".join(row["problems"]))
    print("written:", path)
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
