#!/usr/bin/env python3
"""One acceptance number per repository, from one command, resumable.

The product is two repositories, and each one's own suite counts only its own half: 252/252 in
one and "the tree is not clean" in the other are both true and cannot be added together. So this
prints one line per repository, with the skips named and their reasons beside it, and a TOTAL
over the repositories it was asked for.

A repository it was not asked about prints NOT REQUESTED - never NOT HERE, which means a tree
that is missing, and never a passing line.

Every test file runs in its own process: two files named test_all.py in one pytest run collide on
the module name and the run dies before it tests anything.

The sweep is resumable. Each finished file is one line in the state file, flushed and fsynced
before the next file starts, so a run that is cut off loses nothing and the next run continues
where it stopped instead of starting again.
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
LABELS = {"autodesk": "Universal-Autodesk", "continuum": "Continuum"}


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def head(repo):
    return git(repo, "rev-parse", "--short", "HEAD").stdout.strip() or "unknown"


def is_clean(repo):
    return git(repo, "status", "--porcelain").stdout.strip() == ""


def test_files(repo):
    found = []
    for path in sorted(Path(repo).rglob("test_*.py")):
        if {"node_modules", ".git", "venv", ".venv", "__pycache__"} & set(path.parts):
            continue
        found.append(path)
    return found


def run_one(repo, path, timeout):
    env = dict(os.environ)
    env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    cmd = [sys.executable, "-m", "pytest", str(path), "-q", "--tb=no", "-rsf",
           "-p", "no:cacheprovider"]
    done = subprocess.run(cmd, cwd=str(repo), capture_output=True, text=True, timeout=timeout,
                          env=env)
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
            return {"passed": 1, "skipped": 0, "failed": 0, "skips": [], "failures": []}
        if script.returncode == 77:
            reason = next((line.split("SKIP:", 1)[1].strip() for line in text.splitlines()
                           if line.startswith("SKIP:")), "exit 77 with no reason printed")
            return {"passed": 0, "skipped": 1, "failed": 0,
                    "skips": [f"{path.name}: {reason}"], "failures": []}
        return {"passed": 0, "skipped": 0, "failed": 1, "skips": [],
                "failures": [f"{path.name}: script exit {script.returncode}"]}
    if done.returncode != 0 and counts["failed"] == 0:
        counts["failed"] = 1
        failures.append(f"{path.name}: pytest exit {done.returncode}")
    return {**counts, "skips": skips, "failures": failures}


def load_state(path):
    """Finished files, by (repo, commit, file). A file that was cut off mid-write is skipped.

    The commit is part of the key on purpose: a result belongs to the tree it was measured on,
    and reusing it after the code moved reports a number for a tree that no longer exists. The
    cost is that committing mid-sweep starts the sweep again - so commit after the sweep, not
    during it, and the state is what carries a cut-off run to the next window.
    """
    state = {}
    if not path or not Path(path).exists():
        return state
    for line in Path(path).read_text().splitlines():
        try:
            row = json.loads(line)
        except Exception:
            continue
        state[(row["repo"], row["head"], row["file"])] = row
    return state


def append_state(path, row):
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def sweep(repo, label, timeout, jobs, state_path, state):
    # Resolved once: the same tree named two ways ("./engine" and "/tmp/t21/engine") is one tree,
    # and a state file that keys them apart re-runs files it has already done.
    repo = Path(repo).resolve()
    if not repo.exists():
        return {"label": label, "repo": str(repo), "present": False,
                "reason": "the repository is not on this machine"}
    repo_head = head(repo)
    files = test_files(repo)
    results = {}

    def one(path):
        key = (str(repo), repo_head, str(path))
        if key in state:
            return path, state[key]
        try:
            result = run_one(repo, path, timeout)
        except subprocess.TimeoutExpired:
            result = {"passed": 0, "skipped": 0, "failed": 1, "skips": [],
                      "failures": [f"{path.name}: timed out after {timeout}s"]}
        row = {"repo": str(repo), "head": repo_head, "file": str(path), **result}
        append_state(state_path, row)
        return path, row

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        for path, row in pool.map(one, files):
            results[path] = row
    passed = sum(r["passed"] for r in results.values())
    skipped = sum(r["skipped"] for r in results.values())
    failed = sum(r["failed"] for r in results.values())
    skips = [s for r in results.values() for s in r["skips"]]
    failures = [f for r in results.values() for f in r["failures"]]
    return {"label": label, "repo": str(repo), "present": True, "head": repo_head,
            "clean": is_clean(repo), "files": len(files), "done": len(results),
            "passed": passed, "skipped": skipped, "failed": failed,
            "skips": skips, "failures": failures}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", action="append", default=[],
                        choices=sorted(LABELS) + [f"{k}={v}" for k, v in LABELS.items()],
                        help="which repository to sweep; repeat for both")
    parser.add_argument("--autodesk", default=".", help="path of the Universal-Autodesk checkout")
    parser.add_argument("--continuum", default="", help="path of the Continuum checkout")
    parser.add_argument("--timeout", type=int, default=180, help="seconds per file")
    parser.add_argument("--jobs", type=int, default=1, help="files run at once")
    parser.add_argument("--state", default="accept.jsonl",
                        help="one line per finished file; the sweep resumes from it")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    wanted = [name.split("=", 1)[0] for name in (args.repo or ["autodesk"])]
    paths = {"autodesk": args.autodesk, "continuum": args.continuum}
    state = load_state(args.state)
    repos = []
    for name in ("autodesk", "continuum"):
        if name not in wanted:
            repos.append({"label": LABELS[name], "requested": False})
            continue
        repos.append({**sweep(paths[name], LABELS[name], args.timeout, args.jobs, args.state,
                              state), "requested": True})
    total = {key: sum(r.get(key, 0) for r in repos if r.get("requested") and r.get("present"))
             for key in ("passed", "skipped", "failed")}
    if args.json:
        print(json.dumps({"repos": repos, "total": total}, indent=2))
        return 0 if total["failed"] == 0 else 1
    exit_code = 0
    for index, repo in enumerate(repos, start=1):
        if not repo.get("requested"):
            print(f"REPO {index} {repo['label']:<20} NOT REQUESTED")
            continue
        if not repo["present"]:
            print(f"REPO {index} {repo['label']:<20} NOT HERE  {repo['reason']}")
            exit_code = 1
            continue
        dirty = "" if repo["clean"] else "  DIRTY TREE"
        print(f"REPO {index} {repo['label']:<20} @ {repo['head']}  "
              f"{repo['passed']} passed · {repo['skipped']} skipped · {repo['failed']} failed"
              f"  ({repo['done']}/{repo['files']} files, one process each){dirty}")
        for skip in repo["skips"]:
            print(f"    SKIP  {skip}")
        for failure in repo["failures"]:
            print(f"    FAIL  {failure}")
        if repo["failed"] or not repo["clean"] or repo["done"] != repo["files"]:
            exit_code = 1
    print(f"TOTAL{'':<22} {total['passed']} passed · {total['skipped']} skipped · "
          f"{total['failed']} failed")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
