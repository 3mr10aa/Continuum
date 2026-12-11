"""Platform gates: local key store, redacted run log, default-deny permission, ask-before-execute."""
import json, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from continuum_mcp.security import (ProviderKeyStore, KeyStoreError, RunLog, PermissionGate,
                                    PermissionDenied, ClarificationGate, NeedsClarification,
                                    redact, register_secret)

FAKE_KEY = "sk-live-9f3c1d7a2b4e6f8a0c5d3e1b"

class KeyStoreTests(unittest.TestCase):
    def test_roundtrip_and_ciphertext_on_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ProviderKeyStore(Path(tmp), allow_plaintext=True)
            store.save("openai", FAKE_KEY)
            self.assertEqual(store.load("openai"), FAKE_KEY)
            raw = (Path(tmp) / "provider_keys.bin").read_text()
            self.assertNotIn(FAKE_KEY, raw, "the key must never sit in the file in the clear")
            self.assertEqual(store.describe()["providers"], ["openai"])
            self.assertNotIn(FAKE_KEY, repr(store))

    def test_refuses_without_a_protector(self):
        with tempfile.TemporaryDirectory() as tmp:
            if sys.platform.startswith("win"):
                self.skipTest("Windows always has DPAPI")
            with self.assertRaises(KeyStoreError):
                ProviderKeyStore(Path(tmp), allow_plaintext=False)

    def test_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ProviderKeyStore(Path(tmp), allow_plaintext=True)
            store.save("anthropic", FAKE_KEY)
            self.assertTrue(store.delete("anthropic"))
            self.assertFalse(store.delete("anthropic"))
            self.assertEqual(store.describe()["providers"], [])

class RedactionTests(unittest.TestCase):
    def test_known_key_is_redacted_anywhere(self):
        register_secret(FAKE_KEY)
        self.assertNotIn(FAKE_KEY, redact(f"using {FAKE_KEY} now"))

    def test_patterns(self):
        for text in ("api_key=abc123def456", "Authorization: Bearer abcdef1234567890xyz",
                     "ghp_" + "a" * 24, "AIza" + "b" * 30):
            self.assertIn("[REDACTED]", redact(text), text)

class RunLogTests(unittest.TestCase):
    def test_write_then_read_back_redacted(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = RunLog(Path(tmp))
            register_secret(FAKE_KEY)
            log.append({"event": "model_call", "provider": "openai", "api_key": FAKE_KEY, "model": "gpt-x"})
            log.append({"event": "decision", "chosen": "gpt-x"})
            rows = log.read()
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["event"], "model_call")
            self.assertNotIn(FAKE_KEY, json.dumps(rows))
            self.assertIn("[REDACTED]", json.dumps(rows))
            self.assertTrue(all("ts" in r for r in rows))
            self.assertEqual(len(log.search("gpt-x")), 2)

class PermissionTests(unittest.TestCase):
    def test_default_deny_then_explicit_grant(self):
        with tempfile.TemporaryDirectory() as tmp:
            gate = PermissionGate(Path(tmp) / "grants.json")
            with self.assertRaises(PermissionDenied):
                gate.require("automation.build")
            self.assertFalse(gate.is_allowed("automation.build"))
            gate.grant("automation.build", user_words="ماشي، automatic")
            gate.require("automation.build")
            self.assertTrue(gate.is_allowed("automation.build"))
            # a grant for one scope never covers another
            with self.assertRaises(PermissionDenied):
                gate.require("automation.delete")

    def test_grant_needs_the_word(self):
        with tempfile.TemporaryDirectory() as tmp:
            gate = PermissionGate(Path(tmp) / "grants.json")
            with self.assertRaises(PermissionDenied):
                gate.grant("automation.build", user_words="ok do it")
            self.assertFalse(gate.is_allowed("automation.build"))

    def test_revoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            gate = PermissionGate(Path(tmp) / "grants.json")
            gate.grant("automation.build", user_words="automatic")
            self.assertTrue(gate.revoke("automation.build"))
            with self.assertRaises(PermissionDenied):
                gate.require("automation.build")

class ClarifyTests(unittest.TestCase):
    def test_blocks_blind_execution(self):
        gate = ClarificationGate()
        with self.assertRaises(NeedsClarification) as ctx:
            gate.require_complete("wall", {"points": [[0, 0], [5, 0]]})
        self.assertEqual(len(ctx.exception.questions), 2)  # height and thickness
        gate.require_complete("wall", {"points": [[0, 0], [5, 0]], "height": 3, "thickness": 0.2})

    def test_unknown_operation_still_asks(self):
        gate = ClarificationGate()
        self.assertEqual(len(gate.check("teleport", {})), 1)

if __name__ == "__main__":
    unittest.main()
