#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""What the drawing tests did on the machine that has the drawings, in a file that travels.

The reader's suite carries 44 tests that need a real drawing, and the CI runner has none of them:
on every push those 44 skip and the job reads green. A green tick over tests that never ran is the
defect this project keeps meeting, and it cannot be fixed by failing the CI run - the drawings are
Amr's, they are not in this repository, and a required-drawings run on a machine without them
fails for the only reason it could.

So the corpus is declared in one place - ci/drawings/corpus.json names the folder variable and
every drawing in it - and the evidence travels:

    python3 ci/drawing-results.py --fill-hashes        # fill in the sha256 of each file present
    python3 ci/drawing-results.py                      # run the suite, write the results table
    python3 ci/drawing-results.py --check --expect-sha <sha>

The table has one row per drawing in the corpus, so a drawing cannot be quietly dropped from it:

    read      a model came out; classified is the bodies it carries, unclassified the bodies that
              carry no category (a body the page cannot name is a body the table cannot count)
    refused   the reader refused it by name, and the reason is the reader's own sentence
    missing   the file is not there, and the reason says which variable or folder was looked in

What this does not prove: that the drawing is drawn correctly. It proves the suite ran, on this
tree, over these files - the frames from the gate are what show the screen.
"""
import argparse
import collections
import hashlib
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CORPUS = os.path.join("ci", "drawings", "corpus.json")
OUT = os.path.join("ci", "drawings", "suite-results.json")
SUFFIXES = (".dwg", ".dxf", ".rvt", ".ifc")


def corpus():
    """The declared place, read once: the folder variable and every drawing in it."""
    with open(os.path.join(ROOT, CORPUS), encoding="utf-8") as handle:
        data = json.load(handle)
    root = os.environ.get(data["root_env"]) or None
    entries = {}
    for entry in data["drawings"]:
        if entry.get("env"):
            value = os.environ.get(entry["env"]) or None
            entries[entry["name"]] = (entry, value or None)
        else:
            entries[entry["name"]] = (
                entry, (os.path.join(root, entry["file"]) if root else None))
    return data, entries


EXCLUSIONS = os.path.join("ci", "drawings", "exclusions.json")


def exclusions():
    """Layers that are excluded by a written reason, and nothing else.

    Empty by default, on purpose. A layer is not excluded because its name looks like furniture
    or because excluding it makes a number smaller: somebody writes the layer and the reason, and
    until then its primitives count as unread. Terreno is terrain and VIEWPORTS is a sheet frame -
    those are reasons. M-THIN and A-CASE on a hall plan are not reasons until somebody says what
    they are and why the building does not need them.
    """
    path = os.path.join(ROOT, EXCLUSIONS)
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    return {name: entry.get("reason") or "" for name, entry in (data.get("layers") or {}).items()}


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def run_suite(logs=None):
    """The drawing-marked tests, and the summary line the runner prints.

    One run of the whole directory is the normal shape. `--suite-log` takes runs that were made
    separately - one per file, the way the Windows step does it - because a suite that grows past
    a single command's time limit is still a suite that has to be recorded, and splitting it is
    better than not running it.
    """
    if logs:
        runs = []
        for path in logs:
            with open(path, encoding="utf-8") as handle:
                runs.append(json.load(handle))
        total = {"passed": 0, "failed": 0, "skipped": 0, "xfailed": 0, "exit": 0}
        for run in runs:
            for key in ("passed", "failed", "skipped", "xfailed"):
                total[key] += run.get(key) or 0
            if run.get("exit"):
                total["exit"] = run["exit"]
        total["summary"] = "; ".join("%s: %s" % (run["file"], run["summary"]) for run in runs)
        total["runs"] = runs
        return total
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


def measure(name, entry, path, root_env):
    """One drawing, through the same door the tests use."""
    row = {"name": name, "file": entry.get("file") or entry.get("env"),
           "sha256_expected": entry.get("sha256"), "sha256_actual": None, "hash_ok": None}
    if path is None:
        row.update({"outcome": "missing",
                    "reason": "the corpus is not declared: set %s (ci/drawings/corpus.json)"
                              % (entry.get("env") or root_env)})
        return row
    if not os.path.exists(path):
        row.update({"outcome": "missing", "reason": "not there: %s" % path})
        return row
    if entry.get("directory"):
        files = [one for one in sorted(os.listdir(path))
                 if os.path.splitext(one)[1].lower() in SUFFIXES]
        row.update({"outcome": "read" if files else "missing",
                    "reason": "" if files else "the folder holds no drawing: %s" % path,
                    "elements": None, "classified": None, "unclassified": None,
                    "files": len(files)})
        return row
    row["sha256_actual"] = sha256_of(path)
    row["hash_ok"] = (row["sha256_expected"] == row["sha256_actual"]
                      if row["sha256_expected"] else None)
    sys.path.insert(0, os.path.join(ROOT, "engine"))
    from continuum_mcp.reader import Refusal, build_model
    try:
        model = build_model(path)
    except Refusal as refusal:
        row.update({"outcome": "refused", "reason": str(refusal)})
        return row
    except Exception as error:  # a crash is not a refusal, and it is not a pass either
        row.update({"outcome": "refused", "reason": "%s: %s" % (type(error).__name__, error)})
        return row
    elements = model.get("elements") or []
    classified = sum(1 for element in elements if (element.get("category") or "").strip())
    counts = model.get("counts") or {}
    # A body that carries a category is not the same as a drawing that was read. The layers below
    # hold geometry that became no body at all, and they are named here because a count of bodies
    # beside a count of nothing reads as a success - the thing this project keeps getting wrong.
    empty = [entry for entry in (model.get("unclassified_layers") or [])
             if entry.get("primitives")]
    # The number that governs this gate is not how many bodies came out - it is how many
    # primitives went into none. A drawing can yield 441 bodies and still leave 27,242 pieces of
    # its own geometry unread, and a count of bodies beside a count of nothing reads as a pass.
    # A primitive is read when it is inside a body, or when a declared exclusion names its layer
    # and gives a reason. Everything else is unread, and it is counted here, not explained away.
    unmodelled = counts.get("unmodelled")
    no_role = sum(entry["primitives"] for entry in empty)
    declared = exclusions()
    excluded = 0
    for entry in (model.get("unclassified_layers") or []):
        if declared.get(entry.get("layer")):
            excluded += entry.get("primitives") or 0
    # Two numbers, two names, because one field named "unread" that meant "not in a body" let a
    # reader take 51,998 from this file and 0 from the ledger inside the same object. The gate's
    # number is primitives_not_in_a_body. "Unread" means one thing only: the ledger says no rule
    # read that primitive, and that number is read out of the ledger here, not computed again.
    not_in_a_body = None if unmodelled is None else unmodelled - excluded
    ledger = model.get("ledger") or {}
    unread_by_ledger = sum(int(entry.get("unread") or 0)
                           for entry in (ledger.get("types") or {}).values())
    row.update({"outcome": "read", "reason": "", "elements": len(elements),
                "classified": classified, "unclassified": len(elements) - classified,
                "categories": dict(sorted(collections.Counter(
                    element.get("category") for element in elements).items())),
                "primitives": counts.get("primitives"),
                "modelled": counts.get("modelled"),
                "unmodelled": counts.get("unmodelled"),
                "primitives_not_in_a_body": not_in_a_body,
                "primitives_unread": unread_by_ledger,
                "primitives_unread_source": "ledger.types[].unread",
                "records_unread_by_type": ledger.get("unread_types") or {},
                "primitives_on_layers_with_no_role": no_role,
                "primitives_not_in_a_body_on_layers_that_name_a_role":
                    None if unmodelled is None else unmodelled - no_role,
                "primitives_excluded_by_declared_reason": excluded,
                "exclusions_declared": len(declared),
                "layers_without_a_body": len(empty),
                "primitives_without_a_body": sum(entry["primitives"] for entry in empty),
                "layers_without_a_body_names": ["%s (%d)" % (entry["layer"], entry["primitives"])
                                                for entry in empty]})
    return row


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
    data, entries = corpus()
    rows = [measure(name, entries[name][0], entries[name][1], data["root_env"])
            for name in sorted(entries)]
    result = {
        "form": "drawing suite results",
        "suite_logs": args.suite_log or [],
        "why": ("The reader's drawing tests skip on a machine without the drawings, and the CI "
                "has none of them. This file is the evidence that they ran somewhere, on a named "
                "tree, over a named corpus. ci/bundle.sh refuses a bundle that does not carry it."),
        "corpus": CORPUS,
        "corpus_root_env": data["root_env"],
        "measured_tree": args.tree or subprocess.run(
            ["git", "-C", ROOT, "rev-parse", "HEAD"], capture_output=True, text=True
        ).stdout.strip(),
        "measured_at": subprocess.run(
            ["date", "-u", "+%Y-%m-%dT%H:%M:%SZ"], capture_output=True, text=True).stdout.strip(),
        "machine": os.environ.get("COMPUTERNAME") or os.uname().nodename,
        "suite": run_suite(args.suite_log),
        "drawings": rows,
    }
    with open(os.path.join(ROOT, OUT), "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=1, sort_keys=True)
        handle.write("\n")
    print("wrote %s: measured %s, suite %s"
          % (OUT, result["measured_tree"][:9], result["suite"]["summary"]))
    for row in rows:
        if row["outcome"] != "read":
            print("  %-14s %-8s %s" % (row["name"], row["outcome"], row.get("reason")))
            continue
        print("  %-14s read     %s of %s primitives are in no body (%s on layers that name a role, %s on "
              "layers with no role, %s excluded by a declared reason) | %s bodies %s | unread by the ledger %s | layers with "
              "geometry and no body: %s"
              % (row["name"], row.get("primitives_not_in_a_body"), row.get("primitives"),
                 row.get("primitives_not_in_a_body_on_layers_that_name_a_role"),
                 row.get("primitives_on_layers_with_no_role"),
                 row.get("primitives_excluded_by_declared_reason"),
                 row.get("elements"), row.get("categories"), row.get("primitives_unread"),
                 ", ".join(row.get("layers_without_a_body_names") or []) or "none"))
    return 0


def fill_hashes():
    """Write in the sha256 of every file that is here, and refuse when one has changed."""
    data, entries = corpus()
    changed, filled, absent = [], [], []
    for entry in data["drawings"]:
        path = entries[entry["name"]][1]
        if entry.get("directory"):
            continue
        if path is None or not os.path.exists(path):
            absent.append(entry["name"])
            continue
        actual = sha256_of(path)
        if entry.get("sha256") and entry["sha256"] != actual:
            changed.append("%s: declared %s, this file is %s"
                           % (entry["name"], entry["sha256"][:12], actual[:12]))
        elif not entry.get("sha256"):
            entry["sha256"] = actual
            filled.append(entry["name"])
    if changed:
        sys.stderr.write("refusing to fill: a file no longer matches the hash written beside it\n")
        for line in changed:
            sys.stderr.write("  %s\n" % line)
        return 1
    with open(os.path.join(ROOT, CORPUS), "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=1)
        handle.write("\n")
    print("hashes: filled %s; not here: %s"
          % (", ".join(filled) or "none", ", ".join(absent) or "none"))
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
    if not suite.get("passed"):
        problems.append("the suite run reports no passing test: %s" % suite.get("summary"))
    rows = result.get("drawings") or []
    names = {row.get("name") for row in rows}
    try:
        _, entries = corpus()
        expected = set(entries)
    except Exception as error:
        sys.stderr.write("refusing: the corpus cannot be read here (%s), so the table cannot be "
                         "compared with it\n" % error)
        return 1
    if names != expected:
        problems.append("the table lists %s and the corpus names %s"
                        % (sorted(names), sorted(expected)))
    if not any(row.get("outcome") == "read" for row in rows):
        problems.append("no drawing was read: a table of misses is not evidence")
    for row in rows:
        if row.get("hash_ok") is False:
            problems.append("%s: the file is not the one the corpus declares (%s, and the file "
                            "is %s)" % (row.get("name"),
                                        (row.get("sha256_expected") or "")[:12],
                                        (row.get("sha256_actual") or "")[:12]))
    if problems:
        sys.stderr.write("refusing to bundle: the drawing suite results do not hold up\n")
        for problem in problems:
            sys.stderr.write("  %s\n" % problem)
        return 1
    read = [row for row in rows if row.get("outcome") == "read"]
    print("drawing results %s: %s, %d of %d drawings read (%s)"
          % (measured[:9], suite.get("summary"), len(read), len(rows),
             ", ".join(row["name"] for row in read)))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true",
                        help="check the results carried by a commit instead of writing one")
    parser.add_argument("--expect-sha", default=None, help="the commit the bundle carries")
    parser.add_argument("--tree", default=None, help="record this commit as the measured tree")
    parser.add_argument("--suite-log", action="append", default=None,
                        help="a pytest run already made, as json with file/summary/exit")
    parser.add_argument("--fill-hashes", action="store_true",
                        help="write the sha256 of each drawing present into the corpus")
    args = parser.parse_args(argv)
    if args.fill_hashes:
        return fill_hashes()
    if args.check:
        if not args.expect_sha:
            parser.error("--check needs --expect-sha")
        return check(args)
    return write(args)


if __name__ == "__main__":
    sys.exit(main())
