#!/usr/bin/env python3
"""OWNER-RUN ONLY: verify APS two-legged auth using owner-provided environment vars.

This script is intentionally not run by the project build or test suite. It never
prints, previews, logs, or returns the access token.
"""
from __future__ import annotations

import asyncio
import os
import sys

from continuum_mcp.aps.auth import AsyncAPSAuthClient
from continuum_mcp.exceptions import APSAuthError


async def _check() -> int:
    client_id = os.environ.get("APS_CLIENT_ID")
    client_secret = os.environ.get("APS_CLIENT_SECRET")
    if not client_id or not client_secret:
        print("ERROR: APS_CLIENT_ID and APS_CLIENT_SECRET must be set in this environment.", file=sys.stderr)
        return 2
    client = AsyncAPSAuthClient(client_id, client_secret)
    try:
        await client.get_token()
        status = client.status()
        print("APS authentication: successful")
        print(f"Token type: {status['token_type']}")
        print(f"Scope: {status['scope']}")
        print(f"Expires in: {status['expires_in_seconds']} seconds")
        print("Token value: [REDACTED]")
        return 0
    except APSAuthError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        await client.aclose()


def main() -> int:
    return asyncio.run(_check())


if __name__ == "__main__":
    raise SystemExit(main())
