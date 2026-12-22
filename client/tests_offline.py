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
import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import adsk_da_client as c  # noqa: E402


# Runs `submit` for real and dies inside the POST: the window cmd_submit opens
# when it notes "submission attempted" and only then sends. os._exit leaves no
# cleanup, which is what a killed process does.
KILL_SCRIPT = '''
import os, sys
sys.path.insert(0, %(client_dir)r)
import adsk_da_client as c

def die_in_the_post(*a, **k):
    os._exit(137)

c.get_token = lambda: "token-not-used"
c.ensure_bucket = lambda *a, **k: None
c.upload_object = lambda *a, **k: None
c.signed_url = lambda *a, **k: "https://example.invalid/signed"
c.ensure_activity = lambda *a, **k: "exists"
c.submit_workitem = die_in_the_post

def fake_http(method, url, *a, **k):
    if "/aliases" in url:
        return 200, {}, {"id": "prod", "version": 1}
    raise AssertionError("unexpected network call: %%s %%s" %% (method, url))

c.http = fake_http
sys.argv = ["adsk_da_client.py", "submit", "--dwg", %(dwg)r, "--outdir", %(outdir)r]
c.main()
'''


def fixture(outdir, name, markers, dwg_bytes, service_status, state="TERMINAL"):
    d = os.path.join(outdir, name)
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    with open(os.path.join(d, "input.dwg"), "wb") as f:
        f.write(b"fixture-input")
    job = c.Job.create(
        d,
        engine="Autodesk.AutoCAD+26_0",
        activity="adsk_mcp_console_job+prod",
        appbundle="adsk_mcp_console",
        input_path=os.path.join(d, "input.dwg"),
        outputs={"dwg_local_name": "out.dwg", "marker_local_name": "aa_markers.log"},
    )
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
    client_dir = os.path.dirname(os.path.abspath(__file__))
    cli = [sys.executable, os.path.join(client_dir, "adsk_da_client.py")]
    no_credentials = {k: v for k, v in os.environ.items() if not k.startswith("APS_")}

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
    job = c.Job.create(d, engine="e", activity="a", appbundle="b",
                       input_path=os.path.join(d, "input.dwg"))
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

    # 11. The process dies between the write and the POST. cmd_submit notes
    #     "submission attempted" and only then sends, so a kill in that window
    #     leaves PREPARED on disk while a WorkItem may exist. The record as the
    #     crash left it is read first; then a real `recover` process loads it. The
    #     state it reports and persists must be SUBMISSION_UNKNOWN, and it must
    #     not resubmit: recover runs with no APS credentials in the environment,
    #     so any attempt to talk to the service would fail instead of pass quietly.
    crash_dir = os.path.join(args.outdir, "case-11-killed-between-write-and-post")
    shutil.rmtree(crash_dir, ignore_errors=True)
    os.makedirs(crash_dir)
    crash_dwg = os.path.join(crash_dir, "input.dwg")
    with open(crash_dwg, "wb") as f:
        f.write(b"fixture-input")
    killer = os.path.join(crash_dir, "die_inside_the_post.py")
    with open(killer, "w", encoding="utf-8") as f:
        f.write(KILL_SCRIPT % {"client_dir": client_dir, "dwg": crash_dwg,
                               "outdir": os.path.join(crash_dir, "run")})
    killed = subprocess.run([sys.executable, killer], capture_output=True, text=True)
    crash_job = os.path.join(crash_dir, "run", "job.json")
    with open(crash_job, encoding="utf-8") as f:
        as_left = json.load(f)
    crash_env = {k: v for k, v in os.environ.items() if not k.startswith("APS_")}
    recovered = subprocess.run(
        [sys.executable, os.path.join(client_dir, "adsk_da_client.py"),
         "recover", "--job", crash_job],
        capture_output=True, text=True, env=crash_env)
    try:
        recovered_out = json.loads(recovered.stdout)
    except ValueError:
        recovered_out = {}
    with open(crash_job, encoding="utf-8") as f:
        after_recover = json.load(f)
    again = subprocess.run(
        [sys.executable, os.path.join(client_dir, "adsk_da_client.py"),
         "recover", "--job", crash_job],
        capture_output=True, text=True, env=crash_env)
    with open(crash_job, encoding="utf-8") as f:
        after_second = json.load(f)
    cases.append({
        "case": "killed_between_write_and_post",
        "expected": {"exit": 137, "state_as_left": "SUBMISSION_UNKNOWN",
                     "state_on_load": "SUBMISSION_UNKNOWN",
                     "instruction": "Do not resubmit", "resubmit_permitted": False},
        "actual": {"exit": killed.returncode,
                   "state_as_left": as_left.get("state"),
                   "note_present": c.SUBMISSION_ATTEMPTED in [n.get("text") for n in as_left.get("notes", [])],
                   "workitem_id_as_left": as_left.get("workitem", {}).get("id"),
                   "state_on_load": recovered_out.get("state"),
                   "state_on_disk": after_recover.get("state"),
                   "promotion_reason": (after_recover.get("state_history") or [{}])[-1].get("reason"),
                   "instruction_starts_do_not_resubmit": str(recovered_out.get("instruction", "")).startswith("Do not resubmit"),
                   "recover_exit": recovered.returncode,
                   "recover_stderr": recovered.stderr.strip()[:300],
                   "history_entries_after_second_recover": len(after_second.get("state_history") or [])},
        "pass": (killed.returncode == 137
                 and as_left.get("state") == "SUBMISSION_UNKNOWN"
                 and c.SUBMISSION_ATTEMPTED in [n.get("text") for n in as_left.get("notes", [])]
                 and as_left.get("workitem", {}).get("id") is None
                 and recovered.returncode == 0
                 and recovered_out.get("state") == "SUBMISSION_UNKNOWN"
                 and after_recover.get("state") == "SUBMISSION_UNKNOWN"
                 and after_recover.get("resubmit_permitted") is False
                 and str(recovered_out.get("instruction", "")).startswith("Do not resubmit")
                 and again.returncode == 0
                 and len(after_second.get("state_history") or []) == len(after_recover.get("state_history") or [])),
    })

    # 12. The promotion is narrow: a record with no submission attempt is still
    #     PREPARED. A dry run and a crash before the note both load as PREPARED,
    #     because nothing was sent and nothing needs reconciling.
    quiet = os.path.join(args.outdir, "case-12-prepared-without-attempt")
    shutil.rmtree(quiet, ignore_errors=True)
    os.makedirs(quiet)
    quiet_dwg = os.path.join(quiet, "input.dwg")
    with open(quiet_dwg, "wb") as f:
        f.write(b"fixture-input")
    dry = c.Job.create(os.path.join(quiet, "dry"), engine="e", activity="a",
                       input_path=quiet_dwg)
    dry.note("dry run: payload written, nothing sent, no credentials required")
    untouched = c.Job.create(os.path.join(quiet, "crashed-before-note"), engine="e",
                             activity="a", input_path=quiet_dwg)
    dry_state = c.Job.load(dry.path).data["state"]
    untouched_state = c.Job.load(untouched.path).data["state"]
    cases.append({
        "case": "prepared_without_attempt_stays_prepared",
        "expected": {"dry_run": "PREPARED", "crashed_before_note": "PREPARED"},
        "actual": {"dry_run": dry_state, "crashed_before_note": untouched_state},
        "pass": dry_state == "PREPARED" and untouched_state == "PREPARED",
    })

    # 13. A second submit into a directory that already holds a record is refused,
    #     and the record does not change by a byte. The refusal is the guard against
    #     sending the same job twice, and the message names both ways forward so
    #     nobody is left stuck: read the record, or start a new one explicitly.
    guard_dir = os.path.join(args.outdir, "case-13-second-submit-refused")
    shutil.rmtree(guard_dir, ignore_errors=True)
    os.makedirs(guard_dir)
    guard_dwg = os.path.join(guard_dir, "input.dwg")
    with open(guard_dwg, "wb") as f:
        f.write(b"fixture-input")
    guard_out = os.path.join(guard_dir, "run")
    first = subprocess.run(cli + ["submit", "--dwg", guard_dwg, "--outdir", guard_out, "--dry-run"],
                           capture_output=True, text=True, env=no_credentials)
    guard_job = os.path.join(guard_out, "job.json")
    digest_before = c.sha256_file(guard_job)
    with open(guard_job, encoding="utf-8") as f:
        job_id_before = json.load(f)["job_id"]
    second = subprocess.run(cli + ["submit", "--dwg", guard_dwg, "--outdir", guard_out, "--dry-run"],
                            capture_output=True, text=True, env=no_credentials)
    digest_after = c.sha256_file(guard_job)
    with open(guard_job, encoding="utf-8") as f:
        after_refusal = json.load(f)
    cases.append({
        "case": "second_submit_is_refused_and_the_record_is_untouched",
        "expected": {"first_exit": 0, "second_exit_nonzero": True, "sha256_unchanged": True},
        "actual": {"first_exit": first.returncode, "second_exit": second.returncode,
                   "sha256_before": digest_before, "sha256_after": digest_after,
                   "job_id_unchanged": after_refusal["job_id"] == job_id_before,
                   "state_after_refusal": after_refusal["state"],
                   "names_the_record": guard_job in second.stderr,
                   "says_twice": "twice" in second.stderr,
                   "names_the_way_forward": "--new-record" in second.stderr,
                   "stderr": second.stderr.strip()[:400]},
        "pass": (first.returncode == 0 and second.returncode != 0
                 and digest_before == digest_after
                 and after_refusal["job_id"] == job_id_before
                 and guard_job in second.stderr
                 and "twice" in second.stderr
                 and "--new-record" in second.stderr),
    })

    # 14. The explicit way forward: --new-record starts a fresh record and keeps the
    #     old one byte for byte under a name that says what it is. A record may be the
    #     only trace of a WorkItem whose submission was never confirmed, so it is
    #     never overwritten.
    third = subprocess.run(cli + ["submit", "--dwg", guard_dwg, "--outdir", guard_out,
                                  "--dry-run", "--new-record"],
                           capture_output=True, text=True, env=no_credentials)
    kept = sorted(p for p in os.listdir(guard_out) if p.startswith("job-superseded-"))
    with open(guard_job, encoding="utf-8") as f:
        fresh = json.load(f)
    cases.append({
        "case": "new_record_keeps_the_old_one_and_starts_fresh",
        "expected": {"exit": 0, "kept_files": 1, "kept_byte_identical": True,
                     "new_job_id": True},
        "actual": {"exit": third.returncode, "kept_files": len(kept), "kept": kept,
                   "kept_sha256": c.sha256_file(os.path.join(guard_out, kept[0])) if kept else None,
                   "kept_matches_the_old_record": bool(kept) and c.sha256_file(
                       os.path.join(guard_out, kept[0])) == digest_before,
                   "new_job_id": fresh["job_id"] != job_id_before,
                   "new_state": fresh["state"],
                   "note_names_the_kept_record": any("job-superseded" in n["text"] for n in fresh["notes"]),
                   "stderr": third.stderr.strip()[:300]},
        "pass": (third.returncode == 0 and len(kept) == 1
                 and c.sha256_file(os.path.join(guard_out, kept[0])) == digest_before
                 and fresh["job_id"] != job_id_before
                 and any("job-superseded" in n["text"] for n in fresh["notes"])),
    })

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
