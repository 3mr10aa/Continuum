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

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.http_api import load_providers

SHIPPED = Path(__file__).resolve().parents[1] / "continuum_mcp" / "data" / "providers.json"


def write(tmp, data):
    path = Path(tmp) / "providers.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


class CatalogueTests(unittest.TestCase):
    def test_the_shipped_catalogue_is_the_rev_ten_pack(self):
        data = json.loads(SHIPPED.read_text(encoding="utf-8"))
        # The file is generated from shell/providers.compile.json by shell/tools/gen_providers.py,
        # so these numbers come from that source. They were 446 for the rev-ten pack, which this
        # tree no longer ships; a pin on a number nobody generates is worse than no pin.
        self.assertEqual(data["counts"]["providers"], 147)
        self.assertEqual(data["counts"]["key_route_verified"], 135)
        self.assertEqual(data["counts"]["key_route_gated_login"], 5)
        self.assertEqual(data["counts"]["homepage_only_listed"], 7)
        self.assertEqual(len(data["providers"]), 147)

    def test_the_loader_reads_every_state_without_collapsing_two_of_them(self):
        # The source carries three states, not the rev-ten pack's four: a verified key link, a route
        # behind a sign-in, and a provider listed with a homepage only. The assertion that matters is
        # that each keeps its own name on the way out, so no two of them arrive as one.
        rows = load_providers(SHIPPED)
        counts = Counter(row["state"] for row in rows)
        self.assertEqual(len(rows), 147)
        self.assertEqual(counts["verified"], 135)
        self.assertEqual(counts["gated_login"], 5)
        self.assertEqual(counts["homepage_only"], 7)
        self.assertEqual(sum(counts.values()), 147)
        self.assertNotEqual(counts["gated_login"], 0, "the gated state was folded into another bucket")
        self.assertNotEqual(counts["homepage_only"], 0, "the homepage state was folded into another bucket")

    def test_the_older_schema_still_loads(self):
        old = {"key_route_verified": [{"id": "a", "display_name": "A", "key_url": "https://a/keys"}],
               "key_route_gated_login": [{"id": "b", "display_name": "B"}],
               "homepage_only_listed": [{"id": "c", "display_name": "C"}]}
        with tempfile.TemporaryDirectory() as tmp:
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
        # The bucket names are the ones the loader reads; verified_key_link was the rev-ten name
        # and is now as unknown as something_new, which is exactly what this test is about.
        data = {"key_route_verified": [{"id": "a", "display_name": "A"}],
                "something_new": [{"id": "b", "display_name": "B"}]}
        with tempfile.TemporaryDirectory() as tmp:
            rows = load_providers(write(tmp, data))
        self.assertEqual([row["id"] for row in rows], ["a"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
