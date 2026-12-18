"""The two data files the engine loads, checked rather than assumed.

The review never saw them: its export stops inside corpus-terms.tsv, so providers.json (446 rows)
and the rest of that file were reported as "unverified". This is the validator that makes them
verified - and keeps them verified when someone regenerates them.
"""
from __future__ import annotations

import json
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DATA = Path(__file__).resolve().parents[1] / "continuum_mcp" / "data"
PROVIDERS = DATA / "providers.json"
TERMS = DATA / "corpus-terms.tsv"

STATES = {"verified_key_link", "key_route_one_step_short", "homepage_only", "no_link"}
TERM_COLUMNS = ["id", "canonical", "script", "category", "variants", "confidence", "note"]


class ProviderCatalogueTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(PROVIDERS.read_text(encoding="utf-8"))

    def test_the_counts_are_the_rows(self):
        rows = [row for value in self.data.values() if isinstance(value, list) for row in value]
        self.assertEqual(sum(self.data["counts"].values()), len(rows))
        for state, expected in self.data["counts"].items():
            self.assertIn(state, STATES, f"an unknown state in the counts: {state}")
            self.assertEqual(len(self.data.get(state) or []), expected, state)

    def test_every_row_can_be_shown(self):
        for state in STATES:
            for row in self.data.get(state) or []:
                self.assertTrue(str(row.get("id") or "").strip(), f"{state}: a row with no id")
                self.assertTrue(str(row.get("display_name") or "").strip(),
                                f"{state}: {row.get('id')} has no name to show")

    def test_no_provider_appears_twice(self):
        ids = [row["id"] for state in STATES for row in self.data.get(state) or []]
        duplicates = [name for name, count in Counter(ids).items() if count > 1]
        self.assertEqual(duplicates, [], f"a provider is in two states at once: {duplicates}")


class CorpusTermsTests(unittest.TestCase):
    def rows(self):
        text = TERMS.read_text(encoding="utf-8")
        self.assertNotIn("\ufffd", text, "the file carries a replacement character")
        for number, line in enumerate(text.splitlines(), 1):
            if not line.strip() or line.startswith("#"):
                continue
            yield number, line.split("\t")

    def test_every_row_has_every_column(self):
        for number, cells in self.rows():
            self.assertEqual(len(cells), len(TERM_COLUMNS),
                             f"line {number} has {len(cells)} columns, not {len(TERM_COLUMNS)}")

    def test_no_term_is_listed_twice(self):
        """The id is the key, and one canonical term may carry several Arabic variants.

        "clockwise" appears twice with two different renderings, and that is the point of a
        glossary of variants; the same term with the same variant twice is the duplicate.
        """
        ids, entries = Counter(), Counter()
        for _number, cells in self.rows():
            ids[cells[0]] += 1
            entries[(cells[1].strip().lower(), cells[4].strip())] += 1
        self.assertEqual([i for i, n in ids.items() if n > 1], [], "a term id appears twice")
        repeated = [entry for entry, n in entries.items() if n > 1]
        self.assertEqual(repeated, [], f"the same term and variant are listed twice: {repeated[:5]}")

    def test_no_row_is_empty_where_it_matters(self):
        for number, cells in self.rows():
            for index in (0, 1, 2, 5):
                self.assertTrue(cells[index].strip(),
                                f"line {number}: {TERM_COLUMNS[index]} is empty")


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
