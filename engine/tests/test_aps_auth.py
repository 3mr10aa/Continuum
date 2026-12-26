from __future__ import annotations

import base64
import json
import os
import threading
import time
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from continuum_mcp.aps_auth import (
    ApsAuthBadResponse, ApsAuthClient, ApsAuthRejected, ApsAuthUnavailable,
    ApsCredentialsMissing, ApsRateLimited,
)
from continuum_mcp.server import MCPServer

ROOT = Path(__file__).resolve().parents[1]
FAKE_TOKEN = "fake-token-for-tests-only"


class FakeState:
    mode = "ok"
    expires_in = 3600
    requests = 0
    body = None
    authorization_valid = False


class FakeHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        FakeState.requests += 1
        length = int(self.headers.get("Content-Length", "0"))
        FakeState.body = self.rfile.read(length).decode("ascii")
        auth = self.headers.get("Authorization", "")
        try:
            scheme, encoded = auth.split(" ", 1)
            decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
            FakeState.authorization_valid = scheme == "Basic" and decoded == "test-client:test-secret"
        except Exception:
            FakeState.authorization_valid = False
        mode = FakeState.mode
        if mode == "hang":
            time.sleep(2.0)
            return
        if mode in ("400", "401", "429", "500"):
            code = int(mode)
            self.send_response(code)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        if mode == "malformed":
            self.wfile.write(b"{not-json")
        elif mode == "missing":
            self.wfile.write(json.dumps({"token_type": "Bearer", "expires_in": 3600}).encode())
        elif mode == "nonobject":
            self.wfile.write(json.dumps(["not", "an", "object"]).encode())
        elif mode == "invalidfields":
            self.wfile.write(json.dumps({"access_token": FAKE_TOKEN, "token_type": "NotBearer",
                                        "expires_in": 3600}).encode())
        else:
            self.wfile.write(json.dumps({"access_token": FAKE_TOKEN, "token_type": "Bearer",
                                        "expires_in": FakeState.expires_in, "scope": "data:read"}).encode())

    def log_message(self, *_args):
        pass


@contextmanager
def fake_endpoint():
    FakeState.mode = "ok"
    FakeState.expires_in = 3600
    FakeState.requests = 0
    FakeState.body = None
    FakeState.authorization_valid = False
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/token"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


