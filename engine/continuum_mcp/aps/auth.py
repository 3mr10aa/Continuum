"""Async APS two-legged OAuth client with safe token caching and transient retries."""
from __future__ import annotations
import asyncio, base64, time
from dataclasses import dataclass, field
from typing import Any
import httpx
from ..exceptions import APSAuthError, APSConfigurationError, APSUpstreamError

TOKEN_URL = "https://developer.api.autodesk.com/authentication/v2/token"

@dataclass(frozen=True, repr=False)
class _Token:
    value: str = field(repr=False)
    expires_at: float
    scope: str
    token_type: str = "Bearer"

class AsyncAPSAuthClient:
    def __init__(self, client_id: str | None, client_secret: str | None, *,
                 http_client: httpx.AsyncClient | None = None, token_url: str = TOKEN_URL,
                 timeout: float = 10, safety_margin: int = 60, retries: int = 2):
        self.client_id, self.client_secret = client_id, client_secret
        self._http = http_client or httpx.AsyncClient(timeout=timeout)
        self._owns_http = http_client is None
        self._token_url, self._timeout = token_url, timeout
        self._safety_margin, self._retries = safety_margin, retries
        self._lock = asyncio.Lock()
        self._token: _Token | None = None

    async def get_token(self) -> str:
        token = self._token
        if token and token.expires_at - time.time() > self._safety_margin: return token.value
        async with self._lock:
            token = self._token
            if token and token.expires_at - time.time() > self._safety_margin: return token.value
            self._token = await self._request_token()
            return self._token.value

    async def _request_token(self) -> _Token:
        if not self.client_id or not self.client_secret:
            raise APSConfigurationError("Set APS_CLIENT_ID and APS_CLIENT_SECRET in the environment.")
        basic = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode("ascii")
        headers = {"Authorization": f"Basic {basic}", "Accept": "application/json"}
        data = {"grant_type": "client_credentials", "scope": "data:read"}
        for attempt in range(self._retries + 1):
            try:
                response = await self._http.post(self._token_url, headers=headers, data=data, timeout=self._timeout)
            except httpx.HTTPError:
                if attempt < self._retries:
                    await asyncio.sleep(min(0.25 * (2 ** attempt), 2))
                    continue
                raise APSUpstreamError("APS authentication network request failed or timed out.") from None
            if response.status_code in (400, 401):
                raise APSAuthError(f"APS authentication rejected (HTTP {response.status_code}).")
            if response.status_code == 429 or response.status_code >= 500:
                if attempt < self._retries:
                    retry_after = response.headers.get("Retry-After", "")
                    try: delay = min(max(float(retry_after), 0), 5) if retry_after else min(0.25 * 2**attempt, 2)
                    except ValueError: delay = min(0.25 * 2**attempt, 2)
                    await asyncio.sleep(delay)
                    continue
                raise APSUpstreamError(f"APS authentication temporarily unavailable (HTTP {response.status_code}).")
            if response.status_code >= 400:
                raise APSAuthError(f"APS authentication failed (HTTP {response.status_code}).")
            try: payload: Any = response.json()
            except ValueError: raise APSUpstreamError("APS returned malformed token JSON.") from None
            token, expires, scope = payload.get("access_token"), payload.get("expires_in"), payload.get("scope", "data:read")
            if not isinstance(token, str) or not token or not isinstance(expires, int) or isinstance(expires, bool) or expires <= 0 or not isinstance(scope, str):
                raise APSUpstreamError("APS returned an invalid token response.")
            return _Token(token, time.time() + expires, scope)
        raise APSUpstreamError("APS authentication failed after retry budget.")

    def status(self) -> dict[str, Any]:
        token = self._token
        remaining = max(0, int(token.expires_at - time.time())) if token else None
        return {"authenticated": bool(token and remaining and remaining > self._safety_margin),
                "expires_in_seconds": remaining, "token_type": token.token_type if token else None,
                "scope": token.scope if token else None, "source": "environment" if token else "none"}

    async def aclose(self) -> None:
        if self._owns_http: await self._http.aclose()
