#!/usr/bin/env python3
"""Two transcripts, three numbers: how many words were added, lost and changed.

Written for the question "does the term prompt push the English transcript around", where the
interesting difference is a word that moved rather than a phrase that vanished. Punctuation is not a
word: both sides are lowercased and reduced to [a-z0-9']+ before the comparison, because a comma is
not an error and counting one would drown the answer.

Usage: python3 word_diff.py with-prompt.txt without-prompt.txt
"""
from __future__ import annotations

import difflib
import re
import sys
from pathlib import Path


def words(path: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", Path(path).read_text(encoding="utf-8").lower())


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: word_diff.py <with-prompt.txt> <without-prompt.txt>")
        return 2
    with_prompt, without = words(argv[1]), words(argv[2])
    matcher = difflib.SequenceMatcher(a=without, b=with_prompt)
    added = lost = changed = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if tag == "insert":
            added += j2 - j1
        elif tag == "delete":
            lost += i2 - i1
        else:
            changed += max(i2 - i1, j2 - j1)
    print(f"words with the prompt: {len(with_prompt)}; without it: {len(without)}")
    print(f"ADDED {added} LOST {lost} CHANGED {changed}")
    if added or lost or changed:
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag != "equal":
                print(f"  {tag}: without[{' '.join(without[i1:i2])!r}] -> with[{' '.join(with_prompt[j1:j2])!r}]")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
