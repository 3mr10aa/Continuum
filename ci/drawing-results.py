#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""What the drawing tests did on the one machine that has the drawings, in a file that travels.

The reader's suite carries 44 tests that need a real drawing, and the CI runner has none of them:
on every push those 44 skip and the job is green. A green tick over tests that never ran is the
defect this project keeps meeting, and it cannot be fixed by failing the CI run - the drawings are
Amr's, they are not in this repository, and a required-drawings run on a machine without them
fails for the only reason it could.

So the evidence travels instead. This script runs on the machine that has the drawings, writes the
table below, and ci/bundle.sh refuses to make a bundle that does not carry it:

    python3 ci/drawing-results.py                       # run the suite, write ci/drawings/suite-results.json
    python3 ci/drawing-results.py --check <file> --expect-sha <sha>

One row per drawing in the map the tests use, so a drawing cannot be quietly dropped from the
table. `outcome` is what happened to it, in its own words:

    read      a model came out; classified is the bodies it carries, unclassified the bodies that
              carry no category (a body the page cannot name is a body the table cannot count)
    refused   the reader refused it by name, and the reason is the reader's own sentence
    missing   the file is not on this machine, and the reason says where it looked

What this does not prove: that the drawing is drawn correctly. It proves the suite ran, on this
tree, and what each drawing came out as - the frames from the gate are what show the screen.
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join("ci", "drawings", "suite-results.json")
SUITE = os.path.join("engine", "continuum_mcp", "reader", "tests")


def drawing_map():
    """The map the tests read, imported rather than copied: a second list would drift."""
    sys.path.insert(0, os.path.join(ROOT, "engine"))
    from continuum_mcp.reader.tests.conftest import DRAWINGS
    return DRAWINGS


def run_suite():
    """The drawing-marked tests, one run, and the summary line the runner prints."""
    env = dict(os.environ)
    env.pop("CONTINUUM_DRAWINGS_REQUIRED", None)
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-rs", "-m", "needs_drawing",
         "continuum_mcp/reader/tests", "-p", "no:cacheprovider"],
        cwd=os.path.join(ROOT, "engine"), env=env, capture_output=True, text=True)
    out = completed.stdout + completed.stderr
    summary = ""
    for line in out.splitlines():
        if " passed" in line or " failed" in line or " skipped" in line:
            summary = line.strip()
    counts = {}
    parts = summary.replace(",", " ").split()
    for index, part in enumerate(parts):
        if part in ("passed", "failed", "skipped", "xfailed", "xpassed", "error", "errors"):
            # pytest writes the number before the word: "1 failed, 34 passed in 61.65s"
            if index and parts[index - 1].isdigit():
                counts[part] = int(parts[index - 1])
    return {"summary": summary, "exit": completed.returncode,
            "passed": counts.get("passed", 0), "failed": counts.get("failed", 0),
            "skipped": counts.get("skipped", 0), "xfailed": counts.get("xfailed", 0),
            "output_tail": "\n".join(out.strip().splitlines()[-40:])}


def measure(name, path):
    """One drawing, through the same door the tests use."""
    if path is None:
        return {"name": name, "outcome": "missing",
                "reason": "the drawing is named by an environment variable that is not set"}
    if not os.path.exists(str(path)):
        return {"name": name, "outcome": "missing",
                "reason": "not on this machine: %s" % path}
    sys.path.insert(0, os.path.join(ROOT, "engine"))
    from continuum_mcp.reader import Refusal, build_model
    try:
        model = build_model(str(path))
    except Refusal as refusal:
        return {"name": name, "outcome": "refused", "reason": str(refusal)}
    except Exception as error:  # a crash is not a refusal, and it is not a pass either
        return {"name": name, "outcome": "refused",
                "reason": "%s: %s" % (type(error).__name__, error)}
    elements = model.get("elements") or []
    classified = sum(1 for element in elements if (element.get("category") or "").strip())
    return {"name": name, "outcome": "read", "reason": "",
            "elements": len(elements), "classified": classified,
            "unclassified": len(elements) - classified,
            "unclassified_layers": len(model.get("unclassified_layers") or [])}


