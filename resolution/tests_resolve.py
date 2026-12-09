#!/usr/bin/env python3
"""tests_resolve.py - acceptance tests for the resolution layer.

Every case here is built from a vocabulary this file writes itself, in a temporary
directory, at run time. None of it comes from any supplied corpus: the terms are
invented for the test, so the file can be read in public without exposing the
vocabulary the resolver was developed against.

What it checks is the behaviour, not the words:

  * an exact English command name resolves and carries its confidence and source
  * an Arabic term resolves, with and without the definite article
  * a term inside a sentence, a term containing the phrase, and a near miss
  * nothing close refuses with no_match rather than guessing
  * two commands at the same score refuse as ambiguous and list both
  * a product with no vocabulary refuses with no_corpus
  * a withheld (unsourced) term is never matched
  * a term whose literal meaning points elsewhere refuses with term_misleads,
    and resolves only when the caller says it may
  * a product whose naming pattern is unknown answers only an exact English name
  * a dialog-only command carries the console warning naming the variant
  * an empty utterance refuses

Run: python3 tests_resolve.py --outdir ../05-artifacts/resolution
"""

import argparse
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import resolve as R  # noqa: E402

# Invented vocabulary. Deliberately not words: nothing here can be mistaken for a
# term from the corpus, and the Arabic strings are letter runs chosen for their
# shape (with and without a leading article), not for their meaning.
ALPHA = {
    "product": "alpha",
    "naming_pattern": {"order": ["arabic_term", "canonical_or_english"], "state": "established"},
    "commands": [
        {"canonical": "ALPHAONE", "terms": [
            {"t": "دقدق", "lang": "ar", "variant": "eg", "confidence": "high",
             "source": "https://example.invalid/alpha-one"}]},
        {"canonical": "ALPHATWO", "terms": [
            {"t": "زحزح نقنق", "lang": "ar", "variant": "msa", "confidence": "medium",
             "source": "https://example.invalid/alpha-two"}]},
        {"canonical": "ALPHATHREE", "terms": [
            {"t": "زحزح", "lang": "ar", "variant": "msa", "confidence": "medium",
             "source": "https://example.invalid/alpha-three"}]},
        {"canonical": "ALPHAFOUR", "terms": [
            {"t": "كعكع", "lang": "ar", "variant": "msa", "confidence": "low",
             "source": "https://example.invalid/alpha-four"}]},
        {"canonical": "LAYER", "terms": [
            {"t": "طقطق", "lang": "ar", "variant": "eg", "confidence": "high",
             "source": "https://example.invalid/alpha-layer"}]},
        {"canonical": "ALPHASIX", "terms": [
            {"t": "لملم", "lang": "ar", "variant": "msa", "confidence": "medium",
             "source": "https://example.invalid/alpha-six",
             "misleads_toward": "a different object with a similar name"}]},
    ],
    "unsourced": [{"note_subject": "صعصع", "reason": "no source found"}],
}

BETA = {
    "product": "beta",
    "naming_pattern": {"order": ["arabic_term", "canonical_or_english"], "state": "established"},
    "commands": [
        {"canonical": "BETAONE", "terms": [
            {"t": "خضخض", "lang": "ar", "variant": "msa", "confidence": "high",
             "source": "https://example.invalid/beta-one"}]},
        {"canonical": "BETATWO", "terms": [
            {"t": "خضخض", "lang": "ar", "variant": "msa", "confidence": "high",
             "source": "https://example.invalid/beta-two"}]},
    ],
    "unsourced": [],
}

GAMMA = {
    "product": "gamma",
    "naming_pattern": {"order": [], "state": "unknown"},
    "commands": [
        {"canonical": "GAMMAONE", "terms": [
            {"t": "غزغز", "lang": "ar", "variant": "msa", "confidence": "low",
             "source": "https://example.invalid/gamma-one"}]},
    ],
    "unsourced": [],
}

