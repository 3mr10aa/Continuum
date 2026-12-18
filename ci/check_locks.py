#!/usr/bin/env python3
"""The shipped lock and the measured lock must agree on what the app actually offers.

Two files pin the engine's dependencies and nothing compares them:

  engine/requirements.lock.txt      what the suite was measured green on (Linux, dev)
  engine/requirements-lock-win.txt  what the installer ships (cp312 win_amd64 wheels)

The shipped one is what a person's machine gets, so a package that exists in one and not
the other is a feature that works in the tests and fails on the machine - which is how the
PDF path shipped without pypdf: knowledge_ingest answered "Install the 'documents' extra",
a sentence a frozen package can never satisfy.

This checks the packages the app offers through the engine, not the whole file: the two
locks legitimately differ on platform-only packages (pywin32, pyjwt). A package the app
needs must be in both, at the same version.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MEASURED = ROOT / "engine" / "requirements.lock.txt"
SHIPPED = ROOT / "engine" / "requirements-lock-win.txt"

# What the app offers, through knowledge_ingest: PDF is read with pypdf, DOCX with
# python-docx, and lxml is python-docx's compiled dependency.
EXPOSED = {
    "pypdf": "knowledge_ingest reads a PDF",
    "python-docx": "knowledge_ingest reads a DOCX",
    "lxml": "python-docx needs it",
}


def pins(path: Path) -> dict:
    """The version each package is pinned to, ignoring comments and platform markers."""
    out = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        name, sep, rest = line.partition("==")
        if not sep:
            continue
        version = rest.split(";", 1)[0].strip()
        out[name.strip().lower()] = version
    return out


def main() -> int:
    missing = [str(p.relative_to(ROOT)) for p in (MEASURED, SHIPPED) if not p.exists()]
    if missing:
        print("the two locks are not in the same tree: " + ", ".join(missing) + " is missing.")
        print("A lock that is measured on one branch and shipped from another cannot be")
        print("compared, which is the drift this check exists for. Both files must be on the")
        print("branch the installer builds from.")
        return 1

    measured, shipped = pins(MEASURED), pins(SHIPPED)
    problems = []
    for name, why in EXPOSED.items():
        if name not in shipped:
            problems.append(f"{name}: missing from {SHIPPED.name}, and {why} - the installed "
                            f"app would answer with an install message it cannot honour")
            continue
        if name not in measured:
            problems.append(f"{name}: missing from {MEASURED.name}, so the shipped version "
                            f"was never the measured one")
            continue
        if shipped[name] != measured[name]:
            problems.append(f"{name}: shipped {shipped[name]} but measured {measured[name]}")

    if problems:
        print("the shipped lock and the measured lock disagree:")
        for line in problems:
            print("  " + line)
        return 1

    print("locks agree on what the app offers: "
          + ", ".join(f"{name}=={shipped[name]}" for name in EXPOSED))
    return 0


if __name__ == "__main__":
    sys.exit(main())
