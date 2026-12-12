#!/usr/bin/env python3
"""Fail the build if a version number is written into a source file.

A number typed into code drifts from the number the package actually is, and
then a release reports a version that is not running. The single source is
version.txt; this guard is what keeps it single.
"""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent

# A version assigned as a literal in code.
PATTERNS = [
    re.compile(r"""__version__\s*=\s*["']\d+\.\d+"""),
    re.compile(r"""^\s*version\s*=\s*["']\d+\.\d+""", re.MULTILINE),
    re.compile(r"""VERSION\s*=\s*\(\s*\d+\s*,"""),
]

SKIP_DIRS = {".git", "__pycache__", "build", "dist", ".venv", "node_modules"}
SKIP_FILES = {"version.txt"}


def main() -> int:
    hits = []
    for path in ROOT.rglob("*.py"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.name in SKIP_FILES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for pattern in PATTERNS:
            for match in pattern.finditer(text):
                line = text[: match.start()].count("\n") + 1
                hits.append(f"{path.relative_to(ROOT)}:{line}: {match.group(0).strip()}")
    # One file only: a copy inside the package would be a second source for the
    # same number, and the two disagree at the first release.
    duplicates = [
        p for p in ROOT.rglob("version.txt")
        if p.parent.name == "continuum_mcp" and p.parent != ROOT
    ]
    for dup in duplicates:
        hits.append(f"{dup.relative_to(ROOT)}: a second copy of the product version")

    if hits:
        print("hardcoded version found - the only source is version.txt:")
        for hit in hits:
            print("  " + hit)
        return 1
    print("no hardcoded version in any source file")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
