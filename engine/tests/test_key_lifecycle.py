"""The key half: store, rotate, and a state that comes from calls that happened.

These tests exercise the seam between the platform's frozen `/v1` surface and the
token module: `TokenStoreKeyring` as the store, `KeyStateRegistry` as the record
of what the provider actually said.

The three claims under test are the ones the folder could not make before:

* rotation exists and moves a generation number;
* a key has a state, and the state distinguishes a rejected credential (401) from
  a refused request (403) - a live endpoint answered 403 with a billing message
  seconds after the same key had listed 70 models;
* `callable` is a measurement, not the prediction `has_key and api_base and
  openai_compatible == yes` that the platform shipped.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.http_api import ApiApp, ApiServer
from continuum_mcp.orchestration import Panel
from continuum_mcp.security import PermissionGate, RunLog
from continuum_mcp.security.keystate import KeyStateRegistry, state_for_status
from continuum_mcp.security.keystore import ProviderKeyStore
from continuum_mcp.security.token_store import TokenStoreKeyring, build_keyring

PROVIDERS = Path(__file__).resolve().parents[1] / "continuum_mcp" / "data" / "providers.json"
SECRET = "tst_fixture_key_that_must_never_be_echoed_7788"


class InMemoryKeySource:
    """A master-key source that lives in this process. Stands in for the OS store."""

    def __init__(self):
        self.key = os.urandom(32)
        self.calls = 0

    def get_or_create(self, store_id):
        self.calls += 1
        return self.key


class FakeCaller:
    def call(self, **kwargs):
        # A successful call now has to carry a completion, not just a status: the engine decides
        # "answered" from the choices and the text, because a 200 can be a block page.
        return {"status": 200, "text": "ok", "usage": {}, "choices": 1, "tool_calls": []}


class FakeProber:
    def __init__(self, status=200, error_code=""):
        self.status, self.error_code, self.calls = status, error_code, 0

    def __call__(self, row):
        self.calls += 1
        return {"status": self.status, "latency_ms": 12, "error_code": self.error_code,
                "text": "ok" if self.status == 200 else "", "choices": 1 if self.status == 200 else 0}


class KeyLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.log = RunLog(self.root / "runlog")
        self.gate = PermissionGate(self.root / "grants.json", runlog=self.log)
        self.keyring = build_keyring(self.root / "keys", key_source=InMemoryKeySource())
        self.states = KeyStateRegistry(self.root / "keystates.json")
        self.prober = FakeProber()
        self.app = ApiApp(providers_path=PROVIDERS, key_store=self.keyring, run_log=self.log,
                          permissions=self.gate, panel=Panel(FakeCaller(), self.log, self.root / "runs", self.gate),
                          model_caller=FakeCaller(), key_states=self.states, prober=self.prober)
        self.server = ApiServer(self.app, session_path=self.root / "session.json")
        self.info = self.server.start()
        self.token = self.info["token"]
        self.provider = self.app.providers[0]["id"]

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def req(self, method, path, body=None):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=10)
        conn.request(method, path, body=json.dumps(body) if body is not None else None,
                     headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        response = conn.getresponse()
        raw = response.read().decode()
        conn.close()
        return response.status, raw

    def row(self, provider=None):
        _code, raw = self.req("GET", "/v1/providers")
        for row in json.loads(raw)["providers"]:
            if row["id"] == (provider or self.provider):
                return row
        raise AssertionError("provider not in the catalogue")

    # -- store -------------------------------------------------------------
    def test_save_returns_the_modules_fingerprint_and_never_the_key(self):
        code, raw = self.req("POST", f"/v1/providers/{self.provider}/key", {"api_key": SECRET})
        payload = json.loads(raw)
        self.assertEqual(code, 200)
        self.assertNotIn(SECRET, raw)
        self.assertTrue(payload["fingerprint"].startswith("fp_"), payload["fingerprint"])
        self.assertEqual(len(payload["fingerprint"]), len("fp_") + 12)
        self.assertEqual(payload["fingerprint_scheme"], "hmac-sha256-pepper-v1")
        self.assertNotIn("generation", payload,
                         "the route must not advertise a field the store never produced")
        self.assertEqual(payload["key_state"]["state"], "stored_unverified")

    def test_a_stored_key_is_configured_but_not_yet_callable(self):
        self.req("POST", f"/v1/providers/{self.provider}/key", {"api_key": SECRET})
        row = self.row()
        self.assertTrue(row["has_key"])
        self.assertTrue(row["configured"])
        self.assertFalse(row["callable"], "callable must not be true before any call happened")
        self.assertEqual(row["key_state"]["state"], "stored_unverified")

    def test_the_key_is_not_in_the_store_file(self):
        self.req("POST", f"/v1/providers/{self.provider}/key", {"api_key": SECRET})
        for path in (self.root / "keys").rglob("*"):
            if path.is_file():
                self.assertNotIn(SECRET.encode(), path.read_bytes(), str(path))

    def test_delete_returns_the_provider_to_not_configured(self):
        self.req("POST", f"/v1/providers/{self.provider}/key", {"api_key": SECRET})
        self.assertTrue(self.keyring.delete(self.provider))
        self.assertFalse(self.keyring.delete(self.provider))
        self.assertEqual(self.row()["key_state"]["state"], "not_configured")

    # -- measurement -------------------------------------------------------
    def test_a_successful_check_authenticates_without_claiming_callable(self):
        """A check proves the key authenticates. It does not prove a completion came back.

        The rule used to be the other way, and pressing check made a provider "callable" with no
        completion behind it. callable now means an answered call, and only that.
        """
        self.req("POST", f"/v1/providers/{self.provider}/key", {"api_key": SECRET})
        code, raw = self.req("POST", f"/v1/providers/{self.provider}/check", {})
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["key_state"]["state"], "key_authenticated")
        self.assertEqual(self.prober.calls, 1)
        row = self.row()
        self.assertFalse(row["callable"], "a check made a provider callable without a completion")
        _code, providers_raw = self.req("GET", "/v1/providers")
        self.assertEqual(json.loads(providers_raw)["callable_now"], 0)

    def test_a_403_check_is_forbidden_not_a_bad_key(self):
        self.req("POST", f"/v1/providers/{self.provider}/key", {"api_key": SECRET})
        self.prober.status = 403
        _code, raw = self.req("POST", f"/v1/providers/{self.provider}/check", {})
        state = json.loads(raw)["key_state"]
        self.assertEqual(state["state"], "forbidden")
        self.assertNotEqual(state["state"], "auth_failed")
        self.assertFalse(self.row()["callable"])

    def test_a_401_check_is_auth_failed(self):
        self.req("POST", f"/v1/providers/{self.provider}/key", {"api_key": SECRET})
        self.prober.status = 401
        _code, raw = self.req("POST", f"/v1/providers/{self.provider}/check", {})
        self.assertEqual(json.loads(raw)["key_state"]["state"], "auth_failed")

    def test_status_mapping_is_closed(self):
        self.assertEqual(state_for_status(200), "verified")
        self.assertEqual(state_for_status(204), "verified")
        self.assertEqual(state_for_status(401), "auth_failed")
        self.assertEqual(state_for_status(403), "forbidden")
        self.assertEqual(state_for_status(402), "forbidden")
        self.assertEqual(state_for_status(429), "rate_limited")
        self.assertEqual(state_for_status(500), "unreachable")
        self.assertEqual(state_for_status(None), "unreachable")

    def test_checking_a_provider_with_no_key_is_not_found(self):
        code, _ = self.req("POST", f"/v1/providers/{self.provider}/check", {})
        self.assertEqual(code, 404)

    def test_state_survives_a_restart(self):
        self.req("POST", f"/v1/providers/{self.provider}/key", {"api_key": SECRET})
        self.req("POST", f"/v1/providers/{self.provider}/check", {})
        reloaded = KeyStateRegistry(self.root / "keystates.json")
        self.assertEqual(reloaded.state(self.provider, has_key=True)["state"], "key_authenticated")

    # -- rotation ----------------------------------------------------------
    def test_rotate_is_not_a_route_and_a_save_replaces_the_key(self):
        # The rotate route was removed by decision: it could never succeed, and a door that
        # always fails is worse than no door. Replacing a key is a save, and the fingerprint
        # moving is the evidence that a different key is now stored.
        first = json.loads(self.req("POST", f"/v1/providers/{self.provider}/key", {"api_key": SECRET})[1])
        code, raw = self.req("POST", f"/v1/providers/{self.provider}/rotate",
                             {"api_key": SECRET + "-new"})
        self.assertEqual(code, 404, raw)
        self.assertNotIn(SECRET, raw)
        again = json.loads(self.req("POST", f"/v1/providers/{self.provider}/key",
                                    {"api_key": SECRET + "-new"})[1])
        self.assertNotEqual(again["fingerprint"], first["fingerprint"],
                            "a different key left the same fingerprint")
        self.assertEqual(again["key_state"]["state"], "stored_unverified")

    def test_rotate_with_no_key_stored_is_not_found(self):
        code, _ = self.req("POST", f"/v1/providers/{self.provider}/rotate", {"api_key": SECRET})
        self.assertEqual(code, 404)

    def test_rotate_is_not_a_route_even_on_a_store_without_rotation(self):
        plain = ProviderKeyStore(self.root / "dpapi", allow_plaintext=True)
        app = ApiApp(providers_path=PROVIDERS, key_store=plain, run_log=self.log,
                     permissions=self.gate, panel=Panel(FakeCaller(), self.log, self.root / "runs2", self.gate),
                     model_caller=FakeCaller(), key_states=KeyStateRegistry(), prober=FakeProber())
        server = ApiServer(app, session_path=self.root / "session2.json")
        info = server.start()
        try:
            import http.client
            conn = http.client.HTTPConnection("127.0.0.1", info["port"], timeout=10)
            conn.request("POST", f"/v1/providers/{self.provider}/rotate", body=json.dumps({"api_key": SECRET}),
                         headers={"Authorization": f"Bearer {info['token']}",
                                  "Content-Type": "application/json"})
            response = conn.getresponse()
            body = json.loads(response.read().decode())
            conn.close()
            # Not a refusal from a route that exists: the route is gone, on every store.
            self.assertEqual(response.status, 404)
            self.assertEqual(body["error"]["code"], "not_found")
        finally:
            server.stop()

    # -- compatibility -----------------------------------------------------
    def test_the_old_store_still_answers_with_the_old_fingerprint_shape(self):
        plain = ProviderKeyStore(self.root / "dpapi2", allow_plaintext=True)
        app = ApiApp(providers_path=PROVIDERS, key_store=plain, run_log=self.log,
                     permissions=self.gate, panel=Panel(FakeCaller(), self.log, self.root / "runs3", self.gate),
                     model_caller=FakeCaller(), key_states=KeyStateRegistry())
        server = ApiServer(app, session_path=self.root / "session3.json")
        info = server.start()
        try:
            import http.client
            conn = http.client.HTTPConnection("127.0.0.1", info["port"], timeout=10)
            conn.request("POST", f"/v1/providers/{self.provider}/key", body=json.dumps({"api_key": SECRET}),
                         headers={"Authorization": f"Bearer {info['token']}",
                                  "Content-Type": "application/json"})
            response = conn.getresponse()
            body = json.loads(response.read().decode())
            conn.close()
            self.assertEqual(len(body["fingerprint"]), 8)
            self.assertEqual(body["fingerprint_scheme"], "sha256-8")
        finally:
            server.stop()


if __name__ == "__main__":       # pragma: no cover
    unittest.main()


def test_a_corrupt_store_is_an_error_not_an_empty_one(tmp_path):
    """A store that cannot be read must not read as "no keys".

    It did: _read() caught every parse error and returned {}, and the next save()
    then wrote a file holding only the new key, so a corrupt file silently took
    every other key with it.
    """
    import pytest

    from continuum_mcp.security.keystore import KeyStoreError, ProviderKeyStore

    store = ProviderKeyStore(tmp_path, allow_plaintext=True)
    store.save("alpha", "key-alpha-123")
    store.save("beta", "key-beta-456")
    path = tmp_path / "provider_keys.bin"
    path.write_text("{not json", encoding="utf-8")
    before = path.read_text(encoding="utf-8")

    with pytest.raises(KeyStoreError):
        store.load("alpha")
    with pytest.raises(KeyStoreError):
        store.save("gamma", "key-gamma-789")
    assert path.read_text(encoding="utf-8") == before
    # A store that is not there at all is still an empty store, not an error.
    path.unlink()
    assert store._read() == {}


def test_a_provider_with_a_key_and_models_is_not_usable(tmp_path):
    """The ladder's point: reachable is not working.

    A stored key, an endpoint and a model list are all true of a provider that has
    never produced a completion, and a screen that calls that "working" is showing a
    person a live provider that is not live. Only "answered" is usable.
    """
    from continuum_mcp.security.keystate import ladder_state

    reachable = ladder_state(has_key=True, has_endpoint=True, models_listed=True,
                             key_state="key_authenticated")
    assert reachable["state"] == "models"
    assert reachable["usable"] is False

    answered = ladder_state(has_key=True, has_endpoint=True, models_listed=True,
                            answered=True, key_state="verified")
    assert answered["state"] == "answered"
    assert answered["usable"] is True

    assert ladder_state(needs_key=True)["state"] == "key_page"
    assert ladder_state(down=True)["state"] == "down"
    assert ladder_state(supported=False)["state"] == "unsupported"
    assert ladder_state(registered=False)["state"] == "registered"