class ApsAuthTests(unittest.TestCase):
    def credentials(self):
        return patch.dict(os.environ, {"APS_CLIENT_ID": "test-client", "APS_CLIENT_SECRET": "test-secret"}, clear=False)

    def test_status_without_cached_token_is_unauthenticated_and_null(self):
        status = ApsAuthClient().status()
        self.assertEqual(status, {"authenticated": False, "expires_in_seconds": None,
                                  "token_type": None, "scope": None, "source": "none"})

    def test_successful_auth_sets_safe_status_and_exact_request_shape(self):
        with fake_endpoint() as endpoint, self.credentials():
            client = ApsAuthClient(token_endpoint=endpoint)
            token = client.get_token()
            self.assertEqual(token, FAKE_TOKEN)
            status = client.status()
            self.assertTrue(status["authenticated"])
            self.assertGreaterEqual(status["expires_in_seconds"], 3500)
            self.assertLessEqual(status["expires_in_seconds"], 3600)
            self.assertEqual(status["token_type"], "Bearer")
            self.assertEqual(status["scope"], "data:read")
            self.assertEqual(status["source"], "environment")
            self.assertEqual(FakeState.body, "grant_type=client_credentials&scope=data%3Aread")
            self.assertTrue(FakeState.authorization_valid)

    def test_second_get_token_uses_cached_value_without_second_request(self):
        with fake_endpoint() as endpoint, self.credentials():
            client = ApsAuthClient(token_endpoint=endpoint)
            first = client.get_token()
            second = client.get_token()
            self.assertIs(first, second)
            self.assertEqual(FakeState.requests, 1)

    def test_expired_token_refreshes_after_safety_margin_sleep(self):
        with fake_endpoint() as endpoint, self.credentials():
            FakeState.expires_in = 2
            client = ApsAuthClient(token_endpoint=endpoint, safety_margin=1)
            client.get_token()
            time.sleep(1.1)  # Explicitly cross the 1-second safety margin.
            client.get_token()
            self.assertEqual(FakeState.requests, 2)

    def test_missing_client_id_raises_without_exposing_secret(self):
        with fake_endpoint() as endpoint, patch.dict(os.environ, {"APS_CLIENT_SECRET": "sensitive-value"}, clear=True):
            with self.assertRaises(ApsCredentialsMissing) as caught:
                ApsAuthClient(token_endpoint=endpoint).get_token()
            self.assertNotIn("sensitive-value", str(caught.exception))

    def test_missing_client_secret_raises_without_exposing_client_id(self):
        with fake_endpoint() as endpoint, patch.dict(os.environ, {"APS_CLIENT_ID": "sensitive-id"}, clear=True):
            with self.assertRaises(ApsCredentialsMissing) as caught:
                ApsAuthClient(token_endpoint=endpoint).get_token()
            self.assertNotIn("sensitive-id", str(caught.exception))

    def test_http_401_is_rejected_without_retry(self):
        with fake_endpoint() as endpoint, self.credentials():
            FakeState.mode = "401"
            with self.assertRaises(ApsAuthRejected):
                ApsAuthClient(token_endpoint=endpoint).get_token()
            self.assertEqual(FakeState.requests, 1)

    def test_http_400_is_rejected_without_retry(self):
        with fake_endpoint() as endpoint, self.credentials():
            FakeState.mode = "400"
            with self.assertRaises(ApsAuthRejected):
                ApsAuthClient(token_endpoint=endpoint).get_token()
            self.assertEqual(FakeState.requests, 1)

    def test_http_429_is_rate_limited_without_retry(self):
        with fake_endpoint() as endpoint, self.credentials():
            FakeState.mode = "429"
            with self.assertRaises(ApsRateLimited):
                ApsAuthClient(token_endpoint=endpoint).get_token()
            self.assertEqual(FakeState.requests, 1)

    def test_http_500_is_unavailable_and_does_not_cache_token(self):
        with fake_endpoint() as endpoint, self.credentials():
            FakeState.mode = "500"
            client = ApsAuthClient(token_endpoint=endpoint)
            with self.assertRaises(ApsAuthUnavailable):
                client.get_token()
            self.assertFalse(client.status()["authenticated"])
            self.assertEqual(client.status()["source"], "none")

    def test_malformed_json_raises_bad_response(self):
        with fake_endpoint() as endpoint, self.credentials():
            FakeState.mode = "malformed"
            with self.assertRaises(ApsAuthBadResponse):
                ApsAuthClient(token_endpoint=endpoint).get_token()

    def test_missing_access_token_raises_bad_response(self):
        with fake_endpoint() as endpoint, self.credentials():
            FakeState.mode = "missing"
            with self.assertRaises(ApsAuthBadResponse):
                ApsAuthClient(token_endpoint=endpoint).get_token()

    def test_non_object_json_raises_bad_response(self):
        with fake_endpoint() as endpoint, self.credentials():
            FakeState.mode = "nonobject"
            with self.assertRaises(ApsAuthBadResponse):
                ApsAuthClient(token_endpoint=endpoint).get_token()

    def test_invalid_token_field_type_raises_bad_response(self):
        with fake_endpoint() as endpoint, self.credentials():
            FakeState.mode = "invalidfields"
            with self.assertRaises(ApsAuthBadResponse):
                ApsAuthClient(token_endpoint=endpoint).get_token()

    def test_hanging_endpoint_times_out_with_one_second_test_override(self):
        with fake_endpoint() as endpoint, self.credentials():
            FakeState.mode = "hang"
            client = ApsAuthClient(token_endpoint=endpoint, timeout=1)
            started = time.monotonic()
            with self.assertRaises(ApsAuthUnavailable):
                client.get_token()
            # An upper bound on a deadline, not a speed measurement: the client was given a
            # one-second timeout, and this says it gave up inside 1.8s rather than hanging on a
            # server that never answers. If it ever fails on a run, the question is whether the
            # code gave up or the machine was slow - widening 1.8 is the wrong first move.
            self.assertLess(time.monotonic() - started, 1.8)

    def test_unreachable_endpoint_maps_to_network_unavailable(self):
        with self.credentials():
            client = ApsAuthClient(token_endpoint="http://127.0.0.1:1/token", timeout=0.5)
            with self.assertRaises(ApsAuthUnavailable):
                client.get_token()

    def test_concurrent_callers_share_one_refresh(self):
        with fake_endpoint() as endpoint, self.credentials():
            client = ApsAuthClient(token_endpoint=endpoint)
            results = []
            errors = []
            def worker():
                try:
                    results.append(client.get_token())
                except Exception as exc:
                    errors.append(exc)
            threads = [threading.Thread(target=worker) for _ in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=3)
            self.assertEqual(errors, [])
            self.assertEqual(len(results), 8)
            self.assertEqual(len(set(results)), 1)
            self.assertEqual(FakeState.requests, 1)

    def test_status_tool_rejects_unexpected_argument_with_minus_32602(self):
        server = MCPServer()
        server.initialize_received = True
        server.initialized = True
        response = server.handle({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                  "params": {"name": "aps_auth_status", "arguments": {"unexpected": True}}})
        self.assertEqual(response["error"]["code"], -32602)
        self.assertIn("unexpected", response["error"]["message"])

    def test_status_tool_omits_token_value(self):
        class Stub:
            def status(self):
                return {"authenticated": True, "expires_in_seconds": 3599,
                        "token_type": "Bearer", "scope": "data:read", "source": "environment"}
        server = MCPServer(auth_client=Stub())
        server.initialized = True
        result = server.handle({"jsonrpc": "2.0", "id": 10, "method": "tools/call",
                                "params": {"name": "aps_auth_status", "arguments": {}}})["result"]
        text = result["content"][0]["text"]
        self.assertNotIn(FAKE_TOKEN, text)
        self.assertNotIn("access_token", text)

    def test_status_tool_is_listed_with_empty_schema_and_discoverable(self):
        server = MCPServer()
        server.initialized = True
        listed = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        tool = next(item for item in listed if item["name"] == "aps_auth_status")
        self.assertEqual(tool["inputSchema"], {"type": "object", "properties": {}, "additionalProperties": False})
        found = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                               "params": {"name": "discover", "arguments": {"query": "aps_auth_status"}}})
        discovered = json.loads(found["result"]["content"][0]["text"])
        self.assertEqual(discovered["tools"][0]["name"], "aps_auth_status")

    def test_security_scan_finds_no_embedded_credentials_or_nonfake_token_values(self):
        import re
        credential_assignment = re.compile(r"APS_CLIENT_(?:ID|SECRET)\s*=\s*['\"]([^'\"]+)['\"]")
        token_assignment = re.compile(r"[\"']access_token[\"']\s*:\s*[\"']([^\"']+)[\"']")
        for path in ROOT.rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            content = path.read_text(encoding="utf-8", errors="ignore")
            for match in credential_assignment.finditer(content):
                self.fail(f"embedded credential assignment in {path.name}")
            for match in token_assignment.finditer(content):
                self.assertEqual(match.group(1), FAKE_TOKEN, f"unexpected embedded token in {path.name}")
            self.assertNotRegex(content, r"(?i)Bearer\s+eyJ[A-Za-z0-9_-]{20,}")



if __name__ == "__main__":
    unittest.main(verbosity=2)
