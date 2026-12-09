#!/usr/bin/env python3
"""resolve.py - the resolution layer: a person's phrasing, Arabic or English,
becomes one canonical Autodesk command, or a refusal that says why.

It reads the three corpus files this account built on 2026-12-07:
autocad-terms.json, civil3d-terms.json, revit-terms.json. Each carries its own
naming pattern, its own confidence rule and its own sources. Nothing here
invents a term, and nothing here falls back to "the nearest guess".

The rules, and where each comes from:

  * Per-product match order comes from the corpus itself, field naming_pattern
    .order. AutoCAD: action phrasing first, object noun second. Civil 3D: object
    noun first. (corpus: finding_naming_pattern, both products.)
  * A product whose naming_pattern.state is not "established" must refuse rather
    than default to an order. Revit is in that state. (corpus: if_unknown.)
  * A term the corpus withheld as unsourced is never matched. (corpus: unsourced,
    the corpus names two such rows, for two products; the terms themselves stay
    out of this file.)
  * A term the corpus marks misleads_toward is refused rather than resolved,
    because it is exactly the row a naive matcher gets confidently wrong.
    (corpus: finding_class_note, Civil 3D.)
  * Gulf-dialect phrasing is refused: no Gulf source naming an AutoCAD command
    was found, and the corpus withheld every Gulf entry rather than guessing.
    (corpus: unsourced, concerns_region gulf.)
  * Two commands at the same score is a refusal, not a coin toss.
  * Every answer carries the confidence of the record behind it and the URL it
    came from. (brief v4, D3: the resolver must say which confidence it used.)
"""

import argparse
import json
import os
import re
import sys
import unicodedata
from difflib import SequenceMatcher

THRESHOLD = 0.5
DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")

# Canonicals whose only documented route opens a dialog or palette. The console
# route cannot run them; the report says so and names the command-line variant.
# Source: the headless routes report, section 3 ("you must use the command-line
# variant (-LAYER not LAYER ...)").
DIALOG_ONLY = {
    "LAYER": "-LAYER",
    "PROPERTIES": "no console equivalent documented in this corpus",
}


