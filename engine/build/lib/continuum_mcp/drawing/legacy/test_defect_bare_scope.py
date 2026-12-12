#!/usr/bin/env python3
"""D5: 07e's bare map.<layer> scope must resolve, and the add-in's Job.cs must keep appending its log.

This one runs the add-in's own Job.cs source through the jobtests harness, because both defects live
in C#. Revert Job.cs and the harness fails; skip it and it says so out loud rather than passing.
"""
import os
import shutil
import subprocess
import sys

DOTNET = os.environ.get("DOTNET", os.path.expanduser("~/.dotnet/dotnet"))
PROJECT = "/downloads/build/jobtests"
ADDIN = os.environ.get("ADDIN_SRC", "/downloads/build/revit")


def main():
    checks = []
    if not os.path.exists(DOTNET):
        # A skip is not a pass: exit 77 so the suite summary counts this fixture as not run instead
        # of letting a green line stand for a test that never executed.
        print("SKIPPED: no dotnet at " + DOTNET + ", so this fixture did not run")
        return 77
    run = subprocess.run([DOTNET, "run", "-c", "Release", "--project", PROJECT,
                          "-p:AddinSrc=" + ADDIN],
                         capture_output=True, text=True, timeout=300)
    output = (run.stdout or "") + (run.stderr or "")
    checks.append(("the add-in contract harness passes", run.returncode == 0, output[-400:]))
    checks.append(("the log appends across attempts (D4, add-in half)",
                   "ok   D4 log appends across attempts" in output, output[-400:]))
    checks.append(("a bare map.<layer> scope resolves (D5)",
                   "ok   D5 bare map.<layer> resolves" in output, output[-400:]))
    return report(checks)


def report(checks):
    failures = 0
    for name, ok, detail in checks:
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else " :: " + str(detail)))
        if not ok:
            failures += 1
    print(str(len(checks)) + " checks, " + str(failures) + " failures")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
