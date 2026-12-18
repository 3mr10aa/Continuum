"""A read path reads: no directory made, no key decrypted, no audit file opened.

Three things a diagnostic path was doing:

* constructing the key store made its directory, so merely opening the providers screen created
  `secrets/` on a machine where nobody had saved a key;
* the providers list called `fingerprint()`, which is `load()` - it decrypted every stored key to
  draw eight characters on a row;
* constructing a read-only workspace made every root, and a read appended a line to the audit
  log, which is a write with no author.

Each one is asserted here against the thing that would have to happen for it to be true.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.filesystem.workspace import Workspace
from continuum_mcp.security.keystore import KeyStoreError, ProviderKeyStore

PROVIDERS = Path(__file__).resolve().parents[1] / "continuum_mcp" / "data" / "providers.json"


class _RefusesToDecrypt:
    """A protector that fails loudly if a read path asks it for a key."""

    name = "refuses"

    def protect(self, data):
        return data

    def unprotect(self, data):
        raise KeyStoreError("a read path decrypted a key")


class KeyStoreReadPathTests(unittest.TestCase):
    def test_constructing_the_store_creates_no_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            where = Path(tmp) / "secrets"
            ProviderKeyStore(where, allow_plaintext=True)
            self.assertFalse(where.exists(), "constructing the store made its directory")

    def test_a_fingerprint_is_recorded_not_recomputed_from_the_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ProviderKeyStore(Path(tmp), allow_plaintext=True)
            saved = store.save("alpha", "key-alpha-123")
            store._protector = _RefusesToDecrypt()
            self.assertEqual(store.fingerprint("alpha"), saved["fingerprint"])

    def test_a_key_saved_before_the_fingerprint_still_answers_and_is_not_rewritten(self):
        import base64
        import json

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "provider_keys.bin"
            # The legacy shape was the bare ciphertext *as this store's protector wrote it*: a
            # DPAPI blob on Windows, the plaintext bytes under the fallback elsewhere. Encoding it
            # with the plaintext protector while the store runs DPAPI is a fixture that could only
            # pass on the machine it was written on - it was never what the old format was.
            store = ProviderKeyStore(Path(tmp), allow_plaintext=True)
            legacy = {"alpha": base64.b64encode(store._protector.protect(b"key-alpha-123")).decode("ascii")}
            path.write_text(json.dumps(legacy), encoding="utf-8")
            before = path.read_text(encoding="utf-8")
            self.assertEqual(store.fingerprint("alpha"),
                             ProviderKeyStore.fingerprint_of("key-alpha-123"))
            self.assertEqual(path.read_text(encoding="utf-8"), before,
                             "a read rewrote the store")

    def test_a_legacy_entry_that_cannot_be_decrypted_is_named_and_left_alone(self):
        """A blob from another account or another machine is not a key this store can read."""
        import base64
        import json

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "provider_keys.bin"
            path.write_text(json.dumps({"alpha": base64.b64encode(b"not-our-ciphertext").decode("ascii")}),
                            encoding="utf-8")
            before = path.read_text(encoding="utf-8")
            store = ProviderKeyStore(Path(tmp), allow_plaintext=True)
            if store._protector.name == "plaintext-fallback":
                # The fallback decrypts anything, so this shape is only unreadable under DPAPI.
                self.assertEqual(store.fingerprint("alpha"),
                                 ProviderKeyStore.fingerprint_of("not-our-ciphertext"))
                return
            with self.assertRaises(KeyStoreError):
                store.fingerprint("alpha")
            self.assertEqual(path.read_text(encoding="utf-8"), before,
                             "a failed read rewrote the store")

    def test_the_providers_list_does_not_decrypt_a_stored_key(self):
        from continuum_mcp.http_api import ApiApp
        from continuum_mcp.orchestration import Panel
        from continuum_mcp.security import PermissionGate, RunLog

        class Caller:
            def call(self, **kwargs):
                return {"status": 200, "text": "answer"}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = RunLog(root / "runlog")
            gate = PermissionGate(root / "grants.json", runlog=log)
            store = ProviderKeyStore(root / "keys", allow_plaintext=True)
            provider = "openai"
            store.save(provider, "sk-fingerprint-me-please-123456")
            store._protector = _RefusesToDecrypt()
            app = ApiApp(providers_path=PROVIDERS, key_store=store, run_log=log,
                         permissions=gate, panel=Panel(Caller(), log, root / "runs", gate),
                         model_caller=Caller())
            rows = {row["id"]: row for row in app.provider_rows()}
            self.assertIn(provider, rows)
            self.assertTrue(rows[provider]["has_key"])
            self.assertEqual(len(rows[provider].get("fingerprint") or ""), 8,
                             "the providers list lost the fingerprint instead of reading it")


class WorkspaceReadPathTests(unittest.TestCase):
    def test_a_read_only_workspace_creates_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "workspace"
            Workspace([root])
            self.assertFalse(root.exists(), "constructing a read-only workspace made its root")

    def test_reading_does_not_open_the_audit_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "workspace"
            root.mkdir()
            (root / "note.txt").write_text("hello", encoding="utf-8")
            audit = Path(tmp) / "audit" / "filesystem.log"
            ws = Workspace([root], audit_path=audit)
            self.assertEqual(ws.read_text("note.txt"), "hello")
            self.assertFalse(audit.exists(), "a read wrote an audit line")

    def test_a_writable_workspace_still_audits_its_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "workspace"
            audit = Path(tmp) / "audit" / "filesystem.log"
            ws = Workspace([root], allow_writes=True, audit_path=audit)
            ws.write_text("out.txt", "hello")
            self.assertTrue(audit.exists())
            self.assertIn("write", audit.read_text(encoding="utf-8"))


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
