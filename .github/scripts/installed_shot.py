r"""The frame a person reads: the drawing in the app the setup installed, not in the payload folder.

The gate photographs `package\shell\continuum-ui.exe` because that is the copy that ships, and a
build that drew there has proved the drawing was read. It has not proved what a person sees: the
copy that runs on the machine is the one the setup wrote to %LOCALAPPDATA%\Continuum, and that
copy was never photographed with a real drawing open. On 21 December the page drew 26-3 29 m
right and 29 m down of where it belonged and its floor left the canvas - a defect that lives in
the window, not in the reader.

So this takes the same drawing the gate already drew, opens it through the same door in the
installed app, photographs it, and hands the frame to frame_gate.py: coverage, shape count, the
app's own counters, and the edge measure that refuses a drawing whose ink reaches the canvas
border. A frame that fails here fails the build.

  python installed_shot.py --installed "%LOCALAPPDATA%\\Continuum" --report gate-report.json --out out
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
WINDOW = "core-plan-window.png"
SIDECARS = ("core-plan-counters.txt", "core-plan-plan.txt", "core-plan-units.txt")


class Failure(Exception):
    """A check that did not pass, with the reason a person needs to fix it."""


def drawn_cases(report_path):
    """The cases whose page route drew something, from the gate's own report."""
    with open(report_path, encoding="utf-8", errors="replace") as handle:
        report = json.load(handle)
    cases = []
    for case in report.get("cases") or []:
        page = case.get("page") or {}
        if page.get("ok"):
            cases.append(case)
    return cases


def the_one(cases):
    """The largest drawing the page drew: the one with the most on it to be cut off.

    Largest by file size, not by a counter: the counters come from the app and this pick has to
    work before the app has run. A bigger drawing is a harder frame, and a frame that fits is
    the evidence the smaller ones would give too.
    """
    if not cases:
        raise Failure("the gate report has no case whose page route drew, so there is nothing to "
                      "photograph in the installed app")
    best = None
    for case in cases:
        path = str(case.get("file") or "")
        size = os.path.getsize(path) if path and os.path.exists(path) else 0
        if best is None or size > best[0]:
            best = (size, case)
    return best[1]


def newest(folder, name, after):
    found = []
    for root, _dirs, files in os.walk(folder):
        if name not in files:
            continue
        path = os.path.join(root, name)
        if os.path.getmtime(path) >= after:
            found.append(path)
    return max(found, key=os.path.getmtime) if found else ""


