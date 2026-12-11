"""Internal APS two-legged OAuth client. Credentials are read at call time.

The production endpoint, request timeout, scope, and 60-second refresh margin are
intentional fixed defaults. Tests may override endpoint/timeout/margin explicitly.
"""
from __future__ import annotations

import base64
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

TOKEN_ENDPOINT = "https://developer.api.autodesk.com/authentication/v2/token"
REQUEST_TIMEOUT_SECONDS = 10
TOKEN_SCOPE = "data:read"
EXPIRY_SAFETY_MARGIN_SECONDS = 60


class ApsAuthError(Exception):
    """Base class for safe-to-display APS authentication failures."""


class ApsCredentialsMissing(ApsAuthError):
    """One or both required environment variables are missing."""


class ApsAuthRejected(ApsAuthError):
    """APS rejected the client credentials or requested scope."""


class ApsRateLimited(ApsAuthError):
    """APS returned HTTP 429; this step deliberately does not retry."""


class ApsAuthUnavailable(ApsAuthError):
    """The endpoint could not be reached or returned a server failure."""


class ApsAuthBadResponse(ApsAuthError):
    """The endpoint response was not valid token JSON."""


@dataclass(frozen=True, repr=False)
class _TokenState:
    value: str
    token_type: str
    scope: str
    expires_at: float


class ApsAuthClient:
    def __init__(self, *, token_endpoint: str = TOKEN_ENDPOINT,
                 timeout: float = REQUEST_TIMEOUT_SECONDS,
                 safety_margin: float = EXPIRY_SAFETY_MARGIN_SECONDS) -> None:
        # Endpoint overrides are explicit constructor arguments, never environment-driven.
        self._token_endpoint = token_endpoint
        self._timeout = timeout
        self._safety_margin = safety_margin
        self._lock = threading.Lock()
        self._token: _TokenState | None = None

    def _request_token(self) -> _TokenState:
        client_id = os.environ.get("APS_CLIENT_ID")
        client_secret = os.environ.get("APS_CLIENT_SECRET")
        if not client_id or not client_secret:
            raise ApsCredentialsMissing(
                "APS credentials missing: set APS_CLIENT_ID and APS_CLIENT_SECRET in the environment"
            )

        credentials = base64.b64encode((client_id + ":" + client_secret).encode("utf-8")).decode("ascii")
        body = urllib.parse.urlencode({"grant_type": "client_credentials", "scope": TOKEN_SCOPE}).encode("ascii")
        request = urllib.request.Request(
            self._token_endpoint,
            data=body,
            headers={"Authorization": "Basic " + credentials,
                     "Content-Type": "application/x-www-form-urlencoded",
                     "Accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                status = response.status
                raw = response.read()
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 401):
                raise ApsAuthRejected(f"APS authentication rejected (HTTP {exc.code})") from None
            if exc.code == 429:
                raise ApsRateLimited("APS authentication rate limited (HTTP 429); no retry attempted") from None
            raise ApsAuthUnavailable(f"APS authentication service unavailable (HTTP {exc.code})") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            # Do not include exception text: some transports can echo request details.
            if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, (TimeoutError, OSError)):
                raise ApsAuthUnavailable("APS authentication request timed out or network connection failed") from None
            raise ApsAuthUnavailable("APS authentication network request failed or timed out") from None

        try:
            payload: Any = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApsAuthBadResponse("APS authentication returned malformed JSON") from None
        if not isinstance(payload, dict):
            raise ApsAuthBadResponse("APS authentication returned an invalid response object")
        token = payload.get("access_token")
        token_type = payload.get("token_type")
        expires_in = payload.get("expires_in")
        scope = payload.get("scope", TOKEN_SCOPE)
        if (not isinstance(token, str) or not token or not isinstance(token_type, str)
                or token_type != "Bearer" or not isinstance(expires_in, int) or isinstance(expires_in, bool)
                or expires_in <= 0 or not isinstance(scope, str) or not scope):
            raise ApsAuthBadResponse("APS authentication response is missing or has invalid token fields")
        return _TokenState(token, token_type, scope, time.time() + expires_in)

    def get_token(self) -> str:
        """Return an internal token value; never expose this through an MCP tool."""
        with self._lock:
            now = time.time()
            if self._token is not None and self._token.expires_at - now > self._safety_margin:
                return self._token.value
            self._token = self._request_token()
            return self._token.value

    def status(self) -> dict[str, Any]:
        """Return safe cache metadata only; this method never initiates authentication."""
        with self._lock:
            if self._token is None:
                return {"authenticated": False, "expires_in_seconds": None,
                        "token_type": None, "scope": None, "source": "none"}
            remaining = max(0, int(self._token.expires_at - time.time()))
            return {"authenticated": remaining > self._safety_margin,
                    "expires_in_seconds": remaining,
                    "token_type": self._token.token_type,
                    "scope": self._token.scope,
                    "source": "environment"}