def norm(s):
    s = unicodedata.normalize("NFKC", s or "").strip().lower()
    s = DIACRITICS.sub("", s)
    s = s.replace("\u0640", "")
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ٱ", "ا"),
                 ("ى", "ي"), ("ة", "ه"), ("ؤ", "و"), ("ئ", "ي")):
        s = s.replace(a, b)
    s = re.sub(r"[^\w\u0600-\u06FF]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def strip_article(s):
    return re.sub(r"(^|\s)ال", r"\1", s)


def has_arabic(s):
    return any("\u0600" <= ch <= "\u06FF" for ch in s or "")


class Product:
    def __init__(self, key, doc):
        self.key = key
        self.doc = doc
        self.pattern = doc.get("naming_pattern") or {}
        self.order = self.pattern.get("order") or []
        self.state = self.pattern.get("state")
        self.rows = []          # (canonical, term, lang, variant, confidence, source, extra)
        self.unsourced_subjects = set()
        for c in doc.get("commands", []):
            canon = c["canonical"]
            self.rows.append((canon, canon, "en", None, None, None, {"term_class": "canonical"}))
            for t in c.get("terms", []):
                self.rows.append((
                    canon, t.get("t", ""), t.get("lang"), t.get("variant"),
                    t.get("confidence"), t.get("source"),
                    {k: t[k] for k in ("kind", "aspect", "term_class", "misleads_toward", "locator") if k in t},
                ))
        for u in doc.get("unsourced", []):
            subj = u.get("note_subject")
            if subj:
                self.unsourced_subjects.add(norm(subj))

    def route_for(self, lang, variant):
        if lang == "en":
            return "canonical_or_english"
        if variant in ("msa", "eg", "iq"):
            return "arabic_term"
        return "arabic_term"


def score(utt, term_key):
    if not term_key:
        return 0.0, None
    if utt == term_key:
        return 1.0, "exact"
    if strip_article(utt) == strip_article(term_key):
        return 0.95, "article_insensitive"
    ut, tt = utt.split(), term_key.split()
    if len(tt) >= 2 and set(tt) <= set(ut):
        return 0.8, "phrase_contained"
    if len(ut) >= 2 and set(ut) <= set(tt):
        return 0.8, "phrase_contained"
    # A single short Arabic word inside a short sentence: the term is
    # a substring of a token, not a token of its own. This is the weakest rule in
    # the file; it is capped below a phrase match and it never overrides one.
    if len(tt) == 1 and len(tt[0]) >= 2 and tt[0] in utt and len(ut) <= 8:
        return 0.7, "token_in_utterance"
    r = SequenceMatcher(None, utt, term_key).ratio()
    if r >= 0.86:
        return 0.6, "fuzzy"
    return 0.0, None


def resolve(product, utterance, dialect=None, allow_misleading=False):
    utt = norm(utterance)
    out = {
        "input": {"product": product.key, "utterance": utterance, "normalised": utt,
                  "dialect": dialect, "language": "ar" if has_arabic(utt) else "en"},
        "pattern_state": product.state,
        "status": "refused",
        "canonical": None,
        "route": None,
        "matched": None,
        "evidence": None,
        "alternatives": [],
        "refusal": None,
        "headless_warning": None,
    }

    def refuse(code, message, **kw):
        out["status"] = "refused"
        out["refusal"] = dict(code=code, message=message, **kw)
        return out

    if not utt:
        return refuse("empty", "nothing to resolve")

    if utt in product.unsourced_subjects:
        return refuse(
            "unsourced_term",
            "the corpus withheld this term as unsourced; it is not guessed here",
        )

    if dialect == "gulf" and has_arabic(utt):
        return refuse(
            "gulf_no_sourced_vocabulary",
            "no Gulf-dialect source naming a command in this product was found; "
            "every Gulf entry was withheld rather than guessed",
        )

    cands = []
    for canon, term, lang, variant, conf, src, extra in product.rows:
        if lang == "ar" and not has_arabic(utt):
            continue
        s, how = score(utt, norm(term))
        if s <= 0:
            continue
        if product.state != "established":
            # No established order exists, so only an exact English identity is
            # answered; anything else would be a default.
            if lang != "en" or how not in ("exact", "article_insensitive"):
                continue
        route = "english_noun_in_arabic" if (lang == "en" and has_arabic(utt)) else product.route_for(lang, variant)
        rank = product.order.index(route) if route in product.order else len(product.order)
        cands.append({
            "canonical": canon, "term": term, "lang": lang, "variant": variant,
            "confidence": conf, "source": src, "score": s, "how": how,
            "route": route, "route_rank": rank, "extra": extra,
        })

    if not cands:
        if product.state != "established":
            return refuse(
                "pattern_unknown",
                "this product has no established naming pattern, so no order of "
                "matching may be assumed; only an exact English command name is answered",
            )
        return refuse("no_match", "no term in the corpus reaches the match threshold")

    cands.sort(key=lambda c: (-c["score"], c["route_rank"]))
    best = cands[0]
    if best["score"] < THRESHOLD:
        return refuse("below_threshold", "best candidate is below the threshold",
                      best={"canonical": best["canonical"], "score": best["score"]})

    tied = [c for c in cands if abs(c["score"] - best["score"]) < 1e-9]
    distinct = {c["canonical"] for c in tied}
    if len(distinct) > 1:
        out["status"] = "refused"
        out["alternatives"] = [
            {"canonical": c["canonical"], "term": c["term"], "source": c["source"]}
            for c in tied
        ]
        out["refusal"] = {
            "code": "ambiguous",
            "message": "more than one command matches at the same score; this is a "
                       "question for the person, not a choice for the resolver",
        }
        return out

    if best["extra"].get("misleads_toward") and not allow_misleading:
        return refuse(
            "term_misleads",
            "the matched term's literal meaning points at a different object "
            "(%s); resolving it would be confidently wrong" % best["extra"]["misleads_toward"],
            matched=best["term"],
            canonical=best["canonical"],
        )

    out["status"] = "resolved"
    out["canonical"] = best["canonical"]
    out["route"] = best["route"]
    out["matched"] = {"term": best["term"], "language": best["lang"],
                      "variant": best["variant"], "score": best["score"],
                      "match": best["how"]}
    # A canonical-name match carries no page URL: the canonical name is the
    # corpus join key, not a sourced term. Say so rather than borrow a URL.
    out["evidence"] = {
        "confidence": best["confidence"] or "canonical_name",
        "source": best["source"] or ("corpus: %s-terms.json commands[].canonical (join key, no page URL)" % product.key),
        "fields": best["extra"],
    }
    others = [c for c in cands if c["canonical"] != best["canonical"]]
    out["alternatives"] = [
        {"canonical": c["canonical"], "term": c["term"], "score": c["score"],
         "source": c["source"]}
        for c in others[:3]
    ]
    if best["canonical"] in DIALOG_ONLY:
        out["headless_warning"] = {
            "reason": "dialog_only",
            "detail": "this command opens a dialog or palette and cannot run on the "
                      "console route; use the command-line variant",
            "suggest": DIALOG_ONLY[best["canonical"]],
            "source": "headless routes report, section 3 (accoreconsole)",
        }
    if product.state != "established":
        out["note"] = ("pattern_state is %s: only an exact English command name is "
                       "answered for this product" % product.state)
    return out


def load_corpus(paths):
    prods = {}
    for key, path in paths.items():
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                prods[key] = Product(key, json.load(f))
    return prods


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus-dir", required=True)
    ap.add_argument("--product", required=True)
    ap.add_argument("--utterance", required=True)
    ap.add_argument("--dialect", default=None)
    ap.add_argument("--allow-misleading", action="store_true")
    args = ap.parse_args()

    paths = {
        "autocad": os.path.join(args.corpus_dir, "autocad-terms.json"),
        "civil3d": os.path.join(args.corpus_dir, "civil3d-terms.json"),
        "revit": os.path.join(args.corpus_dir, "revit-terms.json"),
    }
    prods = load_corpus(paths)
    p = prods.get(args.product)
    if p is None:
        print(json.dumps({"status": "refused",
                          "refusal": {"code": "no_corpus",
                                      "message": "no corpus for product %r" % args.product}},
                         indent=2, ensure_ascii=False))
        return 2
    print(json.dumps(resolve(p, args.utterance, args.dialect, args.allow_misleading),
                     indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