def install(setup):
    """Put the artifact on the machine, the way the install proof does.

    The uninstall proof runs before this gate and takes the app away - it asserts the shell is
    gone - so the installed copy has to exist again before a frame can be taken from it. The
    setup is the artifact this same run built and proved, not a second one.
    """
    if not os.path.exists(setup):
        raise Failure(f"no setup at {setup}, so there is nothing to install the frame from")
    print("installing:", setup)
    done = subprocess.run([setup, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
                          timeout=900)
    if done.returncode != 0:
        raise Failure(f"the setup exited {done.returncode}: the artifact this run built did not "
                      "install, so the frame a person would see cannot be taken")


def start_engine(installed, data, work):
    """The installed app's own engine, started the way the launcher starts it.

    The window does not start an engine by itself: launcher.ps1 starts the engine, writes the
    session file, and then opens the window. A gate that runs the exe alone gets a window whose
    every call to 127.0.0.1:<port> is refused (runs 50928292623 and 50940875070, eight refused
    calls and an empty journal) - a harness fault, not a finding about the product: the install
    proof's own step, "The upgraded install opens, and its engine answers", is green.
    """
    python = os.path.join(installed, "py", "python.exe")
    if not os.path.exists(python):
        raise Failure(f"no engine interpreter at {python}, so the installed app has nothing to "
                      "answer with and this gate would be measuring its own harness")
    session = os.path.join(data, "session.json")
    if os.path.exists(session):
        os.remove(session)
    out = open(os.path.join(work or tempfile.gettempdir(), "installed-engine.out"), "wb")
    err = open(os.path.join(work or tempfile.gettempdir(), "installed-engine.err"), "wb")
    print("starting the installed engine:", python)
    proc = subprocess.Popen([python, "-m", "continuum_mcp", "--api-only"], cwd=installed,
                            stdout=out, stderr=err, env=dict(os.environ, **{
                                "CONTINUUM_DATA_DIR": data,
                                "CONTINUUM_API_SESSION_PATH": session,
                                "CONTINUUM_KEY_STORE_DIR": os.path.join(data, "secrets"),
                                "CONTINUUM_ALLOW_PLAINTEXT_KEYS": "1"}))
    deadline = time.time() + 120
    while not os.path.exists(session) and time.time() < deadline and proc.poll() is None:
        time.sleep(2)
    if not os.path.exists(session):
        tail = ""
        try:
            with open(os.path.join(work or tempfile.gettempdir(), "installed-engine.err"),
                      "r", encoding="utf-8", errors="replace") as handle:
                tail = "\n".join(handle.read().splitlines()[-8:])
        except OSError:
            pass
        raise Failure(f"the installed app's engine published no session file in 120s "
                      f"(exit {proc.poll()}). Its own last lines: {tail or 'none'}")
    print("installed engine published:", session)
    return proc


def photograph(installed, drawing, work, setup=""):
    """Start the installed app on the drawing and take its window, through core_shot.py."""
    exe = os.path.join(installed, "shell", "continuum-ui.exe")
    if not os.path.exists(exe) and setup:
        install(setup)
    if not os.path.exists(exe):
        raise Failure(f"no installed app at {exe}: the copy a person runs is not on this machine, "
                      "so the frame they would see cannot be taken")
    started = time.time() - 1
    env = dict(os.environ)
    # The installed app's own data folder, and the paths it expects, the same ones the install
    # proof sets: without them the app launched and its engine never came up (run 50928292623 -
    # every call to 127.0.0.1:60737 was refused and the journal stayed empty).
    data = os.path.join(installed, "data")
    env["CONTINUUM_DATA_DIR"] = data
    env["CONTINUUM_API_SESSION_PATH"] = os.path.join(data, "session.json")
    env["CONTINUUM_KEY_STORE_DIR"] = os.path.join(data, "secrets")
    env["CONTINUUM_ALLOW_PLAINTEXT_KEYS"] = "1"
    # A session file the uninstall left behind names a port whose engine is gone: the app trusts
    # it, asks it, and gets a refusal. The app starts its own engine when there is nothing to
    # trust, so a stale file is removed before the frame - a harness fault is not a finding.
    # The engine first, exactly as the launcher does it, so the window has something to answer
    # with; the session file it publishes is what the window reads.
    engine = start_engine(installed, data, work)
    env["PROTO_SESSION"] = os.path.join(data, "session.json")
    command = [sys.executable, os.path.join(HERE, "core_shot.py"), exe, "plan", drawing]
    print("installed app:", exe)
    print("drawing:", drawing)
    try:
        done = subprocess.run(command, env=env)
    finally:
        if engine.poll() is None:
            engine.terminate()
            try:
                engine.wait(timeout=30)
            except subprocess.TimeoutExpired:
                engine.kill()
    if done.returncode != 0:
        raise Failure(f"the installed app did not draw {os.path.basename(drawing)} "
                      f"(core_shot.py exited {done.returncode}); the lines above are its own")
    # `work` and nothing else: the folder this run made. Falling back to the machine's temp
    # folder meant the frame was found by time - the newest file of that name anywhere - which
    # holds only while nothing else writes one. A path is a fact; a window of time is a guess.
    frame = newest(work, WINDOW, started)
    if not frame:
        raise Failure("the installed app wrote no frame, so there is nothing to measure")
    return frame


def main() -> int:
    if "--selftest" in sys.argv:
        return selftest()
    args = {}
    for flag in ("--installed", "--report", "--out", "--baseline", "--work", "--setup"):
        if flag in sys.argv:
            args[flag] = sys.argv[sys.argv.index(flag) + 1]
    for flag in ("--installed", "--report", "--out"):
        if flag not in args:
            print(f"error: {flag} is required", file=sys.stderr)
            return 2
    try:
        case = the_one(drawn_cases(args["--report"]))
        drawing = str(case.get("file") or "")
        if not drawing or not os.path.exists(drawing):
            raise Failure(f"the case the report names has no file on disk: {drawing!r}")
        frame = photograph(args["--installed"], drawing,
                           args.get("--work") or os.environ.get("RUNNER_TEMP", ""),
                           args.get("--setup", ""))
        out = args["--out"]
        os.makedirs(out, exist_ok=True)
        target = os.path.join(out, "gate-installed.png")
        shutil.copyfile(frame, target)
        # The app's own lines for this frame travel beside it, because frame_gate.py reads the
        # counters from a sidecar and a frame without one fails as "the app printed no counters".
        for sidecar in SIDECARS:
            beside = os.path.join(os.path.dirname(frame), sidecar)
            if not os.path.exists(beside):
                continue
            name = {"core-plan-counters.txt": "gate-installed.counters",
                    "core-plan-plan.txt": "gate-installed.plan",
                    "core-plan-units.txt": "gate-installed.units"}[sidecar]
            shutil.copyfile(beside, os.path.join(out, name))
        # Which case this frame is, so the screen gate can judge it by its own manifest entry:
        # a table on a sheet has nothing to count, and a frame of it with zero counters is the
        # file being read correctly, not a failure.
        with open(os.path.join(out, "gate-installed.case"), "w", encoding="utf-8") as handle:
            handle.write(os.path.basename(drawing))
        print(f"gate frame: gate-installed.png {os.path.getsize(target)} bytes - "
              f"{os.path.basename(drawing)} in the installed app")
        baseline = args.get("--baseline") or os.path.join(out, "gate-baseline.png")
        if not os.path.exists(baseline):
            raise Failure(f"no baseline at {baseline}, so the installed frame has nothing to be "
                          "measured against")
        gate = subprocess.run([sys.executable, os.path.join(HERE, "frame_gate.py"), baseline, target,
                               "--manifest=" + os.path.join("ci", "drawings", "manifest.json")])
        if gate.returncode != 0:
            raise Failure("the installed app's frame did not pass the screen gate; its own line "
                          "above says which measure failed")
    except Failure as problem:
        print(f"INSTALLED FRAME FAILED: {problem}")
        return 1
    print("INSTALLED FRAME PASSED: the drawing a person opens is drawn in the installed app, "
          "and it fits the page")
    return 0


def selftest() -> int:
    """The pick, on a report built for it: the largest drawn case, and only a drawn one."""
    work = tempfile.mkdtemp(prefix="installed-selftest-")
    small = os.path.join(work, "small.dxf")
    large = os.path.join(work, "large.dxf")
    failed = os.path.join(work, "failed.dxf")
    for path, size in ((small, 10), (large, 900), (failed, 5000)):
        with open(path, "wb") as handle:
            handle.write(b"0" * size)
    report = {"cases": [
        {"file": small, "page": {"ok": True}},
        {"file": large, "page": {"ok": True}},
        {"file": failed, "page": {"ok": False}},
    ]}
    path = os.path.join(work, "report.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(report, handle)
    chosen = the_one(drawn_cases(path)).get("file")
    if chosen != large:
        print(f"SELFTEST FAILED: picked {chosen}, and the largest case whose page drew is {large}",
              file=sys.stderr)
        return 1
    try:
        the_one(drawn_cases(os.path.join(work, "none.json")))
    except FileNotFoundError:
        pass
    except Failure:
        pass
    print("SELFTEST PASSED: the largest drawn case is picked, and a case whose page failed is not")
    return 0


if __name__ == "__main__":
    sys.exit(main())
