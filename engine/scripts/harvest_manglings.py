#!/usr/bin/env python3
"""Harvest what the recogniser said when it meant a term.

More terms do not help if the recogniser never produces the terms: his clip came back with رفي for
Revit and أوتووك for AutoCAD, and no lexicon of correct spellings contains those. So the pairs come
from the transcripts themselves - a token that is close to a term's Arabic shape and is not a
plausible Arabic word on its own - and each one is written with the clip and the words it was heard
in, so a bad pair can be found and removed rather than defended.

Two gates, both conservative:
  * the mangled form must not be a word the corpus's own running text uses, and must be at least
    three letters, so a real Arabic word that merely resembles a term never becomes a key;
  * the term must be one the caller says the clip contains. The matcher proposes; a person confirms.

Usage:
  python3 harvest_manglings.py --transcript t.txt --clip audio-x.wav --terms "Revit,AutoCAD,MCB" \
      [--corpus civil-pairs.csv] [--write engine/continuum_mcp/data/manglings.tsv] [--date 2026-12-18]
"""
from __future__ import annotations

import argparse
import csv
import difflib
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from continuum_mcp.terms_correct import norm  # noqa: E402

#: The Arabic a Latin term is usually written with, letter by letter. Only consonants matter here:
#: the recogniser's mistakes are in the consonants, and vowels are what it adds and drops freely.
LATIN_TO_ARABIC = {
    "a": "ا", "b": "ب", "c": "ك", "d": "د", "e": "ي", "f": "ف", "g": "ج", "h": "ه",
    "i": "ي", "j": "ج", "k": "ك", "l": "ل", "m": "م", "n": "ن", "o": "و", "p": "ب",
    "q": "ق", "r": "ر", "s": "س", "t": "ت", "u": "و", "v": "ف", "w": "و", "x": "كس",
    "y": "ي", "z": "ز", " ": " ", "-": " ",
}
LONG_VOWELS = set("اووي")


def skeleton(letters: str) -> str:
    """The consonants of a form, in order, with the long vowels dropped."""
    return "".join(ch for ch in letters if ch not in LONG_VOWELS and ch.strip())


#: Letters a recogniser (and a writer) swap freely. A soft "c" is written سي in Arabic, so س and ك
#: have to compare equal or "m سي بي" never meets MCB.
FOLD = {"س": "ك", "ث": "ت", "ذ": "د", "ظ": "ز", "ض": "د", "ط": "ت", "ص": "س", "ح": "ه"}


def fold(shape: str) -> str:
    return "".join(FOLD.get(ch, ch) for ch in shape)


def term_shape(term: str) -> str:
    return skeleton("".join(LATIN_TO_ARABIC.get(ch, "") for ch in term.lower()))


def vocabulary(corpus: Path) -> set[str]:
    """Every word the corpus's running text uses - the test for 'a plausible Arabic word'."""
    words: set[str] = set()
    with corpus.open(encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            for word in norm(row.get("line_excerpt") or "").split():
                if len(word) > 1:
                    words.add(word)
    return words


def candidates(transcript: str, terms: list[str], words: set[str]) -> list[dict]:
    found: list[dict] = []
    tokens = [tok for tok in re.split(r"\s+", transcript) if tok.strip()]
    # a mangling can be more than one token ("m سي بي"), so the window is up to three
    for size in (1, 2, 3):
        for start in range(0, max(0, len(tokens) - size + 1)):
            phrase = " ".join(tokens[start:start + size])
            key = norm(phrase).strip()
            if len(key) < 3:
                continue
            if key in words:
                continue  # a word the corpus uses is a plausible Arabic word, whatever it resembles
            shape = fold(skeleton(key))
            if len(shape) < 2:
                continue
            for term in terms:
                wanted = fold(term_shape(term))
                if not wanted:
                    continue
                if wanted.startswith(shape) or shape.startswith(wanted):
                    score = 1.0
                else:
                    score = difflib.SequenceMatcher(a=shape, b=wanted).ratio()
                if score >= 0.75:
                    found.append({"mangled": phrase, "canonical": term, "score": round(score, 2),
                                  "shape": shape, "wanted": wanted})
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="harvest-manglings")
    parser.add_argument("--transcript", required=True)
    parser.add_argument("--clip", required=True)
    parser.add_argument("--terms", required=True, help="comma separated; the terms the clip contains")
    parser.add_argument("--corpus", default="")
    parser.add_argument("--write", default="")
    parser.add_argument("--date", default="")
    args = parser.parse_args(argv)

    transcript = Path(args.transcript).read_text(encoding="utf-8")
    terms = [t.strip() for t in args.terms.split(",") if t.strip()]
    words = vocabulary(Path(args.corpus)) if args.corpus else set()
    found = candidates(transcript, terms, words)
    if not found:
        print("no candidate: nothing in this transcript is close to a term without being a word")
        return 0
    for row in found:
        print(f"{row['score']:>4}  {row['mangled']!r} -> {row['canonical']}  "
              f"(shape {row['shape']} of {row['wanted']})")
    if args.write:
        target = Path(args.write)
        existing = target.read_text(encoding="utf-8") if target.exists() else ""
        with target.open("a", encoding="utf-8") as handle:
            for row in found:
                if norm(row["mangled"]).strip() in {norm(l.split("\t")[0]) for l in existing.splitlines()
                                                    if l and not l.startswith("#")}:
                    continue
                handle.write(f"{row['mangled']}\t{row['canonical']}\t{args.clip}\t"
                             f"harvested from the transcript\t{args.date}\n")
        print(f"appended to {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
