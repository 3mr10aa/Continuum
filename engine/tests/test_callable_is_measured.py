"""`callable` may only ever mean: a call really happened.

The catalogue's row count is not the claim; this is. The rule was broken once already, by a line
that set callable true because a key was "verified", sitting under a comment saying callable means
an answered call. This test exists so the next person who reaches for that line fails here first.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.http_api import ApiApp


def provider(pid="p", **over):
    row = {"id": pid, "name": pid, "homepage": "", "key_url": "", "api_base": "https://example.invalid/v1",
           "state": "verified", "openai_compatible": "yes", "docs": "", "category": "x"}
    row.update(over)
    return row


class FakeKeyStore:
    def __init__(self, stored=()):
        self.stored = list(stored)

    def describe(self):
        return {"protection": "plaintext-fallback", "providers": list(self.stored),
                "fingerprint_scheme": "sha256-8"}

    def save(self, provider, key):  # pragma: no cover - not used here
        raise NotImplementedError


class FakeRunLog:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def read(self, limit=50):
        return self.rows[:limit]

    def answered_providers(self):
        """The same question the real log answers, asked of these rows.

        `provider_rows()` reads this instead of the rows themselves, so a fake without it is a
        fake of the old interface - which is how six tests here stopped exercising the rule.
        """
        return {row.get("provider") for row in self.rows
                if row.get("event") == "model_call" and row.get("answered") is True}


class FakeCollector:
    def record(self, *_a, **_k):
        return None


class CallableIsMeasuredTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def build(self, providers, stored=(), run_log_rows=()):
        path = Path(self.temp.name) / "providers.json"
        path.write_text(json.dumps({"verified_key_link": providers}), encoding="utf-8")
        return ApiApp(providers_path=path, key_store=FakeKeyStore(stored),
                      run_log=FakeRunLog(run_log_rows), permissions=None, panel=None,
                      model_caller=None, key_states=_Registry(), collector=FakeCollector())

    def row(self, app, provider_id="p"):
        """This test's own provider, by id.

        `provider_rows()[0]` was the first row of the *shipped* catalogue: load_providers()
        layers the person's file over the 446 shipped rows by design, so index 0 was never
        this test's provider.
        """
        return next(row for row in app.provider_rows() if row["id"] == provider_id)

    def test_a_stored_key_alone_is_not_callable(self):
        app = self.build([provider()], stored=["p"])
        row = self.row(app)
        self.assertTrue(row["has_key"])
        self.assertEqual(row["key_state"]["state"], "stored_unverified")
        self.assertFalse(row["callable"], "a stored key was read as a provider that answered")

    def test_an_openai_compatible_flag_alone_is_not_callable(self):
        app = self.build([provider(openai_compatible="yes")])
        self.assertFalse(self.row(app)["callable"])

    def test_a_recorded_successful_call_is_callable(self):
        app = self.build([provider()], stored=["p"],
                         run_log_rows=[{"event": "model_call", "provider": "p", "status": 200,
                                        "answered": True}])
        self.assertTrue(self.row(app)["callable"])

    def test_a_verified_key_state_is_callable_because_it_came_from_a_call(self):
        app = self.build([provider(openai_compatible="unknown")], stored=["p"])
        app.key_states.record_call("p", answered=True, status=200)
        self.assertTrue(self.row(app)["callable"],
                        "a provider that answered a real call was reported not callable")

    def test_a_failed_call_is_not_callable(self):
        app = self.build([provider()], stored=["p"],
                         run_log_rows=[{"event": "model_call", "provider": "p", "status": 401,
                                        "answered": False}])
        self.assertFalse(self.row(app)["callable"])

    def test_no_path_from_configuration_makes_a_provider_callable(self):
        """If someone ever adds a state that means "trusted" without a call, this fails."""
        app = self.build([provider()], stored=["p"])
        app.key_states.record("p", state="stored_unverified")
        self.assertFalse(self.row(app)["callable"])
        self.assertEqual(self.row(app)["key_state"]["state"], "stored_unverified")


class _Registry:
    """The real registry, on a temporary file, so no state leaks between tests."""

    def __init__(self):
        from continuum_mcp.security.keystate import KeyStateRegistry
        self._temp = tempfile.TemporaryDirectory()
        self._registry = KeyStateRegistry(Path(self._temp.name) / "keystate.json")

    def __getattr__(self, name):
        return getattr(self._registry, name)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