def write(args):
    dirty = [line for line in subprocess.run(["git", "-C", ROOT, "status", "--porcelain"],
                                             capture_output=True, text=True).stdout.splitlines()
             if OUT not in line]
    if dirty:
        sys.stderr.write("refusing to measure: the tree has uncommitted changes, so there is no "
                         "commit these results would be about\n")
        for line in dirty[:10]:
            sys.stderr.write("  %s\n" % line)
        return 1
    drawings = drawing_map()
    rows = [measure(name, drawings[name]) for name in sorted(drawings)]
    result = {
        "form": "drawing suite results",
        "why": ("The reader's drawing tests skip on a machine without the drawings, and the CI "
                "has none of them. This file is the evidence that they ran somewhere, on a named "
                "tree. ci/bundle.sh refuses a bundle that does not carry it."),
        "measured_tree": args.tree or subprocess.run(
            ["git", "-C", ROOT, "rev-parse", "HEAD"], capture_output=True, text=True
        ).stdout.strip(),
        "measured_at": subprocess.run(
            ["date", "-u", "+%Y-%m-%dT%H:%M:%SZ"], capture_output=True, text=True).stdout.strip(),
        "machine": os.environ.get("COMPUTERNAME") or os.uname().nodename,
        "suite": run_suite(),
        "drawings": rows,
    }
    out = os.path.join(ROOT, OUT)
    with open(out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=1, sort_keys=True)
        handle.write("\n")
    print("wrote %s: measured %s, suite %s" % (OUT, result["measured_tree"][:9], result["suite"]["summary"]))
    for row in rows:
        print("  %-14s %-8s %s" % (row["name"], row["outcome"],
                                   row.get("reason") or
                                   ("%s bodies, %s classified, %s unclassified" % (
                                       row.get("elements"), row.get("classified"), row.get("unclassified")))))
    return 0


def check(args):
    # The file is read out of the commit being bundled, not off this disk: a copy on disk that
    # nobody committed is a result the bundle does not carry, and reading it would let the check
    # pass over evidence that never travels.
    committed = subprocess.run(["git", "-C", ROOT, "show", "%s:%s" % (args.expect_sha, OUT)],
                               capture_output=True, text=True)
    if committed.returncode != 0:
        sys.stderr.write("refusing to bundle: the commit being bundled (%s) does not carry %s - "
                         "evidence on this disk and not in the bundle does not travel\n"
                         % (args.expect_sha[:9], OUT))
        return 1
    try:
        result = json.loads(committed.stdout)
    except ValueError as error:
        sys.stderr.write("refusing: %s in %s is not readable json: %s\n"
                         % (OUT, args.expect_sha[:9], error))
        return 1
    expect = args.expect_sha
    measured = result.get("measured_tree", "")
    suite = result.get("suite") or {}
    problems = []
    if measured != expect:
        # The one commit that may sit between the measurement and the bundle is the commit that
        # adds this file: a results file cannot name the commit that contains it.
        parent = subprocess.run(["git", "-C", ROOT, "rev-parse", expect + "^"],
                                capture_output=True, text=True).stdout.strip()
        touched = subprocess.run(["git", "-C", ROOT, "diff", "--name-only", parent, expect],
                                 capture_output=True, text=True).stdout.split()
        if measured != parent or touched != [OUT]:
            problems.append("the results are for %s, and this bundle carries %s - results on "
                            "another commit are a memory, not a result" % (measured[:9], expect[:9]))
    if suite.get("exit") != 0:
        problems.append("the suite run exited %s: %s" % (suite.get("exit"), suite.get("summary")))
    if suite.get("failed"):
        problems.append("%s test(s) failed: %s" % (suite.get("failed"), suite.get("summary")))
    carried = subprocess.run(["git", "-C", ROOT, "cat-file", "-e", "%s:%s" % (expect, OUT)],
                             capture_output=True).returncode == 0
    if not carried:
        problems.append("the commit being bundled (%s) does not carry %s: evidence on this disk "
                        "and not in the bundle does not travel" % (expect[:9], OUT))
    if not suite.get("passed"):
        problems.append("the suite run reports no passing test: %s" % suite.get("summary"))
    rows = result.get("drawings") or []
    names = {row.get("name") for row in rows}
    try:
        expected = set(drawing_map())
    except Exception as error:
        sys.stderr.write("refusing: the drawing map cannot be read here (%s), so the table cannot "
                         "be compared with it\n" % error)
        return 1
    if names != expected:
        problems.append("the table lists %s and the tests use %s"
                        % (sorted(names), sorted(expected)))
    if not any(row.get("outcome") == "read" for row in rows):
        problems.append("no drawing was read: a table of misses is not evidence")
    if problems:
        sys.stderr.write("refusing to bundle: the drawing suite results do not hold up\n")
        for problem in problems:
            sys.stderr.write("  %s\n" % problem)
        return 1
    read = [row for row in rows if row.get("outcome") == "read"]
    print("drawing results %s: %s, %d of %d drawings read (%s)"
          % (measured[:9], suite.get("summary"),
             len(read), len(rows), ", ".join(row["name"] for row in read)))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", default=None, help="a results file to check instead of writing one")
    parser.add_argument("--expect-sha", default=None, help="the commit the bundle carries")
    parser.add_argument("--tree", default=None, help="record this commit as the measured tree")
    args = parser.parse_args(argv)
    if args.check:
        return check(args)
    return write(args)


if __name__ == "__main__":
    sys.exit(main())
