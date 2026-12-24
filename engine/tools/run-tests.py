#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run the engine's tests, and account for every one of them.

    cd engine
    python3 tools/run-tests.py                   # the whole suite
    python3 tools/run-tests.py --per-test 20     # one test gets 20 s, then it is cut and named

Why this exists. `python -m unittest discover` prints `OK` for a suite that never ran a
third of itself: a module that cannot import becomes one loader error in the count, and a
run that hangs prints nothing at all. `OK` is then a word about the runner, not about the
code. So this runner discovers every test, runs them, and ends with one line that accounts
for each one:

    TESTS 562 discovered, 6 could not open, 556 ran, 3 skipped, 0 errors, 0 failures,
          1 did not finish (test_a_host_on_the_wrong_port_is_refused in
          test_http_contract_v2), 62.4 s wall

The time limit is **per test**, enforced inside the run by `faulthandler`: when a test
passes its limit the process prints the stack it was sitting on and stops, the runner names
it, and the run continues with the next test. A whole-run clock would only tell you that
something stopped; the stack tells you where, and the per-test limit bounds each one.

Exit code is 0 only when every discovered test either passed or skipped.
"""
from __future__ import annotations

import argparse
import faulthandler
import json
import subprocess
import sys
import time
import traceback
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: Printed by the child around each test, so a cut pass still says which test it was in and
#: which ones had already finished.
START, RESULT, DONE = "##START ", "##RESULT ", "##DONE"


# ------------------------------------------------------------------ child side
class _TracingResult(unittest.TextTestResult):
    """A result that says, line by line, what started and how it ended.

    The per-test limit lives here rather than in the parent: a timer armed before each test
    and cancelled after it bounds that test alone, so a slow suite is not mistaken for a
    hung one and a hung test costs its own limit and nothing more.
    """

    per_test: float | None = None

    def startTest(self, test):
        super().startTest(test)
        if self.per_test:
            faulthandler.dump_traceback_later(self.per_test, exit=True, file=sys.stdout)
        self._write(f"{START}{test.id()}")

    def _write(self, line):
        # The leading newline is load-bearing: unittest writes "test_name (Class) ... " with no
        # newline before it calls startTest, so a marker without one lands on the end of that
        # line and the parent can no longer see which test it was in when the run was cut.
        self.stream.write("\n" + line + "\n")
        self.stream.flush()

    def _ended(self, test, status):
        if self.per_test:
            faulthandler.cancel_dump_traceback_later()
        self._write(f"{RESULT}{test.id()} {status}")

    def addSuccess(self, test):
        super().addSuccess(test)
        self._ended(test, "ok")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._ended(test, "fail")
        self._why(test, err)

    def addError(self, test, err):
        super().addError(test, err)
        # A skip raised in setUpClass arrives here as an error; it is still a skip, and
        # counting it as a failure is the same class of lie as a green word for a run that
        # never happened.
        # `pytest.importorskip` raises `_pytest.outcomes.Skipped`, which is not a
        # `unittest.SkipTest`: the test is skipped in the runner it was written for, and
        # calling that an error here would be this tool inventing a failure.
        if (isinstance(err[1], unittest.SkipTest) or type(err[1]).__name__ == "Skipped"
                or str(err[1]).startswith("Skipped:")):
            self._ended(test, "skipped")
            return
        self._ended(test, "error")
        self._why(test, err)

    def _why(self, test, err):
        """The reason on one line, next to the result, so a cut or quiet run still says why."""
        lines = [line.strip() for line in "".join(traceback.format_exception(*err)).strip().splitlines()
                 if line.strip()]
        if lines:
            self._write(f"##WHY {test.id()} {lines[-1][:300]}")

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self._ended(test, "skipped")

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self._ended(test, "expected-failure")

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self._ended(test, "unexpected-success")


def _child(ids: list[str], per_test: float | None, start: str = "tests") -> int:
    """Run the named tests in this process. Used by the parent, not by a person.

    `start` goes on the path for the same reason `unittest discover -s` puts it there: the
    test modules are named `test_x`, not `tests.test_x`, so without it every one of them is
    an import error and the runner would report 556 tests that "failed" without running.
    """
    for entry in (str(ROOT), str(ROOT / start)):
        if entry not in sys.path:
            sys.path.insert(0, entry)
    _TracingResult.per_test = per_test
    suite = unittest.TestSuite(unittest.TestLoader().loadTestsFromNames(ids))
    runner = unittest.TextTestRunner(stream=sys.stdout, verbosity=2, resultclass=_TracingResult)
    runner.run(suite)
    print(DONE, flush=True)
    return 0


# ------------------------------------------------------------------ parent side
def discover(start: str, pattern: str):
    """Every test id under `start`, and the modules that would not import."""
    loader = unittest.TestLoader()
    suite = loader.discover(start, pattern)
    ids, broken = [], []

    def walk(item):
        if isinstance(item, unittest.TestSuite):
            for child in item:
                walk(child)
            return
        name = item.id()
        if item.__class__.__name__ == "_FailedTest" or name.startswith("unittest.loader._FailedTest"):
            broken.append({"id": name, "why": _one_line(getattr(item, "_exception", None))})
        else:
            ids.append(name)

    walk(suite)
    return ids, broken


def _one_line(error) -> str:
    if error is None:
        return "the module could not be imported"
    text = "".join(traceback.format_exception_only(type(error), error)).strip()
    return text.splitlines()[-1] if text else "the module could not be imported"


def _pass(ids: list[str], per_test: float, backstop: float, start: str = "tests"):
    """One child run. -> (results, test it was cut in or None, its stack, output, why)."""
    command = [sys.executable, str(Path(__file__).resolve()), "--child", json.dumps(ids),
               "--per-test", str(per_test), "--start", start]
    timed_out = False
    try:
        done = subprocess.run(command, cwd=str(ROOT), capture_output=True, text=True, timeout=backstop)
        out = done.stdout or ""
    except subprocess.TimeoutExpired as expired:
        raw = expired.stdout or ""
        out = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
        timed_out = True
    results, started, finished, stack, why = {}, None, False, [], {}
    for line in out.splitlines():
        if line.startswith("##WHY "):
            name, _, reason = line[6:].partition(" ")
            why[name.strip()] = reason.strip()
        elif line.startswith(START):
            started, stack = line[len(START):].strip(), []
        elif line.startswith(RESULT):
            name, _, status = line[len(RESULT):].partition(" ")
            results[name.strip()] = status.strip()
            if name.strip() == started:
                started = None
        elif line.strip() == DONE:
            finished = True
        elif started is not None:
            stack.append(line)          # faulthandler's dump, while a test was in flight
    return results, (None if finished else started), "\n".join(stack[-14:]), out, timed_out, why


def run(start: str, pattern: str, per_test: float, budget: float, quiet: bool = False) -> dict:
    began = time.time()
    ids, broken = discover(start, pattern)
    pending, results, unfinished, stacks, details, not_run = list(ids), {}, [], {}, {}, []
    passes = 0
    while pending:
        left = budget - (time.time() - began)
        if left <= 1:
            not_run += pending        # not run is not the same as run and cut: say which
            break
        passes += 1
        done, stuck, stack, out, timed_out, why = _pass(pending, per_test, left, start)
        for name, status in done.items():
            results[name] = status
        for name, status in done.items():
            if status in ("fail", "error"):
                details[name] = why.get(name) or _detail(out, name)
        pending = [name for name in pending if name not in results]
        if stuck and stuck not in results:
            unfinished.append(stuck)
            stacks[stuck] = stack
            pending = [name for name in pending if name != stuck]
        elif timed_out and not stuck:
            not_run += pending
            break
        elif not done and not timed_out:
            not_run += pending             # the child could not start at all
            break
        if not quiet:
            print(f"pass {passes}: {len(results)} finished"
                  + (f", cut at {_short(stuck)}" if stuck else ""), file=sys.stderr, flush=True)
    wall = round(time.time() - began, 1)
    skipped = sum(1 for status in results.values() if status.startswith("skipped"))
    errors = sum(1 for status in results.values() if status == "error")
    failures = sum(1 for status in results.values() if status in ("fail", "unexpected-success"))
    return {
        "discovered": len(ids) + len(broken), "could_not_open": broken, "ran": len(results),
        "skipped": skipped, "errors": errors, "failures": failures,
        "did_not_finish": unfinished, "not_run": not_run, "stacks": stacks, "details": details,
        "wall_seconds": wall, "passes": passes,
        "passed": len(results) - skipped - errors - failures,
    }


def _detail(output: str, test_id: str, lines: int = 8) -> str:
    """The child's own traceback for one failing test, trimmed to the lines that matter."""
    marker = f"RESULT{test_id} "
    kept, grabbing = [], False
    for line in output.splitlines():
        if line.startswith("FAIL: ") or line.startswith("ERROR: "):
            grabbing = test_id.split(".")[-1] in line
            kept = []
            continue
        if grabbing:
            if line.startswith((START, RESULT, DONE)):
                grabbing = False
            elif line.strip():
                kept.append(line)
    if not kept:
        return ""
    tail = [line for line in kept if not line.startswith("Traceback")]
    return "\n".join(tail[-lines:])


