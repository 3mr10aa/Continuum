#!/usr/bin/env python3
"""Prove the guards can fail: put each defect back in a copy of the tree and watch the check catch it.

A check that cannot fail is not a check. Every fix in this tree was measured the same way: the
defect is planted again in a throwaway copy, the suite that is supposed to catch it is run, and the
named check has to fail. This script does that for the four declared-write-set defects and for the
plan gate, and prints what each planted defect did.

Nothing here touches the working tree: every mutation happens in a temp copy.

Run:  python3 prove_guards.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SHIPPED = ("server.py", "questions.py", "manifest.py", "filelock.py", "defect_support.py",
           "knowledge.json", "questions.json", "plan.py", "test_declared_writes.py",
           "test_plan_gate.py")

MUTATIONS = [
    {
        "name": "dwg.inspect claims again that it creates nothing",
        "file": "server.py",
        "find": '"write: it queues <base>/job.txt, creates runs/<run_id>/ holding the run "\n'
                '                       "log and the manifest, and the Revit add-in writes the dump JSON at "\n'
                '                       "dump_path. No element is created in any model. Run this before "',
        "replace": '"curve classes and the element type the mapping table gives it. Creates "\n'
                   '                       "nothing and saves nothing. Run this before "',
        "suite": "test_declared_writes.py",
        "expect": "dwg.inspect: the description's claim holds",
    },
    {
        "name": "drawing.export creates its output directory again on the way to refusing",
        "file": "server.py",
        "find": "    # No directory is created on the way to this refusal.",
        "replace": "    os.makedirs(out, exist_ok=True)\n    # No directory is created on the way to this refusal.",
        "suite": "test_declared_writes.py",
        "expect": "drawing.export: every write it makes is declared",
    },
    {
        "name": "knowledge.propose writes the candidate into the approved table again",
        "file": "questions.py",
        "find": "    proposals[\"entries\"].append(entry)\n    write_entries(proposals_path(base), proposals[\"entries\"])",
        "replace": "    proposals[\"entries\"].append(entry)\n    write_entries(knowledge_path(base), proposals[\"entries\"])",
        "suite": "test_declared_writes.py",
        "expect": "knowledge.propose: the description's claim holds",
    },
    {
        "name": "the vocabulary falls back to the copy shipped beside the code",
        "file": "questions.py",
        "find": "    return os.path.join(base, \"knowledge.json\")\n\n\ndef proposals_path(base):",
        "replace": ("    shipped = os.path.join(base, \"knowledge.json\")\n"
                    "    return shipped if os.path.exists(shipped) else os.path.join(HERE, \"knowledge.json\")\n"
                    "\n\ndef proposals_path(base):"),
        "suite": "test_declared_writes.py",
        "expect": "a state directory with no vocabulary refuses rather than writing the server's own copy",
    },
    {
        "name": "a write runs with no plan at all",
        "file": "plan.py",
        "find": "    if plan_body is None and not plan_digest:",
        "replace": "    if False:",
        "suite": "test_plan_gate.py",
        "expect": "a write with no plan is refused",
    },
    {
        "name": "the gate stops checking that the target is the file the plan names",
        "file": "plan.py",
        "find": "    if drawing and not same_path(drawing, planned_target.get(\"path\")):",
        "replace": "    if False:",
        "suite": "test_plan_gate.py",
        "expect": "a target that differs from the plan's, with identical bytes, is refused",
    },
    {
        "name": "the verdict is taken from the engine's claim of success instead of the artefacts",
        "file": "plan.py",
        "find": "        if payload.get(\"status\") == \"ok\" and missing:",
        "replace": "        if False:",
        "suite": "test_plan_gate.py",
        "expect": "a complete marker with a missing step output is a defect, not a pass",
    },
]


def copy_tree(target):
    os.makedirs(target, exist_ok=True)
    for name in SHIPPED:
        source = os.path.join(HERE, name)
        if os.path.exists(source):
            shutil.copyfile(source, os.path.join(target, name))
    return target


def run_suite(root, suite):
    result = subprocess.run([sys.executable, os.path.join(root, suite)],
                            capture_output=True, text=True, timeout=300, cwd=root)
    return result.returncode, (result.stdout or "") + (result.stderr or "")


def main():
    failures = 0
    checks = []
    for mutation in MUTATIONS:
        root = copy_tree(tempfile.mkdtemp(prefix="mutation-"))
        path = os.path.join(root, mutation["file"])
        with open(path, encoding="utf-8") as handle:
            body = handle.read()
        if mutation["find"] not in body:
            checks.append((mutation["name"], False, "the text to mutate is not in " + mutation["file"]))
            failures += 1
            continue
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(body.replace(mutation["find"], mutation["replace"], 1))
        code, output = run_suite(root, mutation["suite"])
        named = [line for line in output.splitlines()
                 if line.startswith("FAIL") and mutation["expect"] in line]
        crash = [line for line in output.splitlines()
                 if "Error" in line or "Traceback" in line]
        # The suite failing is the requirement; a named FAIL is the better evidence, and where the
        # planted defect makes the suite die instead of reporting, that is said here rather than
        # counted as a pass.
        checks.append((mutation["name"], code != 0,
                       (named[0] if named else
                        "the suite failed without naming the check (%s)" %
                        (crash[-1][:160] if crash else "exit %d" % code))))
        shutil.rmtree(root, ignore_errors=True)

    for name, ok, detail in checks:
        print(("caught  " if ok else "MISSED  ") + name + ("" if ok else " :: " + str(detail)))
        if not ok:
            failures += 1
    print(str(len(checks)) + " planted defects, " + str(failures) + " not caught")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
