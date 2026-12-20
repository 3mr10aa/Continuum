# SPDX-License-Identifier: GPL-3.0-or-later
"""The pinned-but-not-offered models: recorded once, never selectable before they are measured.

The failure this prevents: a model id that the picker can return, whose speed and memory
nobody has measured, so the person chooses it and the app promises something no test holds.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.local_runtime import manifest

PERMISSIVE = {"Apache-2.0", "MIT", "BSD-3-Clause", "PSF-2.0"}


class TheCandidates(unittest.TestCase):
    def test_every_candidate_is_pinned_by_name_size_and_hash(self):
        self.assertTrue(manifest.CANDIDATE_MODELS)
        for model_id, spec in manifest.CANDIDATE_MODELS.items():
            with self.subTest(model=model_id):
                self.assertEqual(len(spec["sha256"]), 64)
                self.assertTrue(all(c in "0123456789abcdef" for c in spec["sha256"]))
                self.assertGreater(spec["bytes"], 0)
                self.assertTrue(spec["url"].endswith(spec["file"]))
                self.assertIn(spec["licence"], PERMISSIVE)

    def test_no_candidate_is_offered_before_it_is_measured(self):
        self.assertFalse(set(manifest.CANDIDATE_MODELS) & set(manifest.MODELS),
                         "a candidate must be measured before it joins MODELS")
        for model_id in manifest.CANDIDATE_MODELS:
            with self.assertRaises(KeyError):
                manifest.model_spec(model_id)

    def test_every_offered_model_carries_its_measurements(self):
        for model_id, spec in manifest.MODELS.items():
            with self.subTest(model=model_id):
                measured = spec.get("measured") or {}
                self.assertIn("tokens_per_second_one_core", measured)
                self.assertIn("peak_rss_mib", measured)


if __name__ == "__main__":
    unittest.main()
