#!/usr/bin/env python3
"""A run has one verdict, and the record of it has to carry the run's own numbers.

Three defects this protects, all found by reading the tree rather than by a suite:

  one run, two verdicts   run_job reads the log from the attempt's offset, run.status read it from
                          zero. After a FAILED attempt and a COMPLETE resume, run.resume answered
                          COMPLETE and run.status answered RUN_FAILED about the same run. The two
                          tools a caller uses to decide whether to trust a run disagreed on the
                          exact fail-answer-resume path this design exists to support.
  a paused run saw nothing  A build that pauses on a question exits before the add-in writes its
                          coverage line, and the manifest recorded 0 created, 0 refused, 0
                          questions and a coverage line that reconciled only because every term
                          was zero. Both merge suites hand-supply a coverage line for the paused
                          case, so no suite could see it.
  a resumed drawing counted twice  entities_total added each attempt's read onto the last one.

Run:  python3 test_run_verdict.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import defect_support as support  # noqa: E402


def verdict_case():
    """A build that fails, then a resume that completes. Both tools must say the same thing."""
    base, stub, dwg = support.make_base("failed")
    server = support.load_server(base, stub, timeout=20)
    output = os.path.join(base, "out", "result.rvt")
    first = support.run_planned(server, base, "build", output=output)
    os.environ["STUB_MODE"] = "complete"
    resumed = support.run_planned(server, base, "resume", output=output,
                                  run_id=first.get("run_id"))
    status = server.tool_run_status({"run_id": first.get("run_id")})
    return first, resumed, status


def paused_case():
    base, stub, dwg = support.make_base("paused")
    server = support.load_server(base, stub, timeout=20)
    built = support.run_planned(server, base, "build",
                                output=os.path.join(base, "out", "result.rvt"))
    manifest = server.qpath.load_manifest(base, built.get("run_id"))
    return server, base, built, manifest


def main():
    checks = []

    first, resumed, status = verdict_case()
    checks.append(("the first attempt is recorded as a failure",
                   first.get("status") == "failed", first))
    checks.append(("the resume is recorded as complete",
                   resumed.get("status") == "ok" and resumed.get("code") == "COMPLETE", resumed))
    checks.append(("run.status agrees with the resume about the same run",
                   status.get("code") == resumed.get("code"),
                   "run.resume said %s, run.status said %s"
                   % (resumed.get("code"), status.get("code"))))
    checks.append(("run.status reports the same status word",
                   status.get("status") == resumed.get("status"),
                   "run.resume said %s, run.status said %s"
                   % (resumed.get("status"), status.get("code"))))

    server, base, built, manifest = paused_case()
    counts = manifest.get("counts") or {}
    checks.append(("a paused run records the question it paused on",
                   int(counts.get("questions_open") or 0) > 0, counts))
    checks.append(("a paused run's coverage line is not vacuous",
                   (manifest.get("coverage") or "") != "created=0 refused=0 questions_open=0 "
                                                      "candidate_curves=0",
                   manifest.get("coverage")))
    checks.append(("the counts say where they came from",
                   manifest.get("counts_source") == "events", manifest.get("counts_source")))
    checks.append(("the manifest still validates with event-derived counts",
                   manifest.get("manifest_problems") in (None, []),
                   manifest.get("manifest_problems")))
    checks.append(("the coverage line reconciles with its own counts",
                   manifest.get("coverage") == server.mf.coverage_line(counts),
                   manifest.get("coverage")))

    # entities_total is a property of the drawing, not of how many attempts ran.
    base2, stub2, dwg2 = support.make_base("paused")
    server2 = support.load_server(base2, stub2, timeout=20)
    first_build = support.run_planned(server2, base2, "build",
                                      output=os.path.join(base2, "out", "r.rvt"),
                                      dump=os.path.join(base2, "plan.dump.json"))
    os.environ["STUB_MODE"] = "complete"
    _, copy2 = support.plan_source(base2, dwg2)
    resume_grant = support.grant(server2, base2, "run.resume",
                                 {"dwg_path": copy2, "output": os.path.join(base2, "out", "r.rvt")})
    with server2.gate.executing(resume_grant):
        resumed2 = server2.tool_run_resume({"run_id": first_build.get("run_id")})
    record = server2.qpath.load_manifest(base2, first_build.get("run_id"))
    checks.append(("a resume does not double the entity total",
                   int(record.get("entities_total") or 0) <= 1,
                   "entities_total %s after two attempts" % record.get("entities_total")))

    # The dump the build was given has to survive into the resume's job file.
    checks.append(("the build records the dump path it was given",
                   record.get("dump") == os.path.join(base2, "plan.dump.json"), record.get("dump")))
    job = support.read_job(base2)
    checks.append(("the resume puts the dump path back in the job file",
                   job.get("dump") == os.path.join(base2, "plan.dump.json"), job))

    # initialize answers with the server's own version, not the client's.
    base3, stub3, dwg3 = support.make_base("complete")
    server3 = support.load_server(base3, stub3, timeout=20)
    sent = []

    class Recorder(object):
        pass

    real = server3.send
    server3.send = lambda message: sent.append(message)
    server3.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "1999-01-01", "capabilities": {},
                               "clientInfo": {"name": "probe", "version": "0"}}})
    server3.send = real
    answer = sent[-1]["result"] if sent else {}
    checks.append(("initialize answers the server's protocol version",
                   answer.get("protocolVersion") == server3.PROTOCOL_VERSION,
                   "asked for 1999-01-01, answered %s" % answer.get("protocolVersion")))

    return support.report(checks)


if __name__ == "__main__":
    sys.exit(main())