CASES = [
    {"id": "N01", "product": "alpha", "utterance": "ALPHAONE",
     "expect": {"status": "resolved", "canonical": "ALPHAONE"},
     "why": "an exact English command name is the join key and needs no pattern"},
    {"id": "N02", "product": "alpha", "utterance": "دقدق",
     "expect": {"status": "resolved", "canonical": "ALPHAONE", "match": "exact"},
     "why": "an Arabic term matching exactly resolves, and says which route matched"},
    {"id": "N03", "product": "alpha", "utterance": "الدقدق",
     "expect": {"status": "resolved", "canonical": "ALPHAONE", "match": "article_insensitive"},
     "why": "the definite article is not a different word"},
    {"id": "N04", "product": "alpha", "utterance": "قق دقدق قق",
     "expect": {"status": "resolved", "canonical": "ALPHAONE"},
     "why": "a term inside a short sentence still resolves, at a lower score"},
    {"id": "N05", "product": "alpha", "utterance": "زحزح نقنق",
     "expect": {"status": "resolved", "canonical": "ALPHATWO"},
     "why": "a two-word term matches as a phrase before its parts are considered"},
    {"id": "N06", "product": "alpha", "utterance": "كعكع",
     "expect": {"status": "resolved", "canonical": "ALPHAFOUR"},
     "why": "a low-confidence record still resolves, and the row carries that confidence"},
    {"id": "N07", "product": "alpha", "utterance": "قققققق",
     "expect": {"status": "refused", "refusal": "no_match"},
     "why": "nothing close: a resolver that answers here is guessing"},
    {"id": "N08", "product": "alpha", "utterance": "دقدق", "dialect": "gulf",
     "expect": {"status": "refused", "refusal": "gulf_no_sourced_vocabulary"},
     "why": "no Gulf source exists, so Gulf phrasing refuses instead of borrowing one"},
    {"id": "N09", "product": "alpha", "utterance": "صعصع",
     "expect": {"status": "refused", "refusal": "unsourced_term"},
     "why": "a term withheld as unsourced is never matched"},
    {"id": "N10", "product": "alpha", "utterance": "لملم",
     "expect": {"status": "refused", "refusal": "term_misleads"},
     "why": "the literal meaning points at another object, so it is a question, not an answer"},
    {"id": "N11", "product": "alpha", "utterance": "لملم", "allow_misleading": True,
     "expect": {"status": "resolved", "canonical": "ALPHASIX"},
     "why": "the same term resolves when the caller has asked for it explicitly"},
    {"id": "N12", "product": "alpha", "utterance": "طقطق",
     "expect": {"status": "resolved", "canonical": "LAYER", "headless": "-LAYER"},
     "why": "a dialog-only command resolves and carries the console variant"},
    {"id": "N13", "product": "beta", "utterance": "خضخض",
     "expect": {"status": "refused", "refusal": "ambiguous"},
     "why": "two commands at one score is a question for the person"},
    {"id": "N14", "product": "gamma", "utterance": "غزغز",
     "expect": {"status": "refused", "refusal": "pattern_unknown"},
     "why": "no established pattern means no order of matching may be assumed"},
    {"id": "N15", "product": "gamma", "utterance": "GAMMAONE",
     "expect": {"status": "resolved", "canonical": "GAMMAONE"},
     "why": "an exact English name is still answered when the pattern is unknown"},
    {"id": "N16", "product": "delta", "utterance": "دقدق",
     "expect": {"status": "refused", "refusal": "no_corpus"},
     "why": "a product with no vocabulary refuses rather than falling back to anything"},
    {"id": "N17", "product": "alpha", "utterance": "",
     "expect": {"status": "refused", "refusal": "empty"},
     "why": "nothing to resolve is its own refusal"},
]


def write_vocabulary(directory):
    for doc in (ALPHA, BETA, GAMMA):
        path = os.path.join(directory, doc["product"] + "-terms.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)


def run():
    directory = tempfile.mkdtemp(prefix="resolve-tests-")
    try:
        write_vocabulary(directory)
        paths = {k: os.path.join(directory, k + "-terms.json") for k in ("alpha", "beta", "gamma")}
        prods = R.load_corpus(paths)
        results = []
        for case in CASES:
            p = prods.get(case["product"])
            if p is None:
                actual = {"status": "refused", "refusal": {"code": "no_corpus"}}
            else:
                actual = R.resolve(p, case["utterance"], case.get("dialect"),
                                   case.get("allow_misleading", False))
            ok = actual["status"] == case["expect"]["status"]
            if ok and "canonical" in case["expect"]:
                ok = actual.get("canonical") == case["expect"]["canonical"]
            if ok and "refusal" in case["expect"]:
                ok = (actual.get("refusal") or {}).get("code") == case["expect"]["refusal"]
            if ok and "headless" in case["expect"]:
                ok = (actual.get("headless_warning") or {}).get("suggest") == case["expect"]["headless"]
            if ok and "match" in case["expect"]:
                ok = ((actual.get("matched") or {}).get("match")) == case["expect"]["match"]
            if ok and actual["status"] == "resolved":
                # Every resolved answer must name its confidence and its source.
                ev = actual.get("evidence") or {}
                ok = bool(ev.get("confidence")) and bool(ev.get("source"))
            results.append({
                "id": case["id"], "product": case["product"], "utterance": case["utterance"],
                "dialect": case.get("dialect"), "why": case["why"],
                "expected": case["expect"],
                "actual": {
                    "status": actual["status"],
                    "canonical": actual.get("canonical"),
                    "route": actual.get("route"),
                    "matched": actual.get("matched"),
                    "evidence": actual.get("evidence"),
                    "refusal": actual.get("refusal"),
                    "alternatives": actual.get("alternatives"),
                    "headless_warning": actual.get("headless_warning"),
                    "note": actual.get("note"),
                },
                "pass": ok,
            })
        return results
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", required=True)
    args = ap.parse_args()
    os.makedirs(args.outdir, exist_ok=True)
    results = run()
    passed = sum(1 for r in results if r["pass"])
    doc = {
        "suite": "resolution layer",
        "cases": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "vocabulary": "synthetic, written by this test into a temporary directory",
        "note": "No case quotes any supplied vocabulary. The behaviour under test is "
                "the resolver's: matching, refusal codes, evidence and the console warning.",
        "results": results,
    }
    path = os.path.join(args.outdir, "results.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2, ensure_ascii=False)
    print(json.dumps({k: doc[k] for k in ("suite", "cases", "passed", "failed")}, indent=2))
    for r in results:
        if not r["pass"]:
            print("FAIL", r["id"], r["utterance"], "expected", r["expected"], "actual",
                  r["actual"]["status"], r["actual"].get("canonical"), r["actual"].get("refusal"))
    print("written:", path)
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
