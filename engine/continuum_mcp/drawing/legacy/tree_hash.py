#!/usr/bin/env python3
"""A tree hash a stranger can recompute: sha256 over "<path>\n<sha256>\n" per file, sorted by path.

__pycache__ and *.pyc are excluded. The recipe the previous MERGED-BASE.txt named was not pinned
(the hash of a concatenation with no separator), so it did not reproduce for a reader; this one
prints its own recipe so it can.
"""
import hashlib
import os
import sys

root = sys.argv[1] if len(sys.argv) > 1 else "."
rows = []
for base, dirs, files in os.walk(root):
    dirs[:] = sorted(d for d in dirs if d != "__pycache__")
    for name in sorted(files):
        if name.endswith(".pyc"):
            continue
        path = os.path.join(base, name)
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        with open(path, "rb") as handle:
            rows.append((rel, hashlib.sha256(handle.read()).hexdigest()))
rows.sort()
digest = hashlib.sha256()
for rel, sha in rows:
    digest.update((rel + "\n" + sha + "\n").encode("utf-8"))
print("files   " + str(len(rows)))
print("sha256  " + digest.hexdigest())
print("recipe  sha256 over '<path>\\n<sha256>\\n' for every file, sorted by path, no __pycache__")
