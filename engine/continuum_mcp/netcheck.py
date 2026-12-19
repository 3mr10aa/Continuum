"""Whether this machine has a network, asked once and remembered for a moment.

The engine used to discover that a machine was offline by trying a provider and waiting for it
to fail - which is how a question with no network became a long wait and then
`ConnectError: [Errno 11001] getaddrinfo failed` printed in the conversation. Offline is a fact
that can be established first, in about a second, and it decides the route: no provider is
tried, nothing is downloaded, and the local model is the first move rather than the fallback.

The answer is cached for half a minute: a question that arrives while the last check is still
fresh does not pay for another. A cached "offline" is a hint, not a verdict - the local route is
still asked whether it can answer, and its own state is what the person is told.
"""
from __future__ import annotations

import socket
import time

PROBE = ("1.1.1.1", 443)
CACHE_SECONDS = 30.0
_cache: dict[str, float] = {"at": 0.0, "online": 1.0}


def online(timeout: float = 1.0, *, probe: tuple[str, int] = PROBE,
           cache_seconds: float = CACHE_SECONDS) -> bool:
    """True when a TCP connection to the probe succeeds. Never raises."""
    now = time.monotonic()
    if _cache["at"] and now - _cache["at"] < cache_seconds:
        return bool(_cache["online"])
    try:
        with socket.create_connection(probe, timeout=timeout):
            answer = True
    except OSError:
        answer = False
    _cache["at"], _cache["online"] = now, 1.0 if answer else 0.0
    return answer


def forget() -> None:
    """Drop the cached answer. A test, or a person who has just plugged the cable back in."""
    _cache["at"] = 0.0
