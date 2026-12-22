"""Every file the README names must exist here and carry a hash in SHA256SUMS.

The README makes claims and points at artefacts. A path that was renamed, moved or
never committed turns a claim into a broken pointer, and a reader cannot tell the
difference between "we measured it" and "the file is gone" without checking. This
checks the mechanical half: each path the README writes in backticks is either in the
tree and listed in SHA256SUMS, or reported by name.

    python3 native/tools/check-claims.py            # report
    python3 native/tools/check-claims.py --check    # exit 1 when a claim points at nothing
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
README = ROOT / "README.md"
SUMS = ROOT / "SHA256SUMS.txt"

# A path we can check: something with a separator or a known suffix, no spaces, no
# placeholders, and not a URL or a command.
PATH = re.compile(r"`([A-Za-z0-9_][A-Za-z0-9_./-]*\.[A-Za-z0-9]{1,8})`")
SKIP_SUFFIX = {".exe", ".dll", ".zip", ".png"}


def claimed() -> list[str]:
    text = README.read_text(encoding="utf-8")
    seen = []
    for match in PATH.finditer(text):
        path = match.group(1)
        if path.startswith(("http://", "https://")) or "/" not in path and "." not in path:
            continue
        if Path(path).suffix in SKIP_SUFFIX:
            continue
        if path not in seen:
            seen.append(path)
    return seen


def main(argv: list[str]) -> int:
    paths = claimed()
    # Only a path whose first segment is a real directory of this repository is a claim
    # about a file here. `out.dwg`, `job.json` and `aa_markers.log` are what the engine
    # writes when it runs, and `developer.api.autodesk.com` is a host: none of them is
    # supposed to be in the tree, and reporting them would drown the real misses.
    top = {p.name for p in ROOT.iterdir() if p.is_dir()}
    paths = [p for p in paths if p.split("/", 1)[0] in top]
    listed = {line.split("  ", 1)[1].strip() for line in SUMS.read_text(encoding="utf-8").splitlines()
              if "  " in line}
    missing, unhashed = [], []
    for path in paths:
        if not (ROOT / path).exists():
            missing.append(path)
        elif path not in listed:
            unhashed.append(path)
    print(f"{len(paths)} paths named in README.md")
    for path in missing:
        print(f"  not in the tree: {path}")
    for path in unhashed:
        print(f"  not in SHA256SUMS.txt: {path}")
    print(f"{len(missing)} missing, {len(unhashed)} unhashed")
    if "--check" in argv and (missing or unhashed):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
