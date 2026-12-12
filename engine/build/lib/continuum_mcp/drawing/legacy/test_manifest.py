#!/usr/bin/env python3
"""The manifest rules, and the two tools that expose them.

Unit checks on manifest.py, then a real stdio session against a manifest written by hand, so the
schema is proven without Revit: nothing here needs a drawing, an add-in or a run.
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import defect_support as support  # noqa: E402
sys.path.insert(0, HERE)
import manifest as mf

FAILS = []


def check(name, condition, detail=""):
    print(("PASS  " if condition else "FAIL  ") + name + (("  -> " + detail) if detail and not condition else ""))
    if not condition:
        FAILS.append(name)


def good_record(path):
    counts = {"candidate_curves": 10, "created": 6, "refused": 2, "questions_open": 2}
    return {
        "run_id": "run-test-1",
        "route": "desktop-revit",
        "drawing": path,
        "dwg_sha256": mf.dwg_hash(path),
        "host": {"exe": "Revit.exe", "route": "desktop-revit", "supported": True},
        "counts": dict(counts),
        "coverage": mf.coverage_line(counts),
        "elements": [
            {"element_id": "10", "kind": "wall", "rule_id": "R-WALL", "layer": "S-WALL", "handle": "10", "curve": "0.0,0.0"},
            {"element_id": "1F", "kind": "grid", "rule_id": "R-GRID", "layer": "S-GRID", "handle": "1F"},
            {"element_id": "2A", "kind": "column", "rule_id": "R-COLUMN", "layer": "S-COLS", "handle": "2A"},
        ],
        "questions": [], "corrections": [], "refusals": [],
    }


def unit_checks(root):
    dwg = os.path.join(root, "plan.dwg")
    with open(dwg, "wb") as handle:
        handle.write(b"AC1032 stand-in, not a real drawing\n")
    record = good_record(dwg)

    check("a well-formed manifest validates", mf.validate(record) == [], str(mf.validate(record))[:300])
    check("dwg_hash matches hashlib", record["dwg_sha256"] == hashlib.sha256(open(dwg, "rb").read()).hexdigest())

    check("a route that is a list is rejected",
          any("single string" in p for p in mf.validate(dict(record, route=["desktop-revit", "local-console"]))))
    check("a route outside the set is rejected",
          any("not one of" in p for p in mf.validate(dict(record, route="cloud-something"))))

    bad = dict(record)
    bad.pop("refusals")
    check("a missing refusals array is rejected", any("missing key: refusals" in p for p in mf.validate(bad)))
    check("a short dwg hash is rejected",
          any("64 lowercase hex" in p for p in mf.validate(dict(record, dwg_sha256="abc"))))

    bad = json.loads(json.dumps(record))
    bad["counts"]["created"] = 5
    problems = mf.validate(bad)
    check("a coverage sum that does not reconcile is rejected", any("does not reconcile" in p for p in problems))
    check("the reconciliation message carries the arithmetic", any("= 9" in p for p in problems if "reconcile" in p))

    bad = json.loads(json.dumps(record))
    bad["coverage"] = "created=6 refused=2 questions_open=2 candidate_curves=99"
    check("a coverage line that disagrees with the counts is rejected",
          any("does not match the counts" in p for p in mf.validate(bad)))

    bad = json.loads(json.dumps(record))
    bad["elements"][0].pop("rule_id")
    check("an element with no rule id is rejected", any("has no rule_id" in p for p in mf.validate(bad)))

    bad = json.loads(json.dumps(record))
    bad["elements"][0].pop("layer")
    check("an element with no source layer is rejected", any("has no layer" in p for p in mf.validate(bad)))

    bad = json.loads(json.dumps(record))
    bad["elements"][0].pop("curve")
    bad["elements"][0].pop("handle")
    check("an element with neither handle nor curve is rejected",
          any("neither a source handle nor a curve" in p for p in mf.validate(bad)))

    bad = json.loads(json.dumps(record))
    bad["elements"][0]["mapping"] = {"S-WALL": "wall"}
    check("an element repeating the mapping table is rejected",
          any("repeats the mapping" in p for p in mf.validate(bad)))

    bad = json.loads(json.dumps(record))
    bad["elements"][1]["element_id"] = "10"
    check("a duplicate element id is rejected", any("repeats element_id" in p for p in mf.validate(bad)))

    counts = {"candidate_curves": 41, "created": 30, "refused": 6, "questions_open": 5}
    check("the coverage line is the one shape",
          mf.coverage_line(counts) == "created=30 refused=6 questions_open=5 candidate_curves=41",
          mf.coverage_line(counts))

    summary = mf.summary(record)
    check("the summary carries no element list", isinstance(summary["elements"], int))
    check("the summary counts the elements", summary["elements"] == 3)
    check("the summary reports the validator verdict", summary["problems"] == [])
    check("the summary is smaller than the whole record",
          len(json.dumps(summary)) < len(json.dumps(record)) / 2,
          str(len(json.dumps(summary))) + " vs " + str(len(json.dumps(record))))

    page = mf.element_page(record)
    check("the page returns every element in handle order",
          [e["element_id"] for e in page["elements"]] == ["10", "1F", "2A"], str(page["elements"]))
    ranged = mf.element_page(record, "1F", "2A")
    check("a handle range filters on the integer value", ranged["count"] == 2 and ranged["returned"] == 2)
    limited = mf.element_page(record, limit=1)
    check("the limit caps the page and the count still reports the total",
          limited["returned"] == 1 and limited["count"] == 3)

    thin = json.dumps(record["elements"][0])
    fat = dict(record["elements"][0])
    fat["mapping"] = {"S-WALL": "wall", "S-COLS": "column", "S-GRID": "grid", "SLAB": "floor"}
    check("one rule id costs less than a repeated table",
          len(thin) < len(json.dumps(fat)), str(len(thin)) + " vs " + str(len(json.dumps(fat))))
    return record


def stdio_checks(root, record):
    base = os.path.join(root, "state")
    run_dir = os.path.join(base, "runs", record["run_id"])
    os.makedirs(run_dir)
    with open(os.path.join(run_dir, "manifest.json"), "w") as handle:
        json.dump(record, handle, indent=2)

    proc = subprocess.Popen([sys.executable, os.path.join(HERE, "server.py"), "--base", base],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
    next_id = [0]

    def call(method, params=None, notify=False):
        if method == "tools/call":
            params = support.with_plan(base, params)
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        if not notify:
            next_id[0] += 1
            message["id"] = next_id[0]
        proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.flush()
        if notify:
            return None
        return json.loads(proc.stdout.readline())

    def body(response):
        return json.loads(response["result"]["content"][0]["text"])

    call("initialize", {"protocolVersion": "2025-06-18"})
    call("notifications/initialized", notify=True)
    names = [tool["name"] for tool in call("tools/list")["result"]["tools"]]
    check("the surface carries run.manifest", "run.manifest" in names)
    check("the surface carries entities.list", "entities.list" in names)

    summary = body(call("tools/call", {"name": "run.manifest", "arguments": {"run_id": record["run_id"]}}))
    check("run.manifest answers with the summary", summary["status"] == "ok", json.dumps(summary)[:200])
    check("the summary names the route", summary.get("route") == "desktop-revit")
    check("a valid manifest reports no problems", summary.get("problems") in (None, []), json.dumps(summary)[:200])

    detail = body(call("tools/call", {"name": "run.manifest",
                                      "arguments": {"run_id": record["run_id"], "detail": True}}))
    check("detail returns the whole manifest", len(detail["manifest"]["elements"]) == 3)
    check("detail carries the element records, not a table",
          all("mapping" not in element for element in detail["manifest"]["elements"]))

    listed = body(call("tools/call", {"name": "entities.list",
                                      "arguments": {"run_id": record["run_id"],
                                                    "handle_from": "1F", "handle_to": "2A"}}))
    check("entities.list honours the handle range", listed["returned"] == 2, json.dumps(listed)[:200])
    check("entities.list names the run it read", listed["run_id"] == record["run_id"])

    missing = body(call("tools/call", {"name": "run.manifest", "arguments": {"run_id": "run-does-not-exist"}}))
    check("a run with no manifest is refused by name", missing.get("code") == "NO_MANIFEST",
          json.dumps(missing)[:200])

    proc.stdin.close()
    proc.wait(timeout=10)
    check("the server exits cleanly", proc.returncode == 0)


def main():
    root = tempfile.mkdtemp(prefix="manifesttest-")
    record = unit_checks(root)
    stdio_checks(root, record)
    print("")
    if FAILS:
        print("FAILED: " + ", ".join(FAILS))
        return 1
    print("all manifest checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
