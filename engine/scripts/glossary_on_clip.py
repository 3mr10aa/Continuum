#!/usr/bin/env python3
"""One transcript through the glossary, as a program rather than a one-liner.

The step that runs this calls the payload's own interpreter on the payload's own lexicon, so a
failure prints a whole traceback instead of two lines of one - which is what happened when the same
work was a python -c inside a PowerShell step and the traceback's third line, the one with the
reason, was never shown.

Usage: python3 glossary_on_clip.py --text-file FILE [--terms "Revit,AutoCAD,MCB"]
Prints two lines: the corrected text, then the substitutions joined by |.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# In the payload the interpreter's own path file puts the package root on sys.path; this is for a
# checkout, where the script is run by path from engine/.
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="glossary-on-clip")
    parser.add_argument("--text-file", required=True)
    parser.add_argument("--terms", default="")
    args = parser.parse_args(argv)

    from continuum_mcp import terms_correct

    text = Path(args.text_file).read_text(encoding="utf-8")
    corrected, log = terms_correct.correct_transcript(text)
    print(corrected)
    print("|".join(row.get("to", "") for row in log))
    wanted = [t.strip() for t in args.terms.split(",") if t.strip()]
    if wanted:
        before = sum(1 for t in wanted if t.lower() in text.lower())
        after = sum(1 for t in wanted if t.lower() in corrected.lower())
        print(json.dumps({"before": before, "after": after, "of": len(wanted),
                          "substitutions": len(log)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
