"""Where the master key lives.

The module ships one production key source: the operating system credential
store, reached through the ``keyring`` package.  If that store is not usable
the source raises :class:`BackendUnavailable` and the store fails closed: no
plaintext fallback, no file written.
"""

from __future__ import annotations

import base64
import secrets

from .errors import BackendUnavailable, StorageError

KEY_LEN = 32


class KeyringKeySource:
    """Master key held in the OS credential store (macOS Keychain, Windows
    Credential Manager, Secret Service / KWallet on Linux)."""

    def __init__(self, *, service="continuum-tokens", keyring_module=None):
        """`service` names this family of entries in the credential store; the
        account inside it carries the store id, so two stores get two keys."""
        if keyring_module is None:
            try:
                import keyring as keyring_module  # noqa: F401 - imported for use below
            except Exception:
                raise BackendUnavailable(
                    "the OS credential store adapter is not installed",
                    details={"hint": "install 'keyring', or supply your own key source"}) from None
        self._keyring = keyring_module
        self._service = service

    def get_or_create(self, store_id):
        if not isinstance(store_id, str) or not store_id:
            raise StorageError("store_id must be a non-empty string")
        account = "master-key:%s" % store_id
        try:
            stored = self._keyring.get_password(self._service, account)
        except Exception as exc:
            raise BackendUnavailable(
                "the OS credential store is not usable on this machine",
                details={"error": type(exc).__name__, "service": self._service}) from None
        if stored:
            try:
                key = base64.b64decode(str(stored).encode("ascii"), validate=True)
            except Exception:
                raise StorageError("stored master key is not valid base64",
                                   details={"account": account}) from None
            if len(key) != KEY_LEN:
                raise StorageError("stored master key has the wrong length",
                                   details={"account": account, "expected": KEY_LEN, "got": len(key)})
            return key
        key = secrets.token_bytes(KEY_LEN)
        try:
            self._keyring.set_password(self._service, account,
                                       base64.b64encode(key).decode("ascii"))
        except Exception as exc:
            raise BackendUnavailable(
                "the OS credential store refused to save the master key",
                details={"error": type(exc).__name__, "service": self._service}) from None
        return key
