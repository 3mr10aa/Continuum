#!/usr/bin/env python3
"""tests_resolve.py - acceptance tests for the resolution layer.

Each case is an utterance and what the resolver must return for it. The artefact
is results.json: every case with its expected answer, its actual answer and its
evidence. Nothing here checks an exit code, and nothing here is a claim about
Autodesk: the corpus is the only input.

Run: python3 tests_resolve.py --outdir ../05-artifacts/resolution
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import resolve as R  # noqa: E402

CASES = [
    {"id": "R01", "product": "autocad", "utterance": "قياس المسافة",
     "expect": {"status": "resolved", "canonical": "DIST"},
     "why": "the action-naming rule in its plain form: DIST is named by the measurement it makes"},
    {"id": "R02", "product": "autocad", "utterance": "عايز أقص",
     "expect": {"status": "resolved", "canonical": "TRIM"},
     "why": "an Egyptian sentence with the verb only; the term is a token inside it"},
    {"id": "R03", "product": "autocad", "utterance": "الروتيت",
     "expect": {"status": "resolved", "canonical": "ROTATE"},
     "why": "transliteration as its own route: the English sound in Arabic letters"},
    {"id": "R04", "product": "autocad", "utterance": "طبقة",
     "expect": {"status": "resolved", "canonical": "LAYER", "headless": "-LAYER"},
     "why": "resolved, and flagged: the console route cannot open the layer dialog"},
    {"id": "R05", "product": "autocad", "utterance": "اعمل لي قهوة",
     "expect": {"status": "refused", "refusal": "no_match"},
     "why": "nothing in the corpus is close; a resolver that answers here is guessing"},
    {"id": "R06", "product": "autocad", "utterance": "أبي أقص الخط", "dialect": "gulf",
     "expect": {"status": "refused", "refusal": "gulf_no_sourced_vocabulary"},
     "why": "no Gulf source naming a command was found, and every Gulf entry was withheld"},
    {"id": "R07", "product": "civil3d", "utterance": "البروفايل",
     "expect": {"status": "refused", "refusal": "ambiguous"},
     "why": "PROFILE and PROFILE VIEW both carry this word; two commands at one score is a question, not a choice"},
    {"id": "R08", "product": "civil3d", "utterance": "المسار",
     "expect": {"status": "refused", "refusal": "term_misleads"},
     "why": "the word reads as path or track and sits beside محور; resolving it would be confidently wrong"},
    {"id": "R09", "product": "civil3d", "utterance": "الكوريدور",
     "expect": {"status": "resolved", "canonical": "CORRIDOR"},
     "why": "the object-naming rule: Civil 3D is named by the object, with the verb as a wrapper"},
    {"id": "R10", "product": "civil3d", "utterance": "حصر الكميات",
     "expect": {"status": "resolved", "canonical": "QUANTITY TAKEOFF"},
     "why": "a multi-word Arabic object phrase"},
    {"id": "R11", "product": "revit", "utterance": "العائلة",
     "expect": {"status": "refused", "refusal": "pattern_unknown"},
     "why": "Revit has no established naming pattern, so no order may be assumed for an Arabic word"},
    {"id": "R12", "product": "revit", "utterance": "FAMILY",
     "expect": {"status": "resolved", "canonical": "FAMILY"},
     "why": "an exact English command name needs no pattern and is answered, with the pattern state stated"},
    {"id": "R13", "product": "navisworks", "utterance": "قص",
     "expect": {"status": "refused", "refusal": "no_corpus"},
     "why": "no corpus for this product; refusing is the only honest answer"},
]


def run(corpus_dir):
    paths = {k: os.path.join(corpus_dir, k + "-terms.json")
             for k in ("autocad", "civil3d", "revit")}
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--corpus-dir", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "corpus"))
    args = ap.parse_args()
    os.makedirs(args.outdir, exist_ok=True)
    results = run(args.corpus_dir)
    passed = sum(1 for r in results if r["pass"])
    doc = {
        "suite": "resolution layer",
        "cases": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "corpus": {
            "autocad": "vocabulary supplied separately (naming pattern established: action phrasing first)",
            "civil3d": "vocabulary supplied separately (naming pattern established: object noun first)",
            "revit": "vocabulary supplied separately (naming pattern unknown)",
        },
        "note": "The vocabulary is supplied separately from this package and is not "
                "shipped with it; its counts and contents are not described here.",
        "results": results,
    }
    path = os.path.join(args.outdir, "results.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2, ensure_ascii=False)
    print(json.dumps({k: doc[k] for k in ("suite", "cases", "passed", "failed")}, indent=2))
    print("written:", path)
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
