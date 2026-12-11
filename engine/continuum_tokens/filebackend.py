"""Encrypted-at-rest blob backend.

The token store keeps one JSON document.  This backend encrypts that document
with AES-256-GCM before it touches the disk, so the file in the tree is
ciphertext.  The 32-byte master key never lives in the tree: it comes from a
:class:`KeySource`, which in production is the operating system credential
store (see :mod:`continuum_tokens.keybackend`).

Envelope layout::

    b"CTKN1" | version(1) | nonce(12) | AES-256-GCM(ciphertext || tag)

The store id is bound in as associated data, so a blob cannot be moved between
stores without failing authentication.
"""

from __future__ import annotations

import errno
import hashlib
import os
import secrets
import tempfile
import time

from .errors import BackendUnavailable, StorageError, StoreBusy

MAGIC = b"CTKN1"
VERSION = 1
NONCE_LEN = 12
KEY_LEN = 32
TAG_LEN = 16
HEADER_LEN = len(MAGIC) + 1 + NONCE_LEN


def default_store_id(path):
    """Store identity derived from the resolved path of the store file.

    Two stores in two files get two identities, so they get two master keys and
    two sets of associated data.  The cost is that moving the file changes its
    identity; pass store_id explicitly if the path is not stable.
    """
    resolved = os.path.realpath(os.path.abspath(path))
    return "continuum-tokens:%s" % hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:16]


class EncryptedFileBackend:
    """Store the token document as one AES-256-GCM blob on disk."""

    def __init__(self, path, key_source, *, store_id=None):
        if not isinstance(path, str) or not path:
            raise StorageError("path must be a non-empty string")
        if store_id is not None and (not isinstance(store_id, str) or not store_id.strip()):
            raise StorageError("store_id must be a non-empty string when it is given")
        if not hasattr(key_source, "get_or_create"):
            raise StorageError("key_source must provide get_or_create(store_id)")
        self.path = os.path.abspath(path)
        self.key_source = key_source
        self.store_id = store_id or default_store_id(self.path)
        self._aesgcm_class = None

    # -- internals ---------------------------------------------------------
    def _aesgcm(self):
        if self._aesgcm_class is None:
            try:
                from cryptography.hazmat.primitives.ciphers.aead import AESGCM
            except Exception:
                raise BackendUnavailable(
                    "no AES-GCM provider is available, so tokens will not be written to a file",
                    details={"hint": "install 'cryptography', or use a credential-store backend"}) from None
            self._aesgcm_class = AESGCM
        return self._aesgcm_class

    def _key(self):
        key = self.key_source.get_or_create(self.store_id)
        if not isinstance(key, (bytes, bytearray)) or len(key) != KEY_LEN:
            raise StorageError("master key must be %d bytes" % KEY_LEN,
                               details={"got": len(key) if hasattr(key, "__len__") else None})
        return bytes(key)

    def _aad(self):
        return MAGIC + bytes([VERSION]) + self.store_id.encode("utf-8")

    # -- blob interface ----------------------------------------------------
    def read(self):
        """Return the decrypted document, or None when nothing is stored yet."""
        try:
            with open(self.path, "rb") as handle:
                blob = handle.read()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise StorageError("token store file could not be read",
                               details={"path": self.path, "errno": exc.errno}) from None
        if not blob.startswith(MAGIC) or len(blob) < HEADER_LEN + TAG_LEN:
            raise StorageError("token store file is not a continuum_tokens envelope",
                               details={"path": self.path})
        if blob[len(MAGIC)] != VERSION:
            raise StorageError("unsupported token store envelope version",
                               details={"path": self.path, "found": blob[len(MAGIC)]})
        nonce = blob[len(MAGIC) + 1:HEADER_LEN]
        ciphertext = blob[HEADER_LEN:]
        aesgcm = self._aesgcm()(self._key())
        try:
            return aesgcm.decrypt(nonce, ciphertext, self._aad())
        except Exception:
            raise StorageError(
                "the token store could not be decrypted. This file is unreadable for "
                "one of three reasons and the store cannot tell which: it was moved "
                "from the path it was created at, it was damaged, or the master key "
                "changed. Either put the file back at the path it was created at, or "
                "re-enter the keys.",
                details={"path": self.path}) from None

    def write(self, data):
        """Encrypt and atomically replace the document."""
        if not isinstance(data, (bytes, bytearray)):
            raise StorageError("write() needs bytes")
        aesgcm = self._aesgcm()(self._key())
        nonce = secrets.token_bytes(NONCE_LEN)
        blob = MAGIC + bytes([VERSION]) + nonce + aesgcm.encrypt(nonce, bytes(data), self._aad())
        directory = os.path.dirname(self.path) or "."
        try:
            os.makedirs(directory, exist_ok=True)
        except OSError as exc:
            raise StorageError("token store directory could not be created",
                               details={"path": directory, "errno": exc.errno}) from None
        handle = None
        tmp_path = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=".tokens-", dir=directory)
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            handle = os.fdopen(fd, "wb")
            handle.write(blob)
            handle.flush()
            os.fsync(handle.fileno())
            handle.close()
            handle = None
            try:
                os.replace(tmp_path, self.path)
            except PermissionError:
                # A virus scanner, a backup agent or a sync client can hold the
                # target for a moment.  The old file is intact and valid, so this
                # is a lock, not corruption: wait once and try again.  Only this
                # call is described as a lock; anything else that fails in here has
                # its own reason below.
                time.sleep(0.2)
                try:
                    os.replace(tmp_path, self.path)
                except PermissionError as exc:
                    raise StoreBusy(
                        "the token store file is in use by another process, so nothing "
                        "was written; the previous file is intact and still valid. Close "
                        "whatever holds it and try again.",
                        details={"path": self.path, "errno": exc.errno}) from None
            tmp_path = None
            if hasattr(os, "chmod"):
                try:
                    os.chmod(self.path, 0o600)
                except OSError:
                    pass
        except StorageError:
            raise
        except PermissionError as exc:
            raise StorageError(
                "the token store directory cannot be written by this account",
                details={"path": directory, "errno": exc.errno}) from None
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EPERM, errno.EBUSY):
                raise StoreBusy(
                    "the token store file is in use by another process, so nothing "
                    "was written; the previous file is intact and still valid. Close "
                    "whatever holds it and try again.",
                    details={"path": self.path, "errno": exc.errno}) from None
            raise StorageError("token store file could not be written",
                               details={"path": self.path, "errno": exc.errno}) from None
        finally:
            if handle is not None:
                try:
                    handle.close()
                except OSError:
                    pass
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
