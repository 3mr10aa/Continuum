#!/usr/bin/env python3
"""Hand one file to every program the registry declares, and record the answer.

    python3 native/tools/cross-program.py                 # the three files below
    python3 native/tools/cross-program.py FILE [FILE...]  # any files

Writes `native/evidence/cross-program.tsv` and prints the same rows. The point is
the comparison: a cell is either a scene that was read or the exact sentence the
program's entry point returned. Nothing is filled in from documentation, and a
file that is not on this host is recorded as missing rather than skipped.
"""
import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
NATIVE = os.path.dirname(HERE)
REPO = os.path.dirname(NATIVE)
sys.path.insert(0, NATIVE)

import registry  # noqa: E402

DEFAULT_FILES = [
    ("autocad drawing (.dwg)", "/downloads/adsk-samples-KywGWg/autocad_sample_file.dwg"),
    ("Maya scene (.ma)", os.path.join(REPO, "maya-reader", "samples", "cube.ma")),
    ("Civil 3D LandXML export (.xml)",
     os.path.join(REPO, "civil3d-reader", "samples", "civil3d",
                  "GSG_features_profiles-9982655d.xml")),
]

HEADER = ["file_label", "file_path", "file_bytes", "file_sha256", "program", "outcome", "detail"]


def rows_for(label, path):
    if not os.path.isfile(path):
        yield [label, path, "", "", "", "FILE_MISSING", "this file is not on this host"]
        return
    with open(path, "rb") as handle:
        blob = handle.read()
    size, digest = len(blob), hashlib.sha256(blob).hexdigest()
    for program in sorted(registry.registered()):
        try:
            doc = registry.read(path, program=program)
        except Exception as exc:  # noqa: BLE001 - the refusal is the result
            outcome = type(exc).__name__
            detail = " ".join(str(exc).split())
        else:
            counts = doc.get("counts") or {}
            flat = {k: counts[k] for k in sorted(counts) if not isinstance(counts[k], (dict, list))}
            outcome = "READ"
            detail = "schema=%s program=%s program_version=%s counts=%s" % (
                doc.get("schema"), doc.get("program"), doc.get("program_version"), flat)
        yield [label, path, str(size), digest, program, outcome, detail]


def main(argv):
    files = [(os.path.basename(p), os.path.abspath(p)) for p in argv] if argv else DEFAULT_FILES
    rows = []
    for label, path in files:
        rows.extend(rows_for(label, path))
    out = os.path.join(NATIVE, "evidence", "cross-program.tsv")
    with open(out, "w", encoding="utf-8") as handle:
        handle.write("\t".join(HEADER) + "\n")
        for row in rows:
            handle.write("\t".join(row) + "\n")
    for row in rows:
        print("\t".join(row[:6]))
    print("\n%d rows -> %s" % (len(rows), out))
    read = sum(1 for row in rows if row[5] == "READ")
    print("%d of %d attempts read a scene" % (read, len(rows)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
