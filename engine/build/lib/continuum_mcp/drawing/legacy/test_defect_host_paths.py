#!/usr/bin/env python3
"""D6: the job file the engine receives must not carry this machine's paths.

The server writes host paths; the engine can only see the names the WorkItem downloads. Revert the
bridge's translation and doc.SaveAs receives /downloads/... inside Windows, the job fails on a
missing output, and this fixture sees the host paths unchanged.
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
    directory = tempfile.mkdtemp(prefix="paths-")
    source = os.path.join(directory, "job.txt")
    destination = os.path.join(directory, "job.for-engine.txt")
    body = [
        "mode=build",
        "dwg=/downloads/run/input.dwg",
        "log=/downloads/state/runs/run-1/run.log",
        "run_id=run-1",
        "map.S-WALL=wall",
        "refuse.layer:X-ANNO=annotation, not geometry to convert",
        "correct.drawing:*=C-UNITS-MM",
        "output=/downloads/state/result.rvt",
        "dump=/downloads/state/dump.json",
    ]
    with open(source, "w", encoding="utf-8") as handle:
        handle.write("\n".join(body) + "\n")
    changed = bridge.translate(source, destination)
    with open(destination, encoding="utf-8") as handle:
        translated = [line.rstrip("\n") for line in handle]
    checks = [
        ("the drawing path becomes the engine's own name", "dwg=input.dwg" in translated, translated),
        ("the log path becomes the engine's own name", "log=run.log" in translated, translated),
        ("the output path becomes the engine's own name", "output=result.rvt" in translated, translated),
        ("the dump path becomes the engine's own name", "dump=dump.json" in translated, translated),
        ("no host path survives", not any("/downloads" in line for line in translated), translated),
        ("the decisions are copied byte for byte",
         [line for line in translated if line.startswith(("map.", "refuse.", "correct."))] ==
         [line for line in body if line.startswith(("map.", "refuse.", "correct."))], translated),
        ("the order is preserved", [line.split("=")[0] for line in translated] ==
         [line.split("=")[0] for line in body], translated),
        ("every rewrite is recorded for the report", len(changed) == 4, changed),
    ]
    return support.report(checks)


if __name__ == "__main__":
    sys.exit(main())
