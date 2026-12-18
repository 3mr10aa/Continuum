#!/usr/bin/env python3
"""Word error rate, per clip and as an average, against a reference transcript.

A single figure hides which clip is bad, so this prints one line per clip - the reference's word
count, the substitutions, the deletions, the insertions and the rate - and the average at the end.
A clip with no reference is printed with the reason it could not be scored rather than dropped.

Normalisation is deliberate: case, punctuation and the Arabic diacritics are removed before the
comparison, because a comma is not an error and a missing haraka is not a word.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

HARAKAT = re.compile(r"[\u064B-\u0652\u0670\u0640]")


def words(text: str) -> list[str]:
    text = HARAKAT.sub("", text)
    text = re.sub(r"[^\w\s\u0600-\u06FF]", " ", text)
    return [w for w in text.lower().split() if w]


def align(ref: list[str], hyp: list[str]) -> tuple[int, int, int]:
    """Substitutions, deletions, insertions, by the usual dynamic programme."""
    rows, cols = len(ref) + 1, len(hyp) + 1
    cost = [[0] * cols for _ in range(rows)]
    for i in range(rows):
        cost[i][0] = i
    for j in range(cols):
        cost[0][j] = j
    for i in range(1, rows):
        for j in range(1, cols):
            same = ref[i - 1] == hyp[j - 1]
            cost[i][j] = min(cost[i - 1][j - 1] + (0 if same else 1),
                             cost[i - 1][j] + 1,
                             cost[i][j - 1] + 1)
    # walk it back to name the three kinds rather than only their sum
    i, j = len(ref), len(hyp)
    subs = dels = ins = 0
    while i > 0 or j > 0:
        if i > 0 and j > 0 and cost[i][j] == cost[i - 1][j - 1] + (0 if ref[i - 1] == hyp[j - 1] else 1):
            if ref[i - 1] != hyp[j - 1]:
                subs += 1
            i, j = i - 1, j - 1
        elif i > 0 and cost[i][j] == cost[i - 1][j] + 1:
            dels += 1
            i -= 1
        else:
            ins += 1
            j -= 1
    return subs, dels, ins


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="wer")
    parser.add_argument("--pairs", required=True,
                        help="a file of lines: clip-label<TAB>reference-path<TAB>hypothesis-path")
    args = parser.parse_args(argv)
    lines = [ln for ln in Path(args.pairs).read_text(encoding="utf-8").splitlines() if ln.strip()]
    total_ref = total_err = 0
    scored = 0
    for line in lines:
        parts = line.split("\t")
        if len(parts) != 3:
            print(f"  {line}: not a clip, a reference and a hypothesis - not scored")
            continue
        label, ref_path, hyp_path = parts
        ref_file, hyp_file = Path(ref_path), Path(hyp_path)
        if not ref_file.exists():
            print(f"  {label}: no reference transcript at {ref_path} - not scored")
            continue
        if not hyp_file.exists():
            print(f"  {label}: the engine produced no transcript for this clip - not scored")
            continue
        ref, hyp = words(ref_file.read_text(encoding="utf-8")), words(hyp_file.read_text(encoding="utf-8"))
        if not ref:
            print(f"  {label}: the reference transcript is empty - not scored")
            continue
        subs, dels, ins = align(ref, hyp)
        err = subs + dels + ins
        total_ref += len(ref)
        total_err += err
        scored += 1
        print(f"  {label}: {len(ref)} reference word(s), S {subs} D {dels} I {ins} "
              f"-> WER {100.0 * err / len(ref):.1f}%")
    if scored == 0:
        print("no clip could be scored")
        return 1
    print(f"average over {scored} clip(s): {100.0 * total_err / total_ref:.1f}% "
          f"({total_err} error(s) in {total_ref} reference word(s))")
    return 0


if __name__ == "__main__":
    sys.exit(main())
