"""Token store: add, list, get, delete, rotate.

The whole document is one JSON blob held by the backend; every mutation takes
the lock, writes a fresh copy, and only then adopts it.  A secret enters this
module once and is never handed back out of a public function: the UI sees a
label and a fingerprint.
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time
from dataclasses import dataclass, field

from .errors import ConflictError, NotFoundError, StorageError, ValidationError

_LOG = logging.getLogger("continuum_tokens.store")

STATE_VERSION = 1
MAX_LABEL_LEN = 64
MIN_SECRET_LEN = 8
MAX_SECRET_LEN = 8192
_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._:/-]{0,63}$")


def _utc_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


@dataclass(frozen=True)
class TokenRecord:
    """What the UI is allowed to see about a token. No value, ever."""

    id: str
    label: str
    fingerprint: str
    created_at: str
    rotated_at: "str | None" = None
    generation: int = 1
    metadata: dict = field(default_factory=dict)

    def to_ui(self):
        return {
            "id": self.id,
            "label": self.label,
            "fingerprint": self.fingerprint,
            "created_at": self.created_at,
            "rotated_at": self.rotated_at,
            "generation": self.generation,
            "metadata": copy.deepcopy(self.metadata),
        }


def _check_label(label):
    if not isinstance(label, str):
        raise ValidationError("label must be a string")
    if not _LABEL_RE.match(label) or label != label.strip() or len(label) > MAX_LABEL_LEN:
        raise ValidationError(
            "label must be 1-%d characters, start with a letter or digit, and contain only "
            "letters, digits, space and . _ : / -" % MAX_LABEL_LEN,
            details={"label_length": len(label)})


def _check_secret(secret):
    if not isinstance(secret, str):
        raise ValidationError("secret must be a string")
    if secret != secret.strip():
        raise ValidationError("secret must not start or end with whitespace")
    if len(secret) < MIN_SECRET_LEN:
        raise ValidationError("secret must be at least %d characters" % MIN_SECRET_LEN,
                              details={"length": len(secret)})
    if len(secret) > MAX_SECRET_LEN:
        raise ValidationError("secret must be at most %d characters" % MAX_SECRET_LEN,
                              details={"length": len(secret)})


def _check_metadata(metadata):
    if metadata is None:
        return
    if not isinstance(metadata, dict):
        raise ValidationError("metadata must be a dict")
    for key in metadata:
        if not isinstance(key, str) or not key:
            raise ValidationError("metadata keys must be non-empty strings")
    try:
        json.dumps(metadata)
    except (TypeError, ValueError):
        raise ValidationError("metadata must be JSON-serialisable") from None


def _fingerprint(pepper, secret):
    digest = hmac.new(pepper.encode("utf-8"), secret.encode("utf-8"), hashlib.sha256).hexdigest()
    return "fp_" + digest[:12]


def _record(entry):
    return TokenRecord(
        id=entry["id"],
        label=entry["label"],
        fingerprint=entry["fingerprint"],
        created_at=entry["created_at"],
        rotated_at=entry["rotated_at"],
        generation=entry["generation"],
        metadata=copy.deepcopy(entry["metadata"]),
    )


def _dump(state):
    return json.dumps(state, sort_keys=True, separators=(",", ":")).encode("utf-8")


class TokenStore:
    """Add, list, get, delete and rotate provider keys."""

    def __init__(self, backend, *, clock=None):
        if not (hasattr(backend, "read") and hasattr(backend, "write")):
            raise ValidationError("backend must provide read() and write()")
        self._backend = backend
        self._clock = clock or _utc_now
        self._lock = threading.RLock()
        self._state = None

    # -- state -------------------------------------------------------------
    def _load(self):
        if self._state is not None:
            return self._state
        raw = self._backend.read()
        if raw is None:
            state = {"version": STATE_VERSION,
                     "pepper": secrets.token_hex(16),
                     "tokens": {}}
            self._backend.write(_dump(state))
            self._state = state
            _LOG.debug("token store initialised with an empty document")
            return state
        try:
            state = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise StorageError("token store document is not valid JSON",
                               details={"reason": type(exc).__name__}) from None
        if (not isinstance(state, dict)
                or state.get("version") != STATE_VERSION
                or not isinstance(state.get("tokens"), dict)
                or not isinstance(state.get("pepper"), str)):
            raise StorageError("token store document has an unsupported shape or version",
                               details={"expected_version": STATE_VERSION})
        self._state = state
        return state

    def _save(self, state):
        self._backend.write(_dump(state))
        self._state = state

    # -- public surface ----------------------------------------------------
    def add(self, label, secret, *, metadata=None):
        _check_label(label)
        _check_secret(secret)
        _check_metadata(metadata)
        with self._lock:
            state = copy.deepcopy(self._load())
            for entry in state["tokens"].values():
                if entry["label"].lower() == label.lower():
                    raise ConflictError("a token with this label already exists",
                                        details={"label": label, "existing_id": entry["id"]})
            token_id = "tok_" + secrets.token_hex(8)
            entry = {
                "id": token_id,
                "label": label,
                "secret": secret,
                "fingerprint": _fingerprint(state["pepper"], secret),
                "created_at": self._clock(),
                "rotated_at": None,
                "generation": 1,
                "metadata": copy.deepcopy(metadata or {}),
            }
            state["tokens"][token_id] = entry
            self._save(state)
            _LOG.debug("token added: id=%s label=%r generation=1", token_id, label)
            return _record(entry)

    def list(self):
        with self._lock:
            state = self._load()
            entries = sorted(state["tokens"].values(),
                             key=lambda e: (e["created_at"], e["label"].lower()))
            return [_record(entry) for entry in entries]

    def get(self, token_id):
        with self._lock:
            return _record(self._entry(self._load(), token_id))

    def delete(self, token_id):
        with self._lock:
            state = copy.deepcopy(self._load())
            entry = self._entry(state, token_id)
            del state["tokens"][token_id]
            self._save(state)
            _LOG.debug("token deleted: id=%s label=%r", token_id, entry["label"])
            return _record(entry)

    def rotate(self, token_id, new_secret):
        _check_secret(new_secret)
        with self._lock:
            state = copy.deepcopy(self._load())
            entry = self._entry(state, token_id)
            entry["secret"] = new_secret
            entry["fingerprint"] = _fingerprint(state["pepper"], new_secret)
            entry["rotated_at"] = self._clock()
            entry["generation"] = int(entry["generation"]) + 1
            self._save(state)
            _LOG.debug("token rotated: id=%s label=%r generation=%d",
                       token_id, entry["label"], entry["generation"])
            return _record(entry)

    # -- internal: never part of the UI surface ----------------------------
    def _resolve_for_call(self, token_id):
        """Return ``(secret, generation)`` for one provider call.

        Internal.  Only the provider layer calls this, in-process.  It must
        never be exposed over HTTP, IPC, a template, or a log line.
        """
        with self._lock:
            entry = self._entry(self._load(), token_id)
            return entry["secret"], int(entry["generation"])

    @staticmethod
    def _entry(state, token_id):
        if not isinstance(token_id, str) or not token_id:
            raise ValidationError("token_id must be a non-empty string")
        entry = state["tokens"].get(token_id)
        if entry is None:
            raise NotFoundError("no token with that id", details={"token_id": token_id})
        return entry
