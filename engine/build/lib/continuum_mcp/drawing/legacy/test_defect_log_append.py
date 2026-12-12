#!/usr/bin/env python3
"""D4: the log the server reads must grow, because the server parses from a measured offset.

Covers the host half (the bridge appends each attempt) and the server half (an offset read sees
only the new attempt). Revert either and the manifest loses the earlier attempt's element records.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import defect_support as support

sys.path.insert(0, os.environ.get("BRIDGE_DIR", "/downloads/e2e"))
try:
    import bridge
except ModuleNotFoundError:
    # The bridge is the Design Automation host half, and this archive does not ship it. A fixture
    # that cannot reach the thing it is about is not run, and it says so instead of failing for a
    # reason that has nothing to do with the defect it protects.
    print("SKIPPED: no bridge module at %s, so this fixture did not run"
          % os.environ.get("BRIDGE_DIR", "/downloads/e2e"))
    sys.exit(77)


def main():
    checks = []
    directory = tempfile.mkdtemp(prefix="logappend-")
    dest = os.path.join(directory, "run.log")
    first = os.path.join(directory, "attempt1.log")
    second = os.path.join(directory, "attempt2.log")
    with open(first, "w", encoding="utf-8") as handle:
        handle.write('{"step":"a","status":"ELEMENT","detail":"element_id=1"}\n')
        handle.write('{"step":"a","status":"PAUSED","detail":"paused"}\n')
    with open(second, "w", encoding="utf-8") as handle:
        handle.write('{"step":"b","status":"ELEMENT","detail":"element_id=2"}\n')
        handle.write('{"step":"b","status":"ELEMENT","detail":"element_id=3"}\n')
        handle.write('{"step":"b","status":"COMPLETE","detail":"ok"}\n')
    size = bridge.append_attempt(dest, first)
    checks.append(("the first attempt lands whole", size == os.path.getsize(first), size))
    offset = size
    bridge.append_attempt(dest, second)
    with open(dest, encoding="utf-8") as handle:
        total = len(handle.read().splitlines())
    checks.append(("the second attempt is appended, not written over", total == 5, total))

    base, stub, dwg = support.make_base("complete")
    server = support.load_server(base, stub, timeout=20)
    state = server.read_log(dest, offset)
    elements = [event for event in state["events"] if event.get("status") == "ELEMENT"]
    checks.append(("an offset read sees only the new attempt", len(state["events"]) == 3, len(state["events"])))
    checks.append(("and both of its element records", len(elements) == 2, len(elements)))
    return support.report(checks)


if __name__ == "__main__":
    sys.exit(main())
