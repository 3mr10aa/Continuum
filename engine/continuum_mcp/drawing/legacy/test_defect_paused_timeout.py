#!/usr/bin/env python3
"""D1: a paused run must return as soon as the add-in writes PAUSED, not when the timeout expires.

Revert the fix - drop PAUSED from read_log and the wait loop - and this fixture waits out the
timeout and fails on the elapsed time.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import defect_support as support

TIMEOUT = 20
LIMIT = 6.0


def main():
    base, stub, dwg = support.make_base("paused")
    server = support.load_server(base, stub, timeout=TIMEOUT)
    started = time.time()
    result = support.run_planned(server, base, "build", output=os.path.join(base, "out", "result.rvt"))
    elapsed = round(time.time() - started, 2)
    state = server.read_log(os.path.join(base, "runs", result.get("run_id") or "", "run.log"))
    checks = [
        ("the run reports paused", result.get("status") == "paused", result.get("status")),
        ("the run returns without waiting the " + str(TIMEOUT) + " s timeout", elapsed < LIMIT,
         str(elapsed) + " s"),
        ("read_log records the PAUSED marker", state.get("paused") is True, state.get("paused")),
        ("the question the pause carried reached the manifest", len(result.get("questions") or []) == 1,
         result.get("questions")),
    ]
    return support.report(checks)


if __name__ == "__main__":
    sys.exit(main())
