#!/usr/bin/env python3
"""The glossary guard: the shipped matcher must not change ordinary speech.

The fixture is the ASR lane's: 52 cases, each with an expected value equal to its input, because the
glossary must do nothing to ordinary Egyptian and must never turn Arabic into Latin. It was measured
against the lane's own reference matcher, which does not reproduce the corruption we actually saw, so
this runner applies OUR matcher - terms_correct.correct_transcript - and the number it prints is the
shipped one.

Two assertions per case: the text comes back exactly as it went in, and the Latin letter count never
grows. Exit 1 on any case that fails either.

Usage: python3 run_glossary_guard.py [--fixture PATH]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="run-glossary-guard")
    parser.add_argument("--fixture", default=str(_ROOT / "tests" / "glossary_guard.json"))
    args = parser.parse_args(argv)

    from continuum_mcp import terms_correct

    fixture = json.loads(Path(args.fixture).read_text(encoding="utf-8"))
    cases = fixture["cases"]
    changed = latin = 0
    for case in cases:
        got, log = terms_correct.correct_transcript(case["input"])
        if got != case["expected"]:
            changed += 1
            print(f"FAIL {case['id']}")
            print(f"  in : {case['input']}")
            print(f"  got: {got}")
            print(f"  exp: {case['expected']}")
            print(f"  substitutions: {[(r['from'], r['to'], r['rule']) for r in log]}")
        before = len(re.findall(r"[A-Za-z]", case["input"]))
        after = len(re.findall(r"[A-Za-z]", got))
        if after > before:
            latin += 1
            print(f"LATIN {case['id']}: output gained {after - before} Latin letter(s)")
    total = len(cases)
    print(f"{total - changed}/{total} unchanged, {changed} modified, {latin} gained Latin letters")
    return 0 if not (changed or latin) else 1


if __name__ == "__main__":
    sys.exit(main())
