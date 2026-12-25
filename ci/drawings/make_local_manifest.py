"""A gate manifest for a drawing that stays on this machine.

The repository's manifest carries only files that can live in a public repository. A drawing of
Amr's cannot: the file is his, and the gate's own rule is that nothing of his is committed or
uploaded. So his machine gets a manifest of its own, built here, pointing at a folder he names -
and the gate reads it with --manifest and finds the drawing through --drawings-dir.

    python3 ci/drawings/make_local_manifest.py --dir "D:\\drawings" --file 26-3.dxf \
        --walls 187 --openings 109 --out local.manifest.json

    python3 .github/scripts/drawing_gate.py --manifest local.manifest.json \
        --drawings-dir "D:\\drawings" --routes page

The counts are the ones the drawing was measured at. A run that answers different numbers fails
and prints both, because a count that moved is the finding - not a reason to edit the number here.
Nothing this writes is committed: the output name is ignored by git, and the drawing is only ever
read from the folder it already lives in.
"""
import argparse
import json
import os
import sys

CASE_WHY = (
    "a plan with walls - the content is architectural: a drawing of Amr's, read on his own machine "
    "from the folder he named. It is not in the repository and is never uploaded; this manifest "
    "lives beside the gate run and not in the tree."
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", required=True, help="the folder the drawing is in")
    parser.add_argument("--file", required=True, help="the drawing's file name inside that folder")
    parser.add_argument("--walls", type=int, default=None, help="the wall count this drawing was measured at")
    parser.add_argument("--openings", type=int, default=None, help="the opening count it was measured at")
    parser.add_argument("--version", default="his-own", help="the version band, for the line the gate prints")
    parser.add_argument("--out", default="local.manifest.json")
    args = parser.parse_args()

    path = os.path.join(args.dir, args.file)
    if not os.path.exists(path):
        sys.stderr.write("no such drawing: %s\n" % path)
        return 2
    expect = {}
    if args.walls is not None:
        expect["walls_exactly"] = args.walls
    if args.openings is not None:
        expect["openings_exactly"] = args.openings
    manifest = {
        "why": ("The gate on this machine, over a drawing that stays on it. Built by "
                "ci/drawings/make_local_manifest.py; never committed."),
        "routes": ["page"],
        "sources": {"his-machine": {}},
        "cases": [{
            "acad_version": args.version,
            "source": "his-machine",
            "file": args.file,
            "why": CASE_WHY,
            "chain": False,
            **({"expect": expect} if expect else {}),
        }],
    }
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=1)
        handle.write("\n")
    print("local manifest: %s -> %s (%s%s)" % (
        args.out, path,
        ("walls exactly %d" % args.walls) if args.walls is not None else "walls above zero",
        (", openings exactly %d" % args.openings) if args.openings is not None else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