def _short(test_id: str) -> str:
    parts = test_id.split(".")
    return f"{parts[-1]} in {parts[-2]}" if len(parts) >= 2 else test_id


def summary_line(report: dict) -> str:
    cut = ""
    if report["did_not_finish"]:
        names = ", ".join(_short(name) for name in report["did_not_finish"][:3])
        more = "" if len(report["did_not_finish"]) <= 3 else f" and {len(report['did_not_finish']) - 3} more"
        cut = f", {len(report['did_not_finish'])} did not finish ({names}{more})"
    left = f", {len(report['not_run'])} not run (budget)" if report["not_run"] else ""
    return (f"TESTS {report['discovered']} discovered, {len(report['could_not_open'])} could not open, "
            f"{report['ran']} ran, {report['skipped']} skipped, {report['errors']} errors, "
            f"{report['failures']} failures{cut}{left}, {report['wall_seconds']} s wall")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run the engine's tests and account for every one.")
    parser.add_argument("--start", default="tests", help="folder to discover from, relative to engine/")
    parser.add_argument("--pattern", default="test_*.py")
    parser.add_argument("--per-test", type=float, default=60.0,
                        help="seconds one test may take before it is cut, named, and the run continues")
    parser.add_argument("--budget", type=float, default=1800.0, help="seconds for the whole run")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--child", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.child:
        return _child(json.loads(args.child), args.per_test, args.start)

    report = run(args.start, args.pattern, args.per_test, args.budget, quiet=args.quiet)
    if args.json:
        print(json.dumps(report, indent=1))
    else:
        for module in report["could_not_open"]:
            print(f"could not open {module['id']}: {module['why']}")
        for name in report["not_run"]:
            print(f"not run (budget) {name}")
        for name in report["did_not_finish"]:
            print(f"did not finish {name} (over {args.per_test:g} s)")
            if name in report["stacks"]:
                print(report["stacks"][name])
        for name, text in report["details"].items():
            print(f"failed {name}\n{text}")
        print(summary_line(report))
    clean = not (report["could_not_open"] or report["did_not_finish"] or report["not_run"]
                 or report["errors"] or report["failures"])
    return 0 if clean else 1


if __name__ == "__main__":
    sys.exit(main())
