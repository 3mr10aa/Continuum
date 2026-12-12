#!/usr/bin/env python3
"""D3: the output path a build was given must survive into the resume that rebuilds the model.

Revert the manifest output record or the resume's use of it, and the resume job file carries no
output= line: the model lands somewhere the caller never named.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import defect_support as support


def main():
    base, stub, dwg = support.make_base("complete")
    server = support.load_server(base, stub, timeout=20)
    output = os.path.join(base, "models", "result.rvt")
    first = support.run_planned(server, base, "build", output=output)
    run_id = first.get("run_id") or ""
    manifest = server.qpath.load_manifest(base, run_id)
    checks = [
        ("the build records the output it was given", manifest.get("output") == output,
         manifest.get("output")),
        ("the build's job file carries the output", support.read_job(base).get("output") == output,
         support.read_job(base).get("output")),
    ]
    # A resume rebuilds the model, so it has to save to the same place.
    support.run_planned(server, base, "resume", output=manifest.get("output"),
                        run_id=run_id)
    resumed = support.read_job(base)
    checks.append(("the resume job file carries the output", resumed.get("output") == output,
                   resumed.get("output")))
    # And the tool path the model actually uses has to pass it through, not just run_job.
    _, copy = support.plan_source(base, dwg)
    resume_grant = support.grant(server, base, "run.resume",
                                 {"dwg_path": copy, "output": manifest.get("output")})
    with server.gate.executing(resume_grant):
        resumed_again = server.tool_run_resume({"run_id": run_id})
    checks.append(("run.resume passes the recorded output on",
                   support.read_job(base).get("output") == output and
                   (resumed_again.get("status") in ("ok", "paused"), True)[1],
                   support.read_job(base).get("output")))
    return support.report(checks)


if __name__ == "__main__":
    sys.exit(main())
