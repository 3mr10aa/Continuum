"""Nine products: every one is either routed or refused by name. No third state.

The defect this file exists for: a product declared reachable because a map says so, with
nothing that ever calls it. So each product must reach exactly one of two outcomes - a route a
call path can take, or a refusal that names the channels that would work - and the test asserts
which one it is rather than accepting "declared".
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.products import (COM, DA, DESKTOP_PIPE, PRODUCTS, ProductRefusal,
                                    resolve, table, verify_against_engines)

NINE = {"autocad", "revit", "civil3d", "inventor", "3dsmax", "fusion", "navisworks",
        "robot", "plant3d"}


class DeclarationTests(unittest.TestCase):
    def test_all_nine_products_are_registered(self):
        self.assertEqual(set(PRODUCTS), NINE)

    def test_plant3d_is_registered_not_a_comment(self):
        self.assertIn("plant3d", PRODUCTS)
        # Plant 3D has no call path in this package, so it declares no channel and refuses by name.
        # A channel here would be a promise nothing keeps.
        self.assertTrue(PRODUCTS["plant3d"].refusal_names)

    def test_every_product_declares_what_reaches_it_or_what_would(self):
        """A product either has a channel a call path can take, or it refuses and names one.

        Declaring a channel nothing implements is the defect this table exists to prevent, so an
        empty channel list is correct for a product with no call path - what is not allowed is
        having neither a channel nor a refusal that names what would work.
        """
        for key, product in PRODUCTS.items():
            self.assertTrue(product.channels or product.refusal_names,
                            f"{key} declares neither a channel nor a refusal")
            self.assertTrue(product.formats, f"{key} declares no input format")
            self.assertTrue(product.cannot, f"{key} does not say what it cannot do")
            self.assertTrue(product.refusal_names, f"{key} has no refusal to offer")

    def test_every_product_reaches_a_route_or_a_refusal(self):
        for key, product in PRODUCTS.items():
            routed = refused = False
            for channel in (DESKTOP_PIPE, COM, DA):
                try:
                    resolve(key, channel)
                    routed = True
                except ProductRefusal as refusal:
                    refused = True
                    self.assertTrue(refusal.alternatives, f"{key}: refusal names no alternative")
            self.assertTrue(routed or refused, f"{key} is neither routed nor refused")
            if not product.engine_prefix:
                with self.assertRaises(ProductRefusal):
                    resolve(key, DA)

    def test_a_product_with_no_engine_refuses_design_automation_by_name(self):
        for key in ("civil3d", "navisworks", "robot", "plant3d", "inventor", "fusion"):
            with self.assertRaises(ProductRefusal) as caught:
                resolve(key, DA)
            self.assertIn("desktop-pipe", str(caught.exception), key)

    def test_a_year_without_an_engine_is_refused_not_defaulted_to_newest(self):
        engines = {"RevitIO2024": [2024], "RevitIO2025": [2025]}
        with self.assertRaises(ProductRefusal) as caught:
            resolve("revit", DA, year=2026, engines=engines)
        self.assertIn("RevitIO2024", str(caught.exception))

    def test_an_engine_the_live_list_does_not_contain_is_refused(self):
        engines = {"AutoCADIO2025": [2025]}
        with self.assertRaises(ProductRefusal):
            resolve("autocad", DA, year=2026, engines=engines)

    def test_a_published_engine_resolves(self):
        engines = {"AutoCADIO2026": [2026], "RevitIO2026": [2026], "3dsMaxIO2026": [2026]}
        for key in ("autocad", "revit", "3dsmax"):
            route = resolve(key, DA, year=2026, engines=engines)
            self.assertEqual(route.engine_id, f"{PRODUCTS[key].engine_prefix}2026")

    def test_the_declaration_against_a_live_list_reports_every_product(self):
        rows = verify_against_engines({"AutoCADIO2026": [2026]})
        self.assertEqual({row["product"] for row in rows}, NINE)
        for row in rows:
            self.assertIn(row["verdict"], ("no engine claimed", "prefix found",
                                           "prefix absent from the live list"))

    def test_the_table_carries_the_seven_columns_a_person_reads(self):
        rows = table()
        self.assertEqual(len(rows), 9)
        for row in rows:
            for column in ("product", "channels", "engine_prefix", "formats", "cannot",
                           "refusal_names", "console"):
                self.assertIn(column, row)


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
