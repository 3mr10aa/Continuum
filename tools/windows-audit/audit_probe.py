"""One audit run: the suite, the counts, the failures, and the Windows-only probes.

Written to be run by `run-continuum-windows-audit.ps1`, which installs everything it needs and
then calls this file. It also runs on any platform on its own:

    python audit_probe.py --repo <checkout> --python <venv python> --out-json r.json --out-txt r.txt

Nothing here changes the repository. It runs the suite in a subprocess, reads the log, and writes
two result files: a JSON one and a plain-text one a person can read and send back.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

COUNT = re.compile(r"(\d+) (failed|passed|skipped|error|errors|xpassed|xfailed)")
FAILED = re.compile(r"^FAILED (\S+)(?: - (.*))?$", re.M)
SECTION = re.compile(r"^_{3,} (.+?) _{3,}$", re.M)


def run_suite(python: str, engine: Path, log_path: Path) -> dict:
    started = time.time()
    command = [python, "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider", "tests"]
    try:
        done = subprocess.run(command, cwd=str(engine), capture_output=True, text=True,
                              timeout=3600)
        output = (done.stdout or "") + (done.stderr or "")
        code = done.returncode
    except subprocess.TimeoutExpired as expired:
        output = (expired.stdout or "") + "\n[the suite was still running after one hour]"
        code = -1
    except Exception as exc:                       # noqa: BLE001 - reported, not raised
        output = f"[pytest could not be started: {type(exc).__name__}: {exc}]"
        code = -1
    log_path.write_text(output, encoding="utf-8", errors="replace")
    seconds = round(time.time() - started, 1)

    counts = {}
    for line in output.splitlines():
        if " passed" in line or " failed" in line:
            for number, word in COUNT.findall(line):
                counts[word] = int(number)
    failures = [{"test": name, "message": (message or "").strip()[:400]}
                for name, message in FAILED.findall(output)]
    tails = {}
    for match in SECTION.finditer(output):
        header = match.group(1).strip()
        rest = output[match.end():]
        stop = SECTION.search(rest)
        block = rest[:stop.start()] if stop else rest[:4000]
        # A block ends at the next failure header, or at the summary bar - otherwise the last
        # failure's "tail" is the whole summary and the warnings.
        cut = re.search(r"^=+ ", block, re.M)
        if cut:
            block = block[:cut.start()]
        lines = [line for line in block.splitlines() if line.strip()][-8:]
        tails[header.split(" ")[0]] = "\n".join(lines)
    for failure in failures:
        failure["tail"] = tails.get(failure["test"].split("::")[-1], "")
    return {"command": " ".join(command), "exit_code": code, "seconds": seconds,
            "counts": counts, "failures": failures, "log": str(log_path)}


def probe_job_object(engine: Path) -> dict:
    """What the Windows Job Object path does with its handle, counted rather than assumed.

    Two earlier versions of this probe were wrong in ways that made it quieter than the code.
    The first read the handle count without declaring the call's types, so GetCurrentProcess
    returned a truncated pseudo-handle, GetProcessHandleCount failed, and the count came back 0
    before and 0 after - which reads as "no leak" and measures nothing. The second measured one
    batch from cold, so the two handles the first child and the first ctypes load allocate were
    indistinguishable from a leak of one handle per run.

    This version warms up first, then measures two batches of twenty cycles. A handle left open
    per run shows up as +20 in the first batch and +40 by the second; one-time allocations show
    up once, before the first batch is measured.
    """
    if os.name != "nt":
        return {"ran": False, "why": "not Windows"}
    sys.path.insert(0, str(engine))
    import ctypes
    from ctypes import wintypes
    from continuum_mcp.agent import sandbox

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.GetProcessHandleCount.restype = wintypes.BOOL
    kernel32.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]

    def handle_count():
        count = wintypes.DWORD(0)
        if not kernel32.GetProcessHandleCount(kernel32.GetCurrentProcess(), ctypes.byref(count)):
            return None
        return int(count.value)

    if not handle_count():
        return {"ran": True, "measured": False, "counter_reads": handle_count(),
                "note": ("GetProcessHandleCount returned no count, so nothing here measures the "
                         "handle: read this probe as not run, never as a pass")}

    closed = {"jobs": 0, "closed_after_first": 0, "closed_after_second": 0, "handles": []}

    def one_cycle():
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        status, job = sandbox._windows_job(child, 512 * 1024 * 1024)
        sandbox._kill(child, job)
        if job is not None:
            # The handle is the thing that used to leak. Report it as a number and whether the
            # object says it is closed - never the object itself, which json cannot serialise.
            closed["jobs"] += 1
            closed["handles"].append(int(job.handle or 0))
            job.close()
            if job.closed:
                closed["closed_after_first"] += 1
            job.close()          # a second close is a no-op, not a second CloseHandle
            if job.closed:
                closed["closed_after_second"] += 1
        child.wait(timeout=30)
        return str(status)

    # Warm-up: the first child, the first ctypes load and the first job allocate handles that
    # belong to the process, not to a run. Measured once, then out of the way.
    warm_status = one_cycle()
    baseline = handle_count()

    batch = 20
    statuses = {str(warm_status): 1}
    after_first = None
    for index in range(batch * 2):
        status = one_cycle()
        statuses[str(status)] = statuses.get(str(status), 0) + 1
        if index == batch - 1:
            after_first = handle_count()
    after_second = handle_count()

    # A path where the job cannot take the process at all: the handle must be closed anyway.
    class NoHandle:
        _handle = 0

    before_failures = handle_count()
    failure_statuses = {}
    for _ in range(batch):
        status, job = sandbox._windows_job(NoHandle(), 1024 * 1024)
        failure_statuses[str(status)] = failure_statuses.get(str(status), 0) + 1
        if job is not None:
            job.close()
    after_failures = handle_count()

    def delta(later, earlier):
        if later is None or earlier is None:
            return None
        return later - earlier

    return {"ran": True, "measured": True, "cycles_per_batch": batch,
            "baseline_after_warmup": baseline,
            "after_batch_1": after_first, "growth_batch_1": delta(after_first, baseline),
            "after_batch_2": after_second, "growth_batch_2": delta(after_second, after_first),
            "statuses": statuses,
            "jobs_created": closed["jobs"],
            "jobs_closed_after_first_close": closed["closed_after_first"],
            "jobs_closed_after_second_close": closed["closed_after_second"],
            "job_handles_seen": len(set(closed["handles"])),
            "handles_before_failures": before_failures,
            "handles_after_failures": after_failures,
            "growth_failures": delta(after_failures, before_failures),
            "failure_statuses": failure_statuses,
            "leak_per_run": bool((delta(after_second, baseline) or 0) >= batch),
            "note": ("leak_per_run is true only when the two batches together grew by at least one "
                     "handle per run; any smaller growth is reported as numbers, not as a verdict")}


def probe_process_tree(engine: Path) -> dict:
    """Does stopping the sandbox child stop what the child started?

    The grandchild is created after the child has been assigned to the job, because that is the
    sandbox's own order: the job is set up before the child runs any of the model's code. A
    grandchild that already existed could not be in the job, so measuring that order would
    measure nothing.
    """
    if os.name != "nt":
        return {"ran": False, "why": "not Windows"}
    sys.path.insert(0, str(engine))
    from continuum_mcp.agent import sandbox

    def alive(pid: str) -> bool:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                             capture_output=True, text=True).stdout
        return pid in out

    code = ("import subprocess, sys, time\n"
            "print('ready', flush=True)\n"
            "time.sleep(2)\n"
            "p = subprocess.Popen([sys.executable, '-c', 'import time;time.sleep(60)'])\n"
            "print(p.pid, flush=True)\n"
            "time.sleep(60)\n")
    child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    first = child.stdout.readline().strip()
    status, job = sandbox._windows_job(child, 512 * 1024 * 1024)
    grandchild = child.stdout.readline().strip()
    time.sleep(0.5)
    sandbox._kill(child, job)
    if job is not None:
        job.close()
    time.sleep(1.5)
    return {"ran": True, "job": str(status), "child_said_first": first,
            "parent": child.pid, "grandchild": grandchild,
            "parent_alive": alive(str(child.pid)), "grandchild_alive": alive(grandchild)}


def probe_reparse(engine: Path, work: Path) -> dict:
    """A junction that points outside the workspace root: is it followed?"""
    if os.name != "nt":
        return {"ran": False, "why": "not Windows"}
    sys.path.insert(0, str(engine))
    from continuum_mcp.exceptions import PolicyDenied
    from continuum_mcp.filesystem.workspace import Workspace

    outside = work / "outside"
    outside.mkdir(parents=True, exist_ok=True)
    (outside / "secret.txt").write_text("outside the workspace", encoding="utf-8")
    root = work / "root"
    root.mkdir(parents=True, exist_ok=True)
    junction = root / "link"
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(outside)],
                          capture_output=True, text=True)
    if made.returncode != 0:
        return {"ran": True, "junction_created": False,
                "said": (made.stdout + made.stderr).strip()[:300]}
    workspace = Workspace([root])
    try:
        text = workspace.read_text("link/secret.txt")
        verdict = f"READ THROUGH THE JUNCTION: {text!r}"
    except PolicyDenied as refused:
        verdict = f"refused: {refused}"
    except Exception as exc:                       # noqa: BLE001
        verdict = f"raised {type(exc).__name__}: {exc}"
    return {"ran": True, "junction_created": True, "verdict": verdict}


def probe_code_mode(engine: Path) -> dict:
    """Does code mode work, does it refuse an import, and does it say how memory is enforced?"""
    sys.path.insert(0, str(engine))
    from continuum_mcp.agent import sandbox

    def dispatch(_name, _args):
        return True, "no tools in this probe"

    out = {}
    try:
        ok = sandbox.run_python("print(6 * 7)", dispatch)
        out["arithmetic"] = {"ok": ok.ok, "stdout": (ok.stdout or "").strip()[:200],
                             "error": (ok.error or "")[:200]}
    except Exception as exc:                       # noqa: BLE001
        out["arithmetic"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    try:
        refused = sandbox.run_python("import socket\nprint(socket.gethostname())", dispatch)
        out["socket_import"] = {"ok": refused.ok, "error": (refused.error or "")[:300],
                                "error_type": refused.error_type}
    except Exception as exc:                       # noqa: BLE001
        out["socket_import"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True)
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--out-json", required=True)
    parser.add_argument("--out-txt", required=True)
    args = parser.parse_args(argv)

    repo = Path(args.repo).resolve()
    engine = repo / "engine"
    work = Path(args.out_json).resolve().parent
    work.mkdir(parents=True, exist_ok=True)
    result = {
        "when": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "platform": {"system": platform.system(), "release": platform.release(),
                     "version": platform.version(), "machine": platform.machine(),
                     "is_windows": os.name == "nt"},
        "python": {"executable": args.python, "version": platform.python_version()},
        "repo": str(repo),
    }
    result["suite"] = run_suite(args.python, engine, work / "pytest.log")

    probes = {}
    for name, call in (("job_object", lambda: probe_job_object(engine)),
                       ("process_tree", lambda: probe_process_tree(engine)),
                       ("reparse_point", lambda: probe_reparse(engine, work)),
                       ("code_mode", lambda: probe_code_mode(engine))):
        try:
            probes[name] = call()
        except Exception as exc:                   # noqa: BLE001
            probes[name] = {"ran": False, "why": f"{type(exc).__name__}: {exc}",
                            "traceback": traceback.format_exc()[-1500:]}
    result["probes"] = probes

    Path(args.out_json).write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")

    counts = result["suite"]["counts"]
    lines = [
        "CONTINUUM audit - " + result["when"],
        f"platform: {result['platform']['system']} {result['platform']['release']} "
        f"({result['platform']['machine']})  windows={result['platform']['is_windows']}",
        f"python:   {result['python']['version']}  {result['python']['executable']}",
        "",
        "suite: " + ", ".join(f"{count} {name}" for name, count in sorted(counts.items())),
        f"exit code {result['suite']['exit_code']}, {result['suite']['seconds']}s",
        f"log: {result['suite']['log']}",
        "",
    ]
    if result["suite"]["failures"]:
        lines.append("failures:")
        for failure in result["suite"]["failures"]:
            lines.append(f"- {failure['test']}: {failure['message']}")
            for tail_line in (failure.get("tail") or "").splitlines():
                lines.append("    " + tail_line)
        lines.append("")
    else:
        lines += ["failures: none", ""]
    lines.append("windows-only probes:")
    for name, value in probes.items():
        lines.append(f"- {name}: {json.dumps(value, ensure_ascii=False)[:1200]}")
    Path(args.out_txt).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:12]))
    print(f"\nresult files:\n  {args.out_txt}\n  {args.out_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
