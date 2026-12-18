#!/usr/bin/env python3
"""Domain correction pass: after the recogniser, put his technical terms back.

Text in, text out. Nothing here touches the recogniser, so it can be measured
against the harness references on its own.

  ./tools/domain-correct.py data/lexicon/domain-terms.tsv data/lexicon/arabised-map.tsv <transcript.txt>
  ./tools/domain-correct.py data/lexicon/domain-terms.tsv data/lexicon/arabised-map.tsv <transcript.txt> --ref <reference.txt>

Implements the matching spec in data/lexicon/README.md:
  0 normalise first, and compare only normalised text
  1 phrase pass, longest variant first
  2 exact pass against the arabised map and the Latin canonicals
  3 fuzzy pass on a folded phonetic key, distance by key length, first
    consonant must match, low-confidence rows need distance 0
  4 log every substitution with the rule that fired
  5 the token count must not change except for deliberate phrase merges

Reported per run: term recall, false positives on ordinary Arabic, word error
before and after on the same reference, and the split by confidence - because a
pass that "improves" word error by rewriting the sentence is a fake result.
"""
import csv, json, re, sys
from collections import Counter, defaultdict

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

def load(terms_path, map_path):
    terms, exact = {}, {}
    if True:
        for row in rows(terms_path, ['id','canonical','script','category','variants','confidence','note']):
            terms[row['id']] = row
            for v in (row['variants'] or '').split(';'):
                v = v.strip()
                if v:
                    exact.setdefault(norm(v).strip(), row)
    if True:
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
            if key in exact and exact[key]['confidence'] != 'low':
                hit, span, rule = exact[key], size, 'phrase'
                break
            pre, stem = strip_prefix(key)
            if pre and stem in exact and exact[stem]['confidence'] != 'low':
                row = dict(exact[stem])
                row['canonical'] = row['canonical'] if row.get('script') == 'latin' else pre + row['canonical']
                hit, span, rule = row, size, 'phrase+prefix'
                break
        # 2. exact pass, with the glued article and conjunctions stripped:
        #    الاوتوكاد is "the AutoCAD", والريفيت is "and the Revit".
        if not hit:
            key = norm(words[i]).strip()
            pre, stem = strip_prefix(key)
            if key in exact and exact[key]['confidence'] != 'low':
                hit, span, rule = exact[key], 1, 'exact'
            elif pre and stem in exact and exact[stem]['confidence'] != 'low':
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

def main(argv):
    terms_path, map_path, path = argv[1], argv[2], argv[3]
    ref = argv[5] if len(argv) > 5 and argv[4] == '--ref' else None
    terms, exact, phrases = load(terms_path, map_path)
    hyp = open(path, encoding='utf-8').read()
    fixed, log = correct(hyp, exact, phrases)
    print("raw      :", hyp.strip())
    print("corrected:", fixed)
    print("substitutions:", len(log))
    for row in log:
        print(f"  {row['from']} -> {row['to']}  [{row['rule']} · {row['id']} · {row['category']} · {row['confidence']}]")
    print("token count: raw", len(hyp.split()), "corrected", len(fixed.split()),
          "delta", len(fixed.split()) - len(hyp.split()))
    if ref:
        ref_txt = open(ref, encoding='utf-8').read()
        e0, n0 = wer(ref_txt, hyp); e1, n1 = wer(ref_txt, fixed)
        print(f"word error: before {100*e0/n0:.1f}%  after {100*e1/n1:.1f}%  (ref words {n0})")
        spoken = {norm(t['canonical']).strip() for t in terms.values()} | {norm(v).strip() for t in terms.values() for v in (t['variants'] or '').split(';') if v.strip()}
        ref_words = norm(ref_txt).split()
        hit = [w for w in ref_words if w in spoken]
        got = [w for w in norm(fixed).split() if w in spoken]
        print(f"term recall: {len(got)}/{len(hit)} spoken terms in canonical form")
        fp = [r for r in log if norm(r['from']).strip() not in ref_words and r['rule'] != 'phrase']
        print(f"false positives on ordinary Arabic: {len(fp)}")
        by_conf = Counter(r['confidence'] for r in log)
        by_cat = Counter(r['category'] for r in log)
        print("by confidence:", dict(by_conf) or "none")
        print("by category:", dict(by_cat) or "none")
    json.dump({'substitutions': log}, open('/tmp/domain-log.json','w'), ensure_ascii=False, indent=1)

if __name__ == '__main__':
    main(sys.argv)
