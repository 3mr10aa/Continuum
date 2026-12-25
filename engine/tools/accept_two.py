#!/usr/bin/env python3
"""One acceptance number for both repositories, from one command.

The two repositories hold the two halves of the product, and each one's own suite counts only
its own half: 252/252 in one and "the tree is not clean" in the other are both true and cannot
be added together. This prints one line per repository and one TOTAL, so a number quoted on its
own is a number without its scope.

Every test file runs on its own, in its own process: two files named test_all.py in one pytest
run collide on the module name and the run dies before it tests anything.

A skip is printed with the reason it skipped. A failure is printed with its name and makes the
command exit 1. A repository that is not here is reported as not here - never as passing.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import subprocess
import sys
from pathlib import Path

COUNT = re.compile(r"(\d+) (passed|failed|skipped|xfailed|xpassed|error)")
SKIP_LINE = re.compile(r"SKIPPED \[(\d+)\] ([^:]+):(\d+): (.*)")


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def is_clean(repo):
    return git(repo, "status", "--porcelain").stdout.strip() == ""


def head(repo):
    return git(repo, "rev-parse", "--short", "HEAD").stdout.strip() or "unknown"


def test_files(repo):
    found = []
    for path in sorted(Path(repo).rglob("test_*.py")):
        parts = set(path.parts)
        if {"node_modules", ".git", "venv", ".venv", "__pycache__"} & parts:
            continue
        found.append(path)
    return found


def run_one(repo, path, timeout):
    """One file, one process. Returns (passed, skipped, failed, skips_with_reasons, failures)."""
    env = dict(os.environ)
    env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    cmd = [sys.executable, "-m", "pytest", str(path), "-q", "--tb=no", "-rsf", "-p", "no:cacheprovider"]
    done = subprocess.run(cmd, cwd=str(repo), capture_output=True, text=True, timeout=timeout, env=env)
    out = done.stdout + done.stderr
    counts = {"passed": 0, "skipped": 0, "failed": 0}
    for number, kind in COUNT.findall(out):
        if kind in counts:
            counts[kind] += int(number)
        elif kind in ("xfailed", "xpassed"):
            counts["skipped"] += int(number)
    skips = [f"{Path(m.group(2)).name}:{m.group(3)} {m.group(4)}" for m in SKIP_LINE.finditer(out)]
    failures = [line.strip() for line in out.splitlines() if line.startswith("FAILED ")]
    if done.returncode == 5:
        # Not a pytest file: a script that reports in its own words and its own exit code.
        script = subprocess.run([sys.executable, str(path)], cwd=str(repo), capture_output=True,
                                text=True, timeout=timeout, env=env)
        text = script.stdout + script.stderr
        if script.returncode == 0:
            return 1, 0, 0, [], []
        if script.returncode == 77:
            reason = next((line.split("SKIP:", 1)[1].strip() for line in text.splitlines()
                           if line.startswith("SKIP:")), "exit 77 with no reason printed")
            return 0, 1, 0, [f"{path.name}: {reason}"], []
        return 0, 0, 1, [], [f"{path.name}: script exit {script.returncode}"]
    if done.returncode != 0 and counts["failed"] == 0:
        # A collection error or a crash: a failure, and named as one rather than counted as zero.
        counts["failed"] = 1
        failures.append(f"{path.name}: pytest exit {done.returncode}")
    return counts["passed"], counts["skipped"], counts["failed"], skips, failures


def sweep(repo, label, timeout, only=None, jobs=1):
    repo = Path(repo)
    if not repo.exists():
        return {"label": label, "repo": str(repo), "present": False,
                "reason": "the repository is not on this machine"}
    files = [f for f in test_files(repo) if only is None or only in str(f)]
    passed = skipped = failed = 0
    skips, failures = [], []

    def one(path):
        try:
            return path, run_one(repo, path, timeout)
        except subprocess.TimeoutExpired:
            return path, (0, 0, 1, [], [f"{path.name}: timed out after {timeout}s"])

    # Each file in its own process, and several at once: one file's slowness is not the suite's.
    # The results are collected in file order whatever order they finish in, so the page reads
    # the same twice.
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        results = list(pool.map(one, files))
    for path, (p, s, f, sk, fa) in results:
        passed += p; skipped += s; failed += f
        skips.extend(sk); failures.extend(fa)
    return {"label": label, "repo": str(repo), "present": True, "head": head(repo),
            "clean": is_clean(repo), "files": len(files), "passed": passed, "skipped": skipped,
            "failed": failed, "skips": skips, "failures": failures}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--autodesk", default=".", help="the Universal-Autodesk checkout")
    parser.add_argument("--continuum", default="", help="the Continuum checkout")
    parser.add_argument("--timeout", type=int, default=180, help="seconds per file")
    parser.add_argument("--jobs", type=int, default=1, help="files run at once")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    repos = [sweep(args.autodesk, "Universal-Autodesk", args.timeout, jobs=args.jobs)]
    if args.continuum:
        repos.append(sweep(args.continuum, "Continuum", args.timeout, jobs=args.jobs))
    total = {key: sum(r.get(key, 0) for r in repos if r["present"])
             for key in ("passed", "skipped", "failed")}
    if args.json:
        print(json.dumps({"repos": repos, "total": total}, indent=2))
        return 0 if total["failed"] == 0 else 1
    exit_code = 0
    for index, repo in enumerate(repos, start=1):
        if not repo["present"]:
            print(f"REPO {index} {repo['label']:<20} NOT HERE  {repo['reason']}")
            exit_code = 1
            continue
        dirty = "" if repo["clean"] else "  DIRTY TREE"
        print(f"REPO {index} {repo['label']:<20} @ {repo['head']}  "
              f"{repo['passed']} passed · {repo['skipped']} skipped · {repo['failed']} failed"
              f"  ({repo['files']} files, one process each){dirty}")
        for skip in repo["skips"]:
            print(f"    SKIP  {skip}")
        for failure in repo["failures"]:
            print(f"    FAIL  {failure}")
        if repo["failed"] or not repo["clean"]:
            exit_code = 1
    print(f"TOTAL{'':<22} {total['passed']} passed · {total['skipped']} skipped · "
          f"{total['failed']} failed")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
