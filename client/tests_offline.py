#!/usr/bin/env python3
"""tests_offline.py - host-free tests for the two things that can be tested
without an APS account: the verdict rule and the job-record state machine.

Nothing here talks to Autodesk. Passing these tests is evidence about this
client's own logic and no evidence at all about the service. That distinction is
the one the brief draws between BUILT and MEASURED.

Run:  python3 tests_offline.py --outdir ../05-artifacts/tests
Writes results.json and one directory of fixtures per case.
"""

import argparse
import contextlib
import io
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import adsk_da_client as c  # noqa: E402


def fixture(outdir, name, markers, dwg_bytes, service_status, state="TERMINAL"):
    d = os.path.join(outdir, name)
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    with open(os.path.join(d, "input.dwg"), "wb") as f:
        f.write(b"fixture-input")
    job = c.Job.create(d, argparse.Namespace(
        engine="Autodesk.AutoCAD+26_0",
        activity="adsk_mcp_console_job+prod",
        appbundle="adsk_mcp_console",
        dwg=os.path.join(d, "input.dwg"),
    ))
    job.data["state"] = state
    job.data["workitem"]["service_status"] = service_status
    job.save()
    if markers is not None:
        with open(os.path.join(d, "aa_markers.log"), "w", encoding="utf-8") as f:
            f.write(markers)
    if dwg_bytes is not None:
        with open(os.path.join(d, "out.dwg"), "wb") as f:
            f.write(dwg_bytes)
    return job


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", required=True)
    args = ap.parse_args()
    os.makedirs(args.outdir, exist_ok=True)

    good = "START:script\nTAG:job-x\nSOLIDS:1\nENTITIES:1\nOK:script\nEND:1\n"
    failed = "START:script\nTAG:job-x\nFAIL:saveas-no-file\nEND:0\n"

    cases = []

    # 1. The case the whole design exists for: the service says success, the
    #    artefacts say the step failed. The record must carry both and a defect.
    job = fixture(args.outdir, "case-01-service-success-operation-failed",
                  failed, b"PK\x03\x04not-a-real-dwg", "success")
    v, ev = c.compute_verdict(job, os.path.dirname(job.path), "success")
    defects = [e for e in ev if e.get("kind") == "defect"]
    cases.append({
        "case": "service_success_operation_failed",
        "expected": {"operation_verdict": "failed", "defect": "service_success_operation_failed"},
        "actual": {"operation_verdict": v,
                   "defect": defects[0]["code"] if defects else None},
        "pass": v == "failed" and defects and defects[0]["code"] == "service_success_operation_failed",
    })

    # 2. Agreement: success status, complete markers, non-empty drawing.
    job = fixture(args.outdir, "case-02-both-agree",
                  good, b"PK\x03\x04fake-dwg-bytes", "success")
    v, ev = c.compute_verdict(job, os.path.dirname(job.path), "success")
    cases.append({
        "case": "both_agree_success",
        "expected": {"operation_verdict": "succeeded", "defect": None},
        "actual": {"operation_verdict": v,
                   "defect": next((e["code"] for e in ev if e.get("kind") == "defect"), None)},
        "pass": v == "succeeded" and not any(e.get("kind") == "defect" for e in ev),
    })

    # 3. Markers complete but no drawing on disk: the drawing is the proof, so
    #    this is a failure even though every marker says OK.
    job = fixture(args.outdir, "case-03-markers-ok-no-drawing",
                  good, None, "success")
    v, _ = c.compute_verdict(job, os.path.dirname(job.path), "success")
    cases.append({
        "case": "markers_ok_but_no_drawing",
        "expected": {"operation_verdict": "failed"},
        "actual": {"operation_verdict": v},
        "pass": v == "failed",
    })

    # 4. Nothing came back at all: the record must say the verdict is unavailable,
    #    not that the operation failed.
    job = fixture(args.outdir, "case-04-no-artefacts",
                  None, None, "success")
    v, _ = c.compute_verdict(job, os.path.dirname(job.path), "success")
    cases.append({
        "case": "no_artefacts_verdict_unproven",
        "expected": {"operation_verdict": "unproven"},
        "actual": {"operation_verdict": v},
        "pass": v == "unproven",
    })

    # 5. The service failed but the artefacts show the work done: also a defect,
    #    and the record must not resolve it in the service's favour either.
    job = fixture(args.outdir, "case-05-service-failed-operation-done",
                  good, b"PK\x03\x04fake-dwg-bytes", "failedInstructions")
    v, ev = c.compute_verdict(job, os.path.dirname(job.path), "failedInstructions")
    defects = [e for e in ev if e.get("kind") == "defect"]
    cases.append({
        "case": "service_failed_operation_succeeded",
        "expected": {"operation_verdict": "succeeded", "defect": "service_failure_operation_succeeded"},
        "actual": {"operation_verdict": v,
                   "defect": defects[0]["code"] if defects else None},
        "pass": v == "succeeded" and defects and defects[0]["code"] == "service_failure_operation_succeeded",
    })

    # 6. The state machine refuses an illegal jump. PREPARED may not become
    #    POLLING: a job that was never submitted has nothing to poll.
    d = os.path.join(args.outdir, "case-06-illegal-transition")
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    with open(os.path.join(d, "input.dwg"), "wb") as f:
        f.write(b"x")
    job = c.Job.create(d, argparse.Namespace(
        engine="e", activity="a", appbundle="b", dwg=os.path.join(d, "input.dwg")))
    refused = False
    try:
        job.transition("POLLING", "should not be allowed")
    except SystemExit:
        refused = True
    cases.append({
        "case": "illegal_transition_refused",
        "expected": {"refused": True},
        "actual": {"refused": refused},
        "pass": refused,
    })

    # 7. No code path resubmits. The only call site of submit_workitem must be
    #    inside cmd_submit, and cmd_submit must be reachable only from the
    #    submit command. This is a source-level check, and it is the property the
    #    brief asks to be shown rather than claimed.
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "adsk_da_client.py"), encoding="utf-8").read()
    call_sites = [ln.strip() for ln in src.splitlines() if "submit_workitem(" in ln
                  and not ln.strip().startswith("def ")]
    # Only real CLI flags count, not the sentence in the docstring that says none exist.
    flags = [f for f in ("--force", "--retry", "--resubmit")
             if ('add_argument("%s"' % f) in src or ("add_argument('%s'" % f) in src]
    cases.append({
        "case": "single_submission_path",
        "expected": {"call_sites": 1, "resubmit_flags": []},
        "actual": {"call_sites": len(call_sites), "resubmit_flags": flags,
                   "lines": call_sites},
        "pass": len(call_sites) == 1 and not flags,
    })

    # 8. A lost submission produces a record that says so and forbids resubmission.
    job = fixture(args.outdir, "case-08-submission-unknown",
                  None, None, None, state="SUBMISSION_UNKNOWN")
    out = c.cmd_recover(argparse.Namespace(job=job.path))
    rec = job.data
    cases.append({
        "case": "submission_unknown_no_resubmit",
        "expected": {"state": "SUBMISSION_UNKNOWN", "resubmit_permitted": False},
        "actual": {"state": rec["state"], "resubmit_permitted": rec["resubmit_permitted"]},
        "pass": rec["state"] == "SUBMISSION_UNKNOWN" and rec["resubmit_permitted"] is False,
    })


    # 9. A stored report must not carry a credential or a URL signature. The other
    #    account's tree learned this the hard way (adskhub/redact.py, 266607c); the
    #    test plants a token and asserts it does not survive.
    planted = ("Job report\nAuthorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig\n"
               "https://s3/x?X-Amz-Security-Token=FwoGZXIvYXdzEBYaD&X-Amz-Signature=deadbeef\n"
               "access_token=secretvalue123\n")
    cleaned = c.redact(planted)
    survived = [needle for needle in ("eyJhbGciOiJIUzI1NiJ9", "FwoGZXIvYXdzEBYaD", "deadbeef", "secretvalue123")
                if needle in cleaned]
    writes_redacted = "f.write(redact(body))" in src
    cases.append({
        "case": "stored_report_is_redacted",
        "expected": {"secrets_surviving": [], "report_written_through_redact": True},
        "actual": {"secrets_surviving": survived, "report_written_through_redact": writes_redacted},
        "pass": not survived and writes_redacted,
    })

    # 10. A stored URL keeps its address and loses its query whole. A presigned
    #     link carries a session token, a credential id and a signature in the
    #     query; replacing the values still left a live-shaped link in the record,
    #     so since 2026-12-09 the query goes entirely.
    signed = ("reportUrl: https://dasprod-store.s3.us-east-1.amazonaws.com/workItem/ABC/report"
              "?X-Amz-Expires=3600&X-Amz-Security-Token=FwoGZXIvYXdzEBYaD"
              "&X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Credential=ASIAEXAMPLE%2F20261207"
              "&X-Amz-Date=20261207T155745Z&X-Amz-SignedHeaders=host&X-Amz-Signature=deadbeef\n")
    stripped = c.redact(signed)
    cases.append({
        "case": "stored_url_query_is_stripped",
        "expected": {"url_kept": "https://dasprod-store.s3.us-east-1.amazonaws.com/workItem/ABC/report",
                     "query_params_surviving": []},
        "actual": {"url_kept": "https://dasprod-store.s3.us-east-1.amazonaws.com/workItem/ABC/report" in stripped,
                   "query_params_surviving": [w for w in ("X-Amz-", "AWS4-HMAC-SHA256", "ASIAEXAMPLE", "3600")
                                              if w in stripped]},
        "pass": ("https://dasprod-store.s3.us-east-1.amazonaws.com/workItem/ABC/report" in stripped
                 and not any(w in stripped for w in ("X-Amz-", "AWS4-HMAC-SHA256", "ASIAEXAMPLE", "3600"))),
    })

    # 11. F-19: the record says UNKNOWN before the POST leaves, not after the answer.
    #     Simulated by killing the process at the moment the POST is attempted: the
    #     stub raises SystemExit, which is not an Exception, so nothing in cmd_submit
    #     catches it - the same on-disk state a hard kill would leave. Before the fix
    #     that state was PREPARED and recover answered "No recovery action applies".
    d = os.path.join(args.outdir, "case-11-state-before-post")
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    dwg = os.path.join(d, "input.dwg")
    with open(dwg, "wb") as f:
        f.write(b"fixture-input")

    real = {name: getattr(c, name) for name in
            ("get_token", "ensure_bucket", "upload_object", "signed_url",
             "ensure_activity", "submit_workitem")}
    real_payload = sys.modules.get("console_payload")

    class _Payload:
        @staticmethod
        def write_payload(outdir, job_id):
            return {"scr": "script", "lsp": "lisp"}

    def _die(*_a, **_k):
        raise SystemExit("process killed at the POST")

    try:
        sys.modules["console_payload"] = _Payload
        c.get_token = lambda: "fake-token"
        c.ensure_bucket = lambda *a, **k: None
        c.upload_object = lambda *a, **k: None
        c.signed_url = lambda *a, **k: "https://example.invalid/signed"
        c.ensure_activity = lambda *a, **k: None
        c.submit_workitem = _die
        try:
            c.cmd_submit(argparse.Namespace(
                dwg=dwg, outdir=d, activity="adsk_mcp_console_job+prod",
                appbundle="", engine="Autodesk.AutoCAD+26_0",
                bucket="b", region=None, dry_run=False, timeout=1, initial_delay=0.0))
        except SystemExit:
            pass
        job_path = os.path.join(d, "job.json")
        on_disk = json.load(open(job_path, encoding="utf-8"))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            c.cmd_recover(argparse.Namespace(job=job_path))
        instruction = json.loads(buf.getvalue())["instruction"]
        cases.append({
            "case": "state_is_unknown_before_the_post",
            "expected": {"state_on_disk": "SUBMISSION_UNKNOWN",
                         "recover_says_do_not_resubmit": True},
            "actual": {"state_on_disk": on_disk["state"],
                       "recover_says_do_not_resubmit": instruction.startswith("Do not resubmit")},
            "pass": on_disk["state"] == "SUBMISSION_UNKNOWN"
                    and instruction.startswith("Do not resubmit"),
        })
    finally:
        for name, fn in real.items():
            setattr(c, name, fn)
        if real_payload is not None:
            sys.modules["console_payload"] = real_payload
        else:
            sys.modules.pop("console_payload", None)

    passed = sum(1 for x in cases if x["pass"])
    result = {
        "suite": "adsk_da_client offline",
        "client_version": c.CLIENT_VERSION,
        "cases": len(cases),
        "passed": passed,
        "failed": len(cases) - passed,
        "note": "Evidence about this client's own logic. No evidence about Autodesk: "
                "nothing here talks to the service.",
        "results": cases,
    }
    path = os.path.join(args.outdir, "results.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(json.dumps({k: result[k] for k in ("suite", "cases", "passed", "failed")}, indent=2))
    print("written:", path)
    return 0 if passed == len(cases) else 1


if __name__ == "__main__":
    sys.exit(main())
