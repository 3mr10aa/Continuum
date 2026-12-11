"""Whether a stored key actually works, recorded from calls that really happened.

The platform's `/v1/providers` says `callable` when a row has a key, an api_base
and OpenAI-compatible chat. That is a prediction: nothing was called. This
registry is the measurement. It records the outcome of every call the provider
layer makes and of every explicit check, and it is the only source for the
`key_state` field.

States are a closed set:

    not_configured   no key stored
    stored_unverified  a key is stored and has never been exercised
    verified         the last call or check succeeded
    auth_failed      the provider said 401
    forbidden        the provider said 403 (billing, project state, region)
    rate_limited     the provider said 429
    unreachable      transport failed, or the provider said 5xx

`forbidden` is its own state on purpose: a 403 is not a bad key, and telling a
person their key is wrong when the project has no billing sends them hunting
the wrong problem. That exact misdiagnosis was observed on a live endpoint.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

STATES = ("not_configured", "stored_unverified", "key_authenticated", "verified", "auth_failed",
          "forbidden", "rate_limited", "unreachable")

# HTTP status -> state. Anything unlisted and >=400 is `forbidden` only for 403,
# everything else falls to `unreachable` so an unknown failure never reads as a
# working key.
_STATUS_STATE = {200: "verified", 401: "auth_failed", 402: "forbidden", 403: "forbidden",
                 404: "forbidden", 429: "rate_limited"}


def state_for_status(status) -> str:
    if status is None:
        return "unreachable"
    if 200 <= int(status) < 300:
        return "verified"
    if int(status) >= 500:
        return "unreachable"
    return _STATUS_STATE.get(int(status), "forbidden")


class KeyStateRegistry:
    def __init__(self, path: Path | None = None, *, clock=None):
        self.path = Path(path) if path else None
        self._clock = clock or (lambda: time.strftime("%Y-%m-%dT%H:%M:%S%z"))
        self._rows: dict[str, dict] = {}
        self._load()

    # -- writing -----------------------------------------------------------
    def record(self, provider: str, *, state: str, status=None, error_code: str = "",
               latency_ms=None, generation=None, evidence: dict | None = None) -> dict:
        if state not in STATES:
            raise ValueError(f"unknown key state {state!r}")
        if state == "verified" and not (evidence or {}).get("answered"):
            # A contract hole with no live caller is still a hole: the next caller would record a
            # working key with no call behind it. verified comes from record_call and nowhere else.
            raise ValueError("verified is recorded only from a call that came back answered")
        row = {"state": state, "last_checked_at": self._clock(), "last_status": status,
               "last_error_code": error_code or "", "latency_ms": latency_ms,
               "generation": generation}
        self._rows[provider] = row
        self._save()
        return row

    def record_check(self, provider: str, *, status=None, error_code: str = "",
                     latency_ms=None) -> dict:
        """A check proves the key authenticates. It does not prove a completion was produced.

        The two facts are different, so a check that answers records `key_authenticated` - which
        is not `callable` - and a check never downgrades a key that already has a recorded answered
        call: pressing the button that confirms a key must not be able to kill it.
        """
        try:
            numeric = int(status) if status is not None else None
        except (TypeError, ValueError):
            numeric = None
        current = self._rows.get(provider, {}).get("state")
        if numeric is not None and 200 <= numeric < 300:
            state = "verified" if current == "verified" else "key_authenticated"
        else:
            state = state_for_status(numeric) if numeric is not None else "unreachable"
            if state == "verified":
                state = "unreachable"
        return self.record(provider, state=state, status=status, error_code=error_code,
                           latency_ms=latency_ms, evidence={"answered": state == "verified"})

    def record_call(self, provider: str, *, answered: bool = False, status=None,
                    error_code: str = "", latency_ms=None, generation=None) -> dict:
        """Record the outcome of a real call. `answered` is the evidence, not the status alone.

        A status below 400 is not a completion: a redirect or a block page can carry one. Only an
        answered call may set `verified`; anything else lands on a failure state, which downgrades
        a previously verified key rather than leaving it standing.
        """
        try:
            numeric = int(status) if status is not None else None
        except (TypeError, ValueError):
            numeric = None
        if answered and numeric is not None and 200 <= numeric < 300:
            state = "verified"
        elif numeric is None or numeric < 400:
            state = "unreachable"   # nothing came back to answer with: a redirect or a block page
        else:
            state = state_for_status(numeric)
            if state == "verified":  # defensive: never reachable from an unanswered call
                state = "unreachable"
        return self.record(provider, state=state, status=status, error_code=error_code,
                           latency_ms=latency_ms, generation=generation,
                           evidence={"answered": bool(answered)})

    # -- reading -----------------------------------------------------------
    def state(self, provider: str, *, has_key: bool) -> dict:
        if not has_key:
            return {"state": "not_configured", "last_checked_at": None, "last_status": None,
                    "last_error_code": "", "latency_ms": None, "generation": None}
        row = self._rows.get(provider)
        if row is None:
            return {"state": "stored_unverified", "last_checked_at": None, "last_status": None,
                    "last_error_code": "", "latency_ms": None, "generation": None}
        return dict(row)

    def is_verified(self, provider: str) -> bool:
        return (self._rows.get(provider) or {}).get("state") == "verified"

    def all(self) -> dict:
        return {name: dict(row) for name, row in self._rows.items()}

    # -- persistence -------------------------------------------------------
    def _load(self) -> None:
        if self.path is None or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return
        if isinstance(data, dict):
            self._rows = {k: v for k, v in data.items() if isinstance(v, dict)}

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._rows, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)
