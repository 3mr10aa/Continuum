#!/usr/bin/env python3
"""Host exit code, damaged-log and parser tests, with no Revit and no stand-in DLLs.

Three things are proven here.
1. The exit code of the host process decides the result. A run whose log says COMPLETE and whose
   host exited non-zero is reported as HOST_EXIT / failed, and the message names both signals.
2. A log with lines that cannot be read is reported as damaged (LOG_DAMAGED) instead of being
   described as a run that produced no marker, and a damaged log that does carry a marker says so
   in its message.
3. The parser reaches a defensible status on logs that are malformed, truncated or contradictory:
   it fails closed and never turns a broken line into a success.

Run: python3 test_host_exit.py
"""
import importlib.util
import json
import os
import stat
import sys
import tempfile
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import defect_support as support  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FAILS = []

FAKE_HOST = '''#!/usr/bin/env python3
import json, os, sys
base = os.environ["FAKE_BASE"]
marker = os.environ.get("FAKE_MARKER", "COMPLETE")
junk = os.environ.get("FAKE_JUNK", "")
code = int(os.environ.get("FAKE_EXIT", "0"))
log = None
for line in open(os.path.join(base, "job.txt"), encoding="utf-8"):
    if line.startswith("log="):
        log = line.strip().split("=", 1)[1]
if log:
    with open(log, "a", encoding="utf-8") as handle:
        if junk:
            handle.write(junk + "\\n")
        handle.write(json.dumps({"status": "coverage", "detail": "read=10 created_curves=10"}) + "\\n")
        if marker == "COMPLETE":
            handle.write(json.dumps({"status": "COMPLETE"}) + "\\n")
        elif marker == "FAILED":
            handle.write(json.dumps({"status": "FAILED", "detail": "wall build failed"}) + "\\n")
sys.exit(code)
'''


def check(name, condition, detail=""):
    print(("PASS  " if condition else "FAIL  ") + name + ("" if condition else "  -> " + str(detail)))
    if not condition:
        FAILS.append(name)


