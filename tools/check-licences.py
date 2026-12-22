#!/usr/bin/env python3
"""Fail the build when any file in the tree declares no licence.

A file is licensed if either:
  * it contains a line with an SPDX-License-Identifier, or
  * a path glob in REUSE.toml covers it.

Every SPDX identifier used must have a text in LICENSES/<id>.txt, or be a
LicenseRef-* whose text is LICENSES/<id>.txt.

Usage: python3 tools/check-licences.py [--root .]
Exit: 0 when every file is covered, 1 with a list of the uncovered ones.
"""
import argparse
import fnmatch
import os
import re
import sys

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "dist", "build", "bin", "obj"}
SKIP_FILES = {".DS_Store"}
SPDX_RE = re.compile(r"SPDX-License-Identifier:\s*([^\*]+)")


def read_reuse(root):
    """Minimal reader for the subset of REUSE.toml we use: [[annotations]] blocks with
    path (string or array), SPDX-License-Identifier and optional precedence."""
    path = os.path.join(root, "REUSE.toml")
    if not os.path.exists(path):
        return []
    blocks, cur = [], None
    for raw in open(path, encoding="utf-8"):
        line = raw.strip()
        if line.startswith("[[annotations]]"):
            if cur:
                blocks.append(cur)
            cur = {"path": [], "licence": None, "precedence": "closest"}
        elif cur is not None and "=" in line and not line.startswith("#"):
            key, _, val = line.partition("=")
            key, val = key.strip(), val.strip().strip('"')
            if key == "path":
                if val.startswith("["):
                    cur["path"] = re.findall(r'"([^"]+)"', val)
                else:
                    cur["path"] = [val]
            elif key == "SPDX-License-Identifier":
                cur["licence"] = val
            elif key == "precedence":
                cur["precedence"] = val
    if cur:
        blocks.append(cur)
    return blocks


def covered(rel, blocks):
    for b in blocks:
        for pat in b["path"]:
            pat = pat.rstrip("/")
            if fnmatch.fnmatch(rel, pat) or rel == pat or rel.startswith(pat + "/"):
                return b["licence"]
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    args = ap.parse_args()
    root = os.path.abspath(args.root)
    blocks = read_reuse(root)
    declared, uncovered = {}, []

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if name in SKIP_FILES:
                continue
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if rel == "REUSE.toml" or rel.startswith("LICENSES/"):
                continue
            lic = covered(rel, blocks)
            if not lic:
                try:
                    with open(full, encoding="utf-8", errors="ignore") as fh:
                        head = fh.read(4096)
                    m = SPDX_RE.search(head)
                    lic = m.group(1).strip() if m else None
                except OSError:
                    lic = None
            if lic:
                declared[rel] = lic
            else:
                uncovered.append(rel)

    def texts_for(identifier):
        # "A WITH B" needs a text for A and a text for B.
        return [part.strip() for part in identifier.split(" WITH ")]

    missing_texts = sorted({part for l in declared.values() for part in texts_for(l)
                            if not os.path.exists(os.path.join(root, "LICENSES", part + ".txt"))})

    print(f"checked {len(declared) + len(uncovered)} files, {len(declared)} declared, {len(uncovered)} not")
    for rel in uncovered[:40]:
        print(f"  NO LICENCE: {rel}")
    if len(uncovered) > 40:
        print(f"  ... and {len(uncovered) - 40} more")
    for m in missing_texts:
        print(f"  MISSING TEXT: LICENSES/{m}.txt")

    if uncovered or missing_texts:
        print("FAIL: every file must declare a licence and every identifier must have a text")
        return 1
    print("OK: every file declares a licence and every identifier has a text")
    return 0


if __name__ == "__main__":
    sys.exit(main())
