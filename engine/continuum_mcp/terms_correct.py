# SPDX-License-Identifier: GPL-3.0-or-later
"""The glossary, applied to a transcript: his technical terms put back after the recogniser.

Moved here from shell/tools/domain-correct.py, which lived under a tree the build no longer
ships, so the pass ran in the lane's measurement and nowhere a person could reach it. The rules
are the lane's, unchanged: normalise, phrase pass longest first, exact pass with the glued
article and conjunctions stripped, and the fuzzy pass off.

Why the fuzzy pass stays off, in the lane's own measurement: turned on as written it rewrote
ordinary Egyptian - التطبيق became "layer", رحت became "Revit" - and made word error worse,
43.4% to 56.6%. Exact and phrase matching do not do that, so they are what ships.

Nothing here calls a model or touches the network: text in, text out, and the substitutions are
returned so a measurement can count them.
"""
from __future__ import annotations

import csv
import json
import logging
import re
import sys
from collections import Counter
from pathlib import Path


HARAKAT = re.compile(r'[\u064B-\u0652\u0670\u0640]')

def norm(t):
    t = HARAKAT.sub('', t)
    t = re.sub(r'[^\u0600-\u06FF\s0-9A-Za-z]', ' ', t)
    for a, b in (('أ','ا'),('إ','ا'),('آ','ا'),('ى','ي'),('ة','ه')):
        t = t.replace(a, b)
    return t

FOLD_AR = [('ق','k'),('ك','k'),('خ','k'),('ث','s'),('س','s'),('ص','s'),('ذ','z'),('ز','z'),
           ('ظ','z'),('ط','t'),('ت','t'),('ض','d'),('د','d'),('ح','h'),('ه','h'),('غ','k'),
           ('ع','a'),('ء','a'),('ش','sh'),('ج','g'),('چ','g'),('ڤ','f'),('ف','f'),('ب','p'),
           ('پ','b'),('ي','i'),('ى','i'),('و','u'),('ا','a'),
           ('ر','r'),('ل','l'),('م','m'),('ن','n'),('ء','a')]

def pkey(s):
    """The folded phonetic key from the spec: the shape of the sound, not the spelling."""
    s = norm(s).lower()
    out = []
    for ch in s:
        if ch.isspace():
            continue
        rep = ch
        for a, b in FOLD_AR:
            if ch == a:
                rep = b
                break
        if rep.isascii() and rep.isalpha():
            rep = (rep.replace('c','k').replace('q','k').replace('x','ks')
                      .replace('ph','f'))
        out.append(rep)
    k = ''.join(out)
    k = re.sub(r'(.)\1+', r'\1', k)
    k = re.sub(r'[aeiou]', '', k)
    return k

def max_dist(key):
    n = len(key)
    if n <= 2: return 0
    if n <= 5: return 1
    if n <= 9: return 2
    return 3

def ed1(a, b, cap):
    if abs(len(a) - len(b)) > cap: return cap + 1
    prev = list(range(len(b)+1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j]+1, cur[j-1]+1, prev[j-1] + (ca != cb)))
        prev = cur
    return prev[-1]

def rows(path, fields):
    """These files are '#' comments followed by bare rows: no header line, so the
    column names come from the spec in data/lexicon/README.md."""
    with open(path, encoding='utf-8') as f:
        lines = [ln for ln in f if ln.strip() and not ln.startswith('#')]
    return [dict(zip(fields, ln.rstrip('\n').split('\t'))) for ln in lines]

