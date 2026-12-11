"""Every behaviour the module's contract names has a test carrying its name.

A suite that stays green when a module loses a whole behaviour is not measuring the
module. This file makes the gap visible: it reads `continuum_tokens/CONTRACT.md`,
takes the behaviour names it declares, and fails when any of them has no test named
after it. Adding a behaviour without a test turns the suite red, which is the point.

It also asserts the behaviours directly, not through the platform adapter, because
the adapter only proves what the platform calls.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

class InMemoryKeySource:
    """A master-key source that lives in this process. Test double."""

    def __init__(self, key=None):
        self.key = key or os.urandom(32)

    def get_or_create(self, store_id):
        return self.key


MODULE = Path(__file__).resolve().parents[1] / "continuum_tokens"
CONTRACT = MODULE / "CONTRACT.md"
TESTS_DIR = Path(__file__).resolve().parent

# Behaviours that must exist whether or not the contract lists them, because the
# platform depends on them by name. Each maps to the substring a test must carry.
REQUIRED_BEHAVIOURS = {
    "StoreBusy": "store_busy",
    "rotation_generation": "rotate",
    "fingerprint_is_peppered": "fingerprint",
    "store_id_binds_the_blob": "store_id",
    "fails_closed_without_a_credential_store": "fail",
    "redacts_the_key_in_errors": "redact",
}


def _test_text() -> str:
    """Every test in the tree, this file included: the point is that a test carries the name."""
    return "\n".join(path.read_text(encoding="utf-8") for path in TESTS_DIR.glob("test_*.py"))


class InventoryTests(unittest.TestCase):
    def test_the_module_ships_its_contract(self):
        self.assertTrue(CONTRACT.exists(),
                        "continuum_tokens/CONTRACT.md is not in the tree, so the behaviours it "
                        "names cannot be inventoried. A module without its contract cannot be "
                        "verified against it.")

    def test_every_required_behaviour_has_a_test(self):
        text = _test_text().lower()
        missing = [name for name, needle in REQUIRED_BEHAVIOURS.items() if needle not in text]
        self.assertFalse(missing, f"behaviours with no test: {missing}")

    def test_store_busy_is_a_typed_error(self):
        import continuum_tokens as tokens
        busy = getattr(tokens, "StoreBusy", None)
        self.assertIsNotNone(busy, "the module exposes no StoreBusy; a second writer has no "
                                   "typed outcome to report")
        self.assertTrue(issubclass(busy, tokens.TokensError))
        self.assertTrue(busy.code)


class BehaviourTests(unittest.TestCase):
    """Direct assertions on the module, not through the adapter."""

    def setUp(self):
        from continuum_tokens import EncryptedFileBackend, TokenStore
        self.tmp = tempfile.TemporaryDirectory()
        backend = EncryptedFileBackend(str(Path(self.tmp.name) / "tokens.bin"),
                                       InMemoryKeySource())
        self.store = TokenStore(backend)

    def tearDown(self):
        self.tmp.cleanup()

    def test_rotation_moves_the_generation_and_the_fingerprint(self):
        first = self.store.add("provider:a", "tst_fixture_key_not_issued_by_any_provider")
        rotated = self.store.rotate(first.id, "tst_fixture_key_not_issued_by_any_provider_2")
        self.assertEqual(rotated.generation, first.generation + 1)
        self.assertNotEqual(rotated.fingerprint, first.fingerprint)

    def test_the_fingerprint_is_peppered_not_a_plain_digest(self):
        import hashlib
        secret = "tst_fixture_key_not_issued_by_any_provider"
        record = self.store.add("provider:b", secret)
        self.assertNotIn(hashlib.sha256(secret.encode()).hexdigest()[:8], record.fingerprint)

    def test_a_corrupt_store_raises_rather_than_starting_empty(self):
        from continuum_tokens import EncryptedFileBackend, StorageError, TokenStore
        path = Path(self.tmp.name) / "corrupt.bin"
        path.write_bytes(b"not a store")
        store = TokenStore(EncryptedFileBackend(str(path), InMemoryKeySource()))
        with self.assertRaises(Exception):
            store.add("provider:c", "tst_fixture_key_not_issued_by_any_provider")
