#!/usr/bin/env python3
"""Run every test_*.py here and print one summary line that says how many actually ran.

A fixture that skips (exit 77) is counted as not run and named in the summary, so the number a
reader looks at is the number of fixtures that executed.
"""
import glob
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    files = sorted(glob.glob(os.path.join(HERE, "test_*.py")))
    ran, skipped, failed = [], [], []
    for path in files:
        name = os.path.basename(path)
        result = subprocess.run([sys.executable, path], capture_output=True, text=True, timeout=600)
        tail = [line for line in (result.stdout or "").splitlines() if line.strip()]
        last = tail[-1] if tail else ""
        if result.returncode == 77:
            skipped.append((name, last))
            print("%-38s SKIPPED  %s" % (name, last))
        elif result.returncode != 0:
            failed.append((name, last))
            print("%-38s FAILED   %s" % (name, last))
        else:
            ran.append(name)
            print("%-38s ok       %s" % (name, last))
    total = len(files)
    if failed:
        summary = ("%d of %d test files ran, %d FAILED: %s"
                   % (len(ran), total, len(failed), ", ".join(name for name, _ in failed)))
        if skipped:
            summary += "; not run: " + ", ".join("%s (%s)" % (name, last) for name, last in skipped)
    elif skipped:
        summary = ("%d of %d test files ran, not run: %s"
                   % (len(ran), total, ", ".join("%s - %s" % (name, last) for name, last in skipped)))
    else:
        summary = "%d of %d test files ran, 0 failures" % (len(ran), total)
    print(summary)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
