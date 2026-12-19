#!/usr/bin/env python3
"""Build the glossary the Arabic engine is fed, from the Telegram civil-engineering corpus.

Input: civil-pairs-printed-books-2026-12-10-v7.csv, 8,524 rows the extraction called "term" out of
13,450, each a pair an Arabic book printed beside its English. Output: the lexicon the correction
pass reads, in the same format as domain-terms.tsv.

The whole risk is that a glossary of thousands damages ordinary Arabic, so every rule here exists to
keep a word out rather than to let one in:

  1. Only rows the extraction marked "term" AND found in a two-column table layout
     (evidence_type=same_line_columns). Rows found in running text (same_line_runs) are sentence
     fragments - "متى تستخدم نسب التنفيذ | Units Duration Physical" - and are dropped whole.
  2. A phrase whose first word is a question word, a relative pronoun, a preposition or a
     conjunction is a sentence, not a term, and is dropped.
  3. A single word has to clear three gates: at least four letters, absent from the most common
     words of the corpus's own running text, and not a word this file's blocklist names. A term
     that is also an everyday Arabic word stays out of the exact pass, whatever its frequency.
  4. Two forms that normalise to the same key with different English canonicals are ambiguous and
     both are dropped.
  5. The fuzzy pass stays off. It was measured turning رحت into "Revit" and التطبيق into "layer"
     with 120 terms; with thousands behind it the damage would be far worse.

Everything dropped is counted by reason, and the counts are what the report carries.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import re
from pathlib import Path

HARAKAT = re.compile(r"[\u064B-\u0652\u0670\u0640]")

#: Words that make a phrase a sentence rather than a term. Not exhaustive by design: it is the
#: list that was checked against the corpus, and a phrase that starts with any of them is prose.
FUNCTION_WORDS = {
    "متى", "ما", "ماذا", "كيف", "لماذا", "اين", "هل", "من", "في", "على", "الى", "عن", "مع",
    "ولكن", "لكن", "ثم", "او", "و", "ف", "ب", "ل", "انه", "انها", "انه", "ان", "اذا", "حتى",
    "قد", "كان", "كانت", "يكون", "تكون", "هذا", "هذه", "ذلك", "تلك", "التي", "الذي", "الذين",
    "عندما", "بعد", "قبل", "كل", "بعض", "هو", "هي", "هم", "نحن", "انت", "انا", "لا", "لم",
    "لن", "كما", "ايضا", "فقط", "حيث", "بين", "خلال", "ضد", "نحو", "حول", "تحت", "فوق",
    # imperative and UI verbs: a table row in a software book is an instruction, not a term
    "ابدا", "ابدأ", "ادخل", "اختر", "اضغط", "حدد", "اكتب", "اذهب", "استخدم", "استعمل",
    "افتح", "اغلق", "شغل", "اضف", "احذف", "عدل", "انسخ", "الصق", "ارسل", "احفظ", "اطبع",
    "حمل", "نزل", "سجل", "ادخل", "يسمح", "يمكنك", "يمكن", "للمستخدم", "الخاص", "الخاصه",
}

#: Everyday words that are also printed as glossary entries by some books. A single word here is
#: never substituted, because in a voice note it is far more likely to be the ordinary word.
EVERYDAY = {
    "بيت", "شغل", "عمل", "يوم", "وقت", "ساعه", "شهر", "سنه", "راجل", "ست", "ولد", "بنت",
    "مياه", "مايه", "ارض", "سما", "شمس", "قمر", "باب", "شباك", "اوضه", "حجره", "طريق",
    "عربيه", "عجله", "مدرسه", "جامعه", "كتاب", "قلم", "ورقه", "فلوس", "سعر", "سوق",
    "اكل", "شرب", "نوم", "كلام", "سؤال", "جواب", "راي", "فكره", "حاجه", "شويه", "كتير",
    "قليل", "كبير", "صغير", "طويل", "قصير", "جديد", "قديم", "حلو", "وحش", "سريع", "بطيء",
    "مشكله", "حل", "سبب", "نتيجه", "مثال", "حالة", "طريقة", "نوع", "جزء", "عدد", "مقدار",
    "مسافه", "طول", "عرض", "ارتفاع", "عمق", "وزن", "حجم", "سرعه", "درجه", "نقطه", "خط",
    "سطح", "مستوى", "شكل", "لون", "صوره", "رسم", "خريطه", "مخطط", "تقرير", "ملف", "بيان",
    "قيمه", "سعر", "تكلفه", "ربح", "خساره", "ميزانيه", "حساب", "رقم", "نسبه", "ميه",
    "اول", "تاني", "تالت", "اخير", "ابتدائي", "نهائي", "كامل", "ناقص", "زياده", "نقصان",
    "قبل", "بعد", "فوق", "تحت", "جوه", "بره", "قريب", "بعيد", "يمين", "شمال",
    "ابيض", "اسود", "احمر", "اخضر", "ازرق", "اصفر", "رمادي", "بني", "برتقالي",
    "اخيرا", "اولا", "ثانيا", "اعلان", "اقتراب", "تعديل", "اجمالي", "اثناء", "اختياري",
    "ادخال", "اداء", "استشاره", "احتمال", "شهر", "يناير", "فبراير", "مارس", "ابريل", "مايو",
    "يونيو", "يوليو", "اغسطس", "سبتمبر", "اكتوبر", "نوفمبر", "ديسمبر",
}


def norm(text: str) -> str:
    """The same normalisation the correction pass matches on."""
    text = HARAKAT.sub("", text or "")
    text = re.sub(r"[^\u0600-\u06FF\s0-9A-Za-z]", " ", text)
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ى", "ي"), ("ة", "ه")):
        text = text.replace(a, b)
    return re.sub(r"\s+", " ", text).strip().lower()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="build-glossary")
    parser.add_argument("--csv", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--report", default="")
    parser.add_argument("--common-words", type=int, default=1200,
                        help="how many of the corpus's most common running-text words keep a phrase out")
    parser.add_argument("--common-words-single", type=int, default=8000,
                        help="the same for a single word, which needs a far wider net: a word that "
                             "is even slightly common is an everyday word in a voice note")
    args = parser.parse_args(argv)

    rows = list(csv.DictReader(open(args.csv, encoding="utf-8-sig")))
    dropped = collections.Counter()
    kept: dict[str, dict] = {}
    conflicts: set[str] = set()

    # The corpus's own running text, as a frequency list: a single word that is among its most
    # common words is an everyday word, whatever a table row said it meant.
    frequency: collections.Counter = collections.Counter()
    for row in rows:
        for word in norm(row.get("line_excerpt") or "").split():
            if len(word) > 1:
                frequency[word] += 1
    common = {word for word, _ in frequency.most_common(args.common_words)}
    common_single = {word for word, _ in frequency.most_common(args.common_words_single)}

    for row in rows:
        if row["pair_confidence"] != "term":
            dropped["the extraction did not call it a term"] += 1
            continue
        if row["evidence_type"] != "same_line_columns":
            dropped["found in running text, not in a two-column table"] += 1
            continue
        arabic = (row["term_ar_as_printed"] or "").strip()
        english = (row["term_en_as_printed"] or "").strip()
        if not arabic or not english:
            dropped["one side empty"] += 1
            continue
        key = norm(arabic)
        if not key:
            dropped["nothing left after normalisation"] += 1
            continue
        words = key.split()
        if words[0] in FUNCTION_WORDS:
            dropped["starts with a question word, pronoun, preposition or conjunction"] += 1
            continue
        if len(words) > 4:
            dropped["longer than four words, which is a sentence"] += 1
            continue
        if any(len(word) <= 2 for word in words):
            dropped["contains a one- or two-letter fragment"] += 1
            continue
        if any(word in FUNCTION_WORDS for word in words[1:]):
            dropped["contains a question word, pronoun, preposition or conjunction"] += 1
            continue
        if re.search(r"[A-Za-z0-9]", arabic):
            dropped["the Arabic side carries Latin letters or digits"] += 1
            continue
        if len(words) == 1:
            if len(key) < 5:
                dropped["a single word of four letters or fewer"] += 1
                continue
            if key in common_single:
                dropped["a single word among the corpus's most common running-text words"] += 1
                continue
            if key in EVERYDAY:
                dropped["a single word on the everyday list"] += 1
                continue
        entry = kept.setdefault(key, {"canonical": english, "raw": arabic,
                                      "books": set(), "english": collections.Counter()})
        entry["english"][english] += 1
        entry["books"].add(row["source_book"])

    # One key, one canonical. A form the books translated two ways is ambiguous, and an ambiguous
    # substitution is worse than no substitution.
    for key, entry in list(kept.items()):
        if len(entry["english"]) > 1:
            conflicts.add(key)
    for key in conflicts:
        dropped["one Arabic form with more than one English term"] += 1
        del kept[key]

    lines = [
        "# Built from civil-pairs-printed-books-2026-12-10-v7.csv by scripts/build_glossary.py.",
        "# Columns: id\tcanonical\tscript\tcategory\tvariants (semicolon separated)\tconfidence\tnote",
        "# Only rows the extraction called a term and found in a two-column table, minus every",
        "# single word that is also everyday Arabic. Regenerate rather than hand-edit.",
    ]
    for index, key in enumerate(sorted(kept), start=1):
        entry = kept[key]
        canonical = entry["english"].most_common(1)[0][0]
        books = len(entry["books"])
        lines.append("\t".join([
            f"C{index:05d}", canonical, "latin", "corpus", entry["raw"], "high",
            f"{books} book(s); key {key}",
        ]))
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")

    report = {
        "rows": len(rows),
        "kept": len(kept),
        "kept_multi_word": sum(1 for k in kept if " " in k),
        "kept_single_word": sum(1 for k in kept if " " not in k),
        "dropped": dict(dropped),
        "dropped_total": sum(dropped.values()),
    }
    print(json.dumps(report, ensure_ascii=False, indent=1))
    if args.report:
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