def load(terms_path, map_path=None):
    terms, exact = {}, {}
    for row in rows(terms_path, ['id','canonical','script','category','variants','confidence','note']):
        # A row missing a column used to put the wrong value in the wrong field - one row's
        # confidence became the variant "high", which then rewrote the word "high" to "proctor",
        # and a match on it crashed the pass. A malformed row is skipped, not trusted.
        if not row.get('canonical') or not row.get('confidence') or not row.get('variants'):
            where = f"{Path(terms_path).name}:{row.get('id') or '?'}"
            SKIPPED.append(where)
            log.warning("glossary row skipped: %s has a missing column and is not trusted", where)
            continue
        terms[row['id']] = row
        for v in (row['variants'] or '').split(';'):
            v = v.strip()
            if v:
                exact.setdefault(norm(v).strip(), row)
    if map_path is not None:
        for row in rows(map_path, ['arabised_form','canonical','category','confidence','source']):
            exact.setdefault(norm(row['arabised_form']).strip(), {
                'canonical': row['canonical'], 'category': row['category'],
                'confidence': row['confidence'], 'id': 'map'})
    # every exact key that holds a space is a phrase, and phrases go first
    phrases = sorted([k for k in exact if ' ' in k], key=lambda k: -len(k.split()))
    return terms, exact, phrases

PREFIXES = ['وال','بال','فال','كال','لل','ال','و','ب','ف','ل']

def strip_prefix(key):
    for p in PREFIXES:
        if key.startswith(p) and len(key) - len(p) >= 3:
            return p, key[len(p):]
    return '', key

FUZZY_ENABLED = False   # see the note in correct(): it fires on ordinary Egyptian

def correct(text, exact, phrases):
    words = text.split()
    out, log = [], []
    i = 0
    while i < len(words):
        hit, span, rule = None, 1, None
        # 1. phrase pass, longest first
        for size in range(min(4, len(words) - i), 1, -1):
            key = norm(" ".join(words[i:i+size])).strip()
            if key in exact and exact[key].get('confidence') != 'low':
                hit, span, rule = exact[key], size, 'phrase'
                break
            pre, stem = strip_prefix(key)
            if pre and stem in exact and exact[stem].get('confidence') != 'low':
                row = dict(exact[stem])
                row['canonical'] = row['canonical'] if row.get('script') == 'latin' else pre + row['canonical']
                hit, span, rule = row, size, 'phrase+prefix'
                break
        # 2. exact pass, with the glued article and conjunctions stripped:
        #    الاوتوكاد is "the AutoCAD", والريفيت is "and the Revit".
        if not hit:
            key = norm(words[i]).strip()
            pre, stem = strip_prefix(key)
            if key in exact and exact[key].get('confidence') != 'low':
                hit, span, rule = exact[key], 1, 'exact'
            elif pre and stem in exact and exact[stem].get('confidence') != 'low':
                row = dict(exact[stem])
                # "على الإم سي بي" becomes "على MCP", not "على الMCP": the Arabic
                # article belongs to the Arabic word, and Latin terms do not take it.
                row['canonical'] = row['canonical'] if row.get('script') == 'latin' else pre + row['canonical']
                hit, span, rule = row, 1, 'exact+prefix'
        # 3. fuzzy pass, first consonant must match
        # The fuzzy pass is off until it can be tuned against a transcript that
        # actually contains terms. Turned on as written, it rewrote ordinary
        # Egyptian - التطبيق became "layer", رحت became "Revit" - and made word
        # error worse (43.4% -> 56.6%). Exact and phrase matching do not do that.
        if not hit and FUZZY_ENABLED:
            key = pkey(words[i])
            # The fuzzy pass is where over-correction lives: "رحت" must not become
            # Revit. Requiring four characters and the first two consonants to agree
            # keeps transliterations landing and ordinary Egyptian out.
            if len(key) >= 4:
                best = None
                for cand_key, row in _fuzzy_index(exact):
                    if cand_key[:2] != key[:2]:
                        continue
                    if row.get('script', 'latin') != 'latin':
                        continue
                    cap = 0 if row['confidence'] == 'low' else max_dist(key)
                    if cap == 0:
                        continue
                    d = ed1(key, cand_key, cap)
                    if d <= cap and (best is None or d < best[0]):
                        best = (d, row)
                if best:
                    hit, span, rule = best[1], 1, 'fuzzy'
        if hit:
            out.append(hit['canonical'])
            log.append({'from': " ".join(words[i:i+span]), 'to': hit['canonical'],
                        'rule': rule, 'id': hit['id'],
                        'category': hit.get('category',''), 'confidence': hit.get('confidence','')})
            i += span
        else:
            out.append(words[i]); i += 1
    return " ".join(out), log