def load(base, host):
    spec = importlib.util.spec_from_file_location("srv", os.path.join(HERE, "server.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ARGS = types.SimpleNamespace(base=base, revit_exe=host, revit_console=None, timeout=10)
    return module


def fake_host():
    directory = tempfile.mkdtemp()
    path = os.path.join(directory, "fakehost.py")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(FAKE_HOST)
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
    return path


def run(host, marker, code, junk=""):
    base = tempfile.mkdtemp()
    dwg = os.path.join(base, "in.dwg")
    with open(dwg, "w", encoding="utf-8") as handle:
        handle.write("x")
    os.environ["FAKE_BASE"] = base
    os.environ["FAKE_MARKER"] = marker
    os.environ["FAKE_EXIT"] = str(code)
    os.environ["FAKE_JUNK"] = junk
    module = load(base, host)
    module.ARGS.plan_window = 600
    _, copy = support.plan_source(base, dwg)
    plan_grant = support.grant(module, base, "model.build", {"dwg_path": copy})
    with module.gate.executing(plan_grant):
        return module, base, module.run_job("build", copy)


def read_log_of(lines=None, raw=None):
    base = tempfile.mkdtemp()
    module = load(base, "unused")
    directory = os.path.join(module.runs_dir(), "r1")
    os.makedirs(directory)
    path = os.path.join(directory, "run.log")
    with open(path, "w", encoding="utf-8") as handle:
        if raw is not None:
            handle.write(raw)
        else:
            for line in lines:
                handle.write(line + "\n")
    return module.read_log(path)


def main():
    host = fake_host()

    module, base, result = run(host, "COMPLETE", 1)
    check("COMPLETE marker with host exit 1 is a failure", result["status"] == "failed"
          and result["code"] == "HOST_EXIT", result)
    check("the result says the exit code decided it", result.get("decided_by") == "host_exit", result)
    check("the message names both the marker and the exit code",
          "COMPLETE" in result["message"] and "code 1" in result["message"], result["message"])
    check("the manifest records the exit code",
          module.qpath.load_manifest(base, result["run_id"]).get("host_exit") == 1)
    status = module.tool_run_status({"run_id": result["run_id"]})
    check("run.status reports the same failure, not COMPLETE",
          status["status"] == "failed" and status["code"] == "HOST_EXIT", status)

    module, base, result = run(host, "COMPLETE", 0)
    check("COMPLETE marker with host exit 0 is ok", result["status"] == "ok"
          and result["code"] == "COMPLETE" and result.get("host_exit") == 0, result)
    check("run.status agrees", module.tool_run_status({"run_id": result["run_id"]})["code"] == "COMPLETE")

    module, base, result = run(host, "none", 0)
    check("no marker and exit 0 is a timeout, not a success", result["code"] == "RUN_TIMEOUT", result)

    module, base, result = run(host, "FAILED", 3)
    check("FAILED marker with exit 3 is HOST_EXIT and still names FAILED",
          result["code"] == "HOST_EXIT" and "FAILED" in result["message"], result)

    module, base, result = run(host, "none", 5)
    check("a host that crashed with no marker fails and names the code",
          result["status"] == "failed" and "5" in result["message"], result)

    module, base, result = run(host, "none", 0, junk="not json at all")
    check("unreadable lines with no marker is LOG_DAMAGED, not a timeout",
          result["status"] == "failed" and result["code"] == "LOG_DAMAGED", result)
    check("LOG_DAMAGED says how many lines could not be read and shows the first",
          result["malformed_lines"] == 1 and "not json at all" in result["message"], result["message"])
    check("LOG_DAMAGED says the damage decided it", result.get("decided_by") == "log_damage", result)
    status = module.tool_run_status({"run_id": result["run_id"]})
    check("run.status says LOG_DAMAGED too", status["code"] == "LOG_DAMAGED", status)

    module, base, result = run(host, "COMPLETE", 0, junk="half a line")
    check("a damaged log with a COMPLETE marker stays ok", result["status"] == "ok"
          and result["code"] == "COMPLETE", result)
    check("and its message says a line could not be read",
          result["log_damaged"] is True and "could not be read" in result["message"], result["message"])

    state = read_log_of(['{"status": "COMPLETE"', '{"status": "coverage", "detail": "read=5"}'])
    check("a truncated COMPLETE line is not believed", state["complete"] is False, state)
    check("a truncated COMPLETE line ending in a newline is counted as damage",
          state["malformed_count"] == 1, state)

    state = read_log_of(['{"status": "FAILED", "detail": "boom"}', '{"status": "COMPLETE"}'])
    check("FAILED before COMPLETE: failure wins", state["failed"] == "boom", state)

    state = read_log_of(['{"status": "COMPLETE"}', '{"status": "FAILED", "detail": "late"}'])
    check("COMPLETE before FAILED: failure wins", state["failed"] == "late", state)

    state = read_log_of(['{"status": "COMPLETE"} trailing junk'])
    check("a line with trailing junk is not believed", state["complete"] is False, state)

    state = read_log_of(['{"status": "complete"}'])
    check("a lowercase status is not accepted", state["complete"] is False, state)

    state = read_log_of(['[]', '"COMPLETE"', '{"status": "COMPLETE"}'])
    check("non-object JSON lines are skipped without crashing", state["complete"] is True, state)
    check("and they are counted as unreadable", state["malformed_count"] == 2, state)

    state = read_log_of(raw='\ufeff{"status": "COMPLETE"}\n')
    check("a byte-order mark does not lose the first line",
          state["complete"] is True and state["malformed_count"] == 0, state)

    state = read_log_of(raw='{"status": "coverage", "detail": "read=1"}\n{"status": "cov')
    check("a half-written last line is in flight, not damage",
          state["in_flight"] is True and state["malformed_count"] == 0, state)

    state = read_log_of(['{"status": "coverage", "detail": "read=5"}',
                         '{"status": "coverage", "detail": "read=9"}'])
    check("the last coverage line wins", state["coverage"] == "read=9", state)

    print("")
    if FAILS:
        print(str(len(FAILS)) + " FAILED: " + ", ".join(FAILS))
        return 1
    print("all host-exit, damaged-log and parser checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
