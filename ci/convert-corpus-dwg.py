#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Turn a drawing in the corpus from DWG into DXF, where a converter exists, once.

One corpus drawing has no DXF anywhere: FLOOR.DWG is on the archive and the DXF this project used
to hold was derived from it. A DWG is not readable without LibreDWG's dwg2dxf, and the reader says
so by name (dwg_needs_converter). The converter ships inside the Windows payload, so the conversion
happens where that payload is - and this script is the whole of it, so the job that calls it needs
one line and not a block.

    python3 ci/convert-corpus-dwg.py --name FLOOR

It reads ci/drawings/corpus.json, finds the drawing's DWG beside its declared file, converts it with
dwg2dxf (on PATH, or named by DWG2DXF), writes the DXF into the corpus, hashes it from the bytes it
wrote, and points the corpus entry at it. What it does not do: guess. No converter is a refusal with
the path it looked on, and a conversion that exits non-zero is a failure with its code - never an
empty DXF that reads as a drawing with nothing in it.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CORPUS = os.path.join("ci", "drawings", "corpus.json")


def converter():
    named = os.environ.get("DWG2DXF")
    if named and os.path.exists(named):
        return named
    found = shutil.which("dwg2dxf")
    if found:
        return found
    return None


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", required=True, help="the corpus entry, e.g. FLOOR")
    parser.add_argument("--dwg", default=None, help="the DWG to convert; default: the file's stem + .DWG")
    parser.add_argument("--root", default=os.environ.get("CONTINUUM_DRAWINGS_DIR"),
                        help="the corpus folder; default: CONTINUUM_DRAWINGS_DIR")
    args = parser.parse_args(argv)

    if not args.root:
        sys.stderr.write("refusing: no corpus folder - set CONTINUUM_DRAWINGS_DIR\n")
        return 2
    program = converter()
    if not program:
        sys.stderr.write("refusing: no dwg2dxf - not named by DWG2DXF and not on PATH. This runs "
                         "where the Windows payload's package/dwg/dwg2dxf.exe is.\n")
        return 2

    with open(os.path.join(ROOT, CORPUS), encoding="utf-8") as handle:
        data = json.load(handle)
    entry = next((one for one in data["drawings"] if one["name"] == args.name), None)
    if entry is None:
        sys.stderr.write("refusing: %s is not in %s\n" % (args.name, CORPUS))
        return 2

    dwg = args.dwg or os.path.join(args.root, os.path.splitext(entry["file"])[0].split("-")[0] + ".DWG")
    if not os.path.exists(dwg):
        sys.stderr.write("refusing: no DWG at %s\n" % dwg)
        return 2

    with tempfile.TemporaryDirectory() as work:
        completed = subprocess.run([program, "-y", "-o", os.path.join(work, "out.dxf"), dwg],
                                   capture_output=True, text=True)
        produced = os.path.join(work, "out.dxf")
        if completed.returncode != 0 or not os.path.exists(produced):
            sys.stderr.write("refusing: dwg2dxf exited %s and wrote no DXF: %s\n"
                             % (completed.returncode,
                                (completed.stderr or completed.stdout).strip()[:300]))
            return 1
        digest = hashlib.sha256()
        with open(produced, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        sha = digest.hexdigest()
        target_name = "%s-%s.dxf" % (os.path.splitext(os.path.basename(dwg))[0], sha[:8])
        target = os.path.join(args.root, target_name)
        shutil.move(produced, target)

    entry["file"] = target_name
    entry["sha256"] = sha
    entry["note"] = ("converted from %s with dwg2dxf on this machine, %s. The DXF this project held "
                     "before was derived from the same DWG; this one is the conversion that exists now."
                     % (os.path.basename(dwg), "24 December 2026"))
    with open(os.path.join(ROOT, CORPUS), "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=1)
        handle.write("\n")
    print("converted %s -> %s (%s)" % (dwg, target_name, sha[:12]))
    print("now run: python3 ci/drawing-results.py --fill-hashes, then measure, then commit both")
    return 0


if __name__ == "__main__":
    sys.exit(main())