_FUZZY = None
def _fuzzy_index(exact):
    global _FUZZY
    if _FUZZY is None:
        _FUZZY = [(pkey(k), row) for k, row in exact.items() if ' ' not in k]
    return _FUZZY

def wer(ref, hyp):
    r, h = norm(ref).split(), norm(hyp).split()
    d = [[0]*(len(h)+1) for _ in range(len(r)+1)]
    for i in range(len(r)+1): d[i][0] = i
    for j in range(len(h)+1): d[0][j] = j
    for i in range(1, len(r)+1):
        for j in range(1, len(h)+1):
            d[i][j] = min(d[i-1][j]+1, d[i][j-1]+1, d[i-1][j-1] + (r[i-1] != h[j-1]))
    return d[len(r)][len(h)], len(r)

# ---- where the lexicon lives, and the one entry point the voice path uses ----------------

log = logging.getLogger(__name__)

#: Rows the loader refused, by file and id. A malformed row must never pass quietly: one missing
#: column made the confidence "high" a variant, which made the word "high" an exact key that
#: rewrote it to "proctor", and a match on it raised inside the pass.
SKIPPED: list[str] = []

DATA = Path(__file__).resolve().parent / "data"
TERMS_FILE = DATA / "domain-terms.tsv"
CORPUS_FILE = DATA / "corpus-terms.tsv"
MAP_FILE = DATA / "arabised-map.tsv"
MANGLINGS_FILE = DATA / "manglings.tsv"

_LOADED = None


def lexicon():
    """The lexicon files, loaded once and merged. Missing files mean no correction, not a failure.

    domain-terms.tsv is the hand-checked list the lane wrote; corpus-terms.tsv is built from the
    civil-engineering corpus by scripts/build_glossary.py and carries only terms that are
    unambiguous as strings. The hand-checked list wins when the two disagree on a form.
    """
    global _LOADED
    if _LOADED is None:
        terms, exact = {}, {}
        # The manglings first: a form the recogniser produced for a term it meant is an exact key,
        # and the curated lists must not be able to overwrite it with something else.
        if MANGLINGS_FILE.exists():
            for row in rows(MANGLINGS_FILE, ["mangled", "canonical", "clip", "evidence", "added"]):
                key = norm(row.get("mangled") or "").strip()
                if not key or not row.get("canonical"):
                    continue
                exact.setdefault(key, {"canonical": row["canonical"], "category": "mangling",
                                       "confidence": "high", "id": "mangling"})
        for terms_file in (TERMS_FILE, CORPUS_FILE):
            if not terms_file.exists():
                continue
            t, e, _ = load(str(terms_file), str(MAP_FILE) if MAP_FILE.exists() else None)
            for key, row in t.items():
                terms.setdefault(key, row)
            for key, row in e.items():
                exact.setdefault(key, row)
        phrases = sorted([k for k in exact if " " in k], key=lambda k: -len(k.split()))
        if SKIPPED:
            log.warning("glossary: %d row(s) skipped and named above; the rest of the lexicon "
                        "applies as normal", len(SKIPPED))
        _LOADED = (terms, exact, phrases)
    return _LOADED


def correct_transcript(text: str) -> tuple[str, list[dict]]:
    """Text in, text with his terms restored, and the substitutions that were made."""
    if not text:
        return text, []
    terms, exact, phrases = lexicon()
    if not exact:
        return text, []
    return correct(text, exact, phrases)


def terms_corrected(text: str) -> str:
    """The same, when only the text is wanted."""
    return correct_transcript(text)[0]


__all__ = ["correct_transcript", "terms_corrected", "lexicon", "norm", "wer"]
