#!/usr/bin/env python3
"""The native Autodesk readers carry their status, and nobody sells them as working.

Six readers are written against the products' own assemblies. Not one of them has
ever run inside its product, because no Autodesk product is installed where they
were built. The tag says that in the file a person opens first, and this check
keeps it there: a reader whose tag is deleted fails the build rather than quietly
reading as finished work.

What is checked, and nothing beyond it:
  1. native/README.md states the status in words.
  2. every native reader directory's Reader.cs carries the exact tag line.
  3. no markdown in the repository markets these readers as working ones.

Usage:
    python3 native/tools/check-reader-status.py            # report
    python3 native/tools/check-reader-status.py --check    # exit 1 on a violation
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NATIVE = ROOT / "native"
READERS = ("revit", "inventor", "autocad", "civil3d", "navisworks", "max")
TAG = "Status: NOT VERIFIED"

# Phrases that claim a reader works. None of these may appear while no reader has
# been run inside its product. They are the words a person would use to sell it,
# not the words used to describe the work.
FORBIDDEN = (
    "working reader",
    "supported reader",
    "production-ready reader",
    "reads every autodesk",
    "opens any autodesk file",
    "fully supported autodesk",
)


def check() -> list[str]:
    problems: list[str] = []

    readme = NATIVE / "README.md"
    if not readme.exists():
        problems.append("native/README.md is missing")
    elif "NOT VERIFIED" not in readme.read_text(encoding="utf-8"):
        problems.append("native/README.md does not state NOT VERIFIED")

    for name in READERS:
        source = NATIVE / name / "Reader.cs"
        if not source.exists():
            problems.append(f"native/{name}/Reader.cs is missing")
            continue
        if TAG not in source.read_text(encoding="utf-8"):
            problems.append(f"native/{name}/Reader.cs has no '{TAG}' line")

    for path in sorted(ROOT.rglob("*.md")):
        if ".git" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace").lower()
        for phrase in FORBIDDEN:
            if phrase in text:
                problems.append(f"{path.relative_to(ROOT)} says '{phrase}'")

    return problems


def main(argv: list[str]) -> int:
    problems = check()
    print(f"{len(READERS)} native readers checked, {len(problems)} problems")
    for problem in problems:
        print(" ", problem)
    if "--check" in argv and problems:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
