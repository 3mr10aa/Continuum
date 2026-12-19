#!/usr/bin/env python3
"""One transcript through the glossary, as a program rather than a one-liner.

The step that runs this calls the payload's own interpreter on the payload's own lexicon, so a
failure prints a whole traceback instead of two lines of one - which is what happened when the same
work was a python -c inside a PowerShell step and the traceback's third line, the one with the
reason, was never shown.

Usage: python3 glossary_on_clip.py --text-file FILE [--terms "Revit,AutoCAD,MCB"]

Prints three lines, in this order, every time: the corrected text, the substitutions joined
by |, and the counts object. The substitutions line says `none` when nothing was substituted
rather than being blank: the step that reads this output trims each line and drops the empty
ones, so a blank line is not a line it can see, and a reader that has to guess how many lines
it got breaks on the next clip with no substitutions in it.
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
    # Never an empty line: the reader drops those, so `none` is how "nothing was substituted"
    # reaches it as the second of three lines instead of vanishing and shifting the counts up.
    print("|".join(row.get("to", "") for row in log) or "none")
    wanted = [t.strip() for t in args.terms.split(",") if t.strip()]
    if wanted:
        before = sum(1 for t in wanted if t.lower() in text.lower())
        after = sum(1 for t in wanted if t.lower() in corrected.lower())
        print(json.dumps({"before": before, "after": after, "of": len(wanted),
                          "substitutions": len(log)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
