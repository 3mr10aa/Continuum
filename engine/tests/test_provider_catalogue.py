"""The catalogue the engine actually reads, in both schemas it may be handed.

Two facts this file protects, both learned the hard way:

* the states are not interchangeable. "One step short of a key link" and "no link at all" are
  different answers to a person looking for a provider that works, so the loader must not
  collapse them into one bucket;
* a row in the catalogue is not a provider that works. `callable` means a real call was answered,
  and the loader must never set it.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp import http_api
from continuum_mcp.http_api import load_providers


def _alone(tmp):
    """Read one catalogue file as the only catalogue.

    `load_providers` is the shipped list with the person's copy laid over it, on purpose - a
    stale copy must not hide a shipped provider. A test of what the person's own file says has
    to take the shipped one out of the picture, or it is measuring the merge and calling it the
    file: the old-schema test read 447 rows and reported the loader inventing providers.
    """
    empty = Path(tmp) / "nothing.json"
    empty.write_text("{}", encoding="utf-8")
    return mock.patch.object(http_api, "default_providers_path", lambda: empty)

SHIPPED = Path(__file__).resolve().parents[1] / "continuum_mcp" / "data" / "providers.json"


def write(tmp, data):
    path = Path(tmp) / "providers.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


class CatalogueTests(unittest.TestCase):
    def test_the_shipped_catalogue_is_the_rev_ten_pack(self):
        data = json.loads(SHIPPED.read_text(encoding="utf-8"))
        self.assertEqual(data["counts"], {"verified_key_link": 54, "key_route_one_step_short": 22,
                                          "homepage_only": 212, "no_link": 158})
        self.assertEqual(sum(data["counts"].values()), 446)

    def test_the_loader_reads_all_four_states_without_collapsing_two_of_them(self):
        rows = load_providers(SHIPPED)
        counts = Counter(row["state"] for row in rows)
        self.assertEqual(len(rows), 446)
        self.assertEqual(counts["verified"], 54)
        self.assertEqual(counts["one_step_short"], 22)
        self.assertEqual(counts["homepage_only"], 212)
        self.assertEqual(counts["no_link"], 158)
        self.assertNotEqual(counts["one_step_short"], 0, "the fourth state was folded into another bucket")
        self.assertNotEqual(counts["no_link"], 0, "the fourth state was folded into another bucket")

    def test_the_older_schema_still_loads(self):
        old = {"key_route_verified": [{"id": "a", "display_name": "A", "key_url": "https://a/keys"}],
               "key_route_gated_login": [{"id": "b", "display_name": "B"}],
               "homepage_only_listed": [{"id": "c", "display_name": "C"}]}
        with tempfile.TemporaryDirectory() as tmp:
            with _alone(tmp):
                rows = load_providers(write(tmp, old))
        self.assertEqual([row["state"] for row in rows], ["verified", "gated_login", "homepage_only"])
        self.assertEqual(rows[0]["key_url"], "https://a/keys")

    def test_a_rev_ten_key_link_carries_its_url_not_the_whole_evidence_object(self):
        rows = load_providers(SHIPPED)
        verified = [row for row in rows if row["state"] == "verified"]
        self.assertTrue(verified)
        for row in verified:
            self.assertNotIsInstance(row["key_url"], dict,
                                     "a row carries its evidence object where a URL belongs")

    def test_the_loader_never_calls_a_provider_callable(self):
        rows = load_providers(SHIPPED)
        self.assertFalse(any(row.get("callable") for row in rows),
                         "the catalogue declared a provider callable; only a real call may do that")

    def test_an_unknown_state_is_ignored_rather_than_invented(self):
        data = {"verified_key_link": [{"id": "a", "display_name": "A"}],
                "something_new": [{"id": "b", "display_name": "B"}]}
        with tempfile.TemporaryDirectory() as tmp:
            with _alone(tmp):
                rows = load_providers(write(tmp, data))
        self.assertEqual([row["id"] for row in rows], ["a"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
