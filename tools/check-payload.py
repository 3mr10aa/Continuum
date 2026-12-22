#!/usr/bin/env python3
"""Fail the packaging step when an Autodesk file enters the core payload.

The core is GPL-3.0-or-later with no exception. It must never contain, link or
bundle an Autodesk assembly. This check is the mechanical guarantee behind that
sentence: it walks a built payload and fails on any file that is, or looks like,
an Autodesk binary.

Usage: python3 tools/check-payload.py --payload dist/core
Exit: 0 when the payload is clean, 1 with the offending paths listed.
"""
import argparse
import os
import sys

# Exact names and prefixes of Autodesk assemblies and their dependencies.
AUTODESK_PREFIXES = (
    "acad", "acdb", "accore", "acui", "adsk", "autodesk.", "revitapi",
    "revitapiui", "aecc", "aecbase", "acgs", "acRx", "AcTc", "TD_",
    "AdWindows", "AdApplicationFrame", "AcCui", "AcWeave", "AcWindows",
    "navisworks", "objectarx", "acwebrender", "AcExtension",
)
AUTODESK_SUFFIXES = (".dll", ".exe", ".pdb", ".xml", ".tlb", ".ocx", ".arx", ".dbx", ".crx", ".grx")


def is_autodesk(name):
    low = name.lower()
    if not low.endswith(AUTODESK_SUFFIXES):
        return False
    if low.startswith("microsoft.") or low.startswith("system."):
        return False
    return any(low.startswith(p.lower()) for p in AUTODESK_PREFIXES)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--payload", required=True)
    args = ap.parse_args()
    root = os.path.abspath(args.payload)
    if not os.path.isdir(root):
        print(f"FAIL: payload {root} does not exist")
        return 1

    bad, total = [], 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            total += 1
            if is_autodesk(name):
                bad.append(os.path.relpath(os.path.join(dirpath, name), root))

    print(f"payload {root}: {total} files scanned")
    for rel in bad[:40]:
        print(f"  AUTODESK FILE IN CORE PAYLOAD: {rel}")
    if bad:
        print("FAIL: the core payload must not contain Autodesk files")
        return 1
    print("OK: no Autodesk file in the core payload")
    return 0


if __name__ == "__main__":
    sys.exit(main())
