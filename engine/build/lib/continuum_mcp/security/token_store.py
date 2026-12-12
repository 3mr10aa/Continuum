"""The token module as the platform's key store, behind the endpoints that exist.

`TokenStoreKeyring` is the seam. The frozen contract says a key goes in and a
fingerprint and a protection label come back; it does not say where the key
lives. This adapter puts the key in `continuum_tokens.TokenStore` (encrypted
file whose master key lives in the OS credential store) and keeps the platform
free of any key material.

Three things differ from the platform's own `ProviderKeyStore`, and each one is
a decision rather than a detail:

1. The fingerprint is the module's (`fp_` + 12 hex of HMAC-SHA256 under a
   per-store random pepper), not the first 8 hex of a plain SHA-256. A plain
   digest of a secret is an offline guess-checker for anyone who can read the
   display value; a peppered one is not. The contract's word "fingerprint" is
   kept and its value becomes opaque. Nothing persistent breaks, because the
   platform's old store never stored a fingerprint at all - it computed one per
   request from the posted key and returned it.
2. Rotation exists here, so `POST /providers/{id}/rotate` has somewhere to go
   and a generation number that moves.
3. Save is an upsert. The old store overwrote silently; here a second save of
   the same provider rotates the token and the generation tells the person a
   replacement happened.

The adapter never returns a secret except through `load()`, which the provider
layer calls in-process. Nothing here logs a key.
"""
from __future__ import annotations

from pathlib import Path

try:                                     # the module ships inside the tree
    from continuum_tokens import (EncryptedFileBackend, KeyringKeySource, TokenStore,
                                  TokensError)
except Exception as exc:                 # pragma: no cover - import guard
    raise RuntimeError("continuum_tokens is not importable; the key half is not installed") from exc


PROTECTION = "tokens-encrypted-file+credential-store"
FINGERPRINT_SCHEME = "hmac-sha256-pepper-v1"
_LABEL_PREFIX = "provider:"


class KeyringError(RuntimeError):
    """Raised when the store cannot be opened. Maps to keystore_unavailable (503)."""


class TokenStoreKeyring:
    """A key store the frozen `/v1` surface can use without knowing about it."""

    protection = PROTECTION
    fingerprint_scheme = FINGERPRINT_SCHEME

    def __init__(self, store: TokenStore):
        self._store = store

    # -- the interface the platform already calls --------------------------
    def save(self, provider: str, api_key: str) -> dict:
        if not provider or not api_key:
            raise KeyringError("provider and api_key are required.")
        # The platform's redaction only knows the secrets it was told about. The
        # token module does not register them anywhere, so the adapter does it here:
        # from this point every run-log line and every collected record is scrubbed
        # of this key, including a successful reply that happens to echo it.
        from .redaction import register_secret
        register_secret(api_key)
        existing = self._find(provider)
        if existing is None:
            record = self._store.add(_label(provider), api_key, metadata={"provider": provider})
        else:
            record = self._store.rotate(existing.id, api_key)
        return {"provider": provider, "protection": self.protection, "stored": True,
                "fingerprint": record.fingerprint, "fingerprint_scheme": self.fingerprint_scheme,
                "generation": record.generation}

    def load(self, provider: str) -> str:
        record = self._find(provider)
        if record is None:
            raise KeyringError(f"No key stored for provider {provider!r}.")
        secret, _generation = self._store._resolve_for_call(record.id)
        return secret

    def delete(self, provider: str) -> bool:
        record = self._find(provider)
        if record is None:
            return False
        self._store.delete(record.id)
        return True

    def describe(self) -> dict:
        return {"protection": self.protection, "fingerprint_scheme": self.fingerprint_scheme,
                "providers": sorted(_provider_of(record) for record in self._store.list())}

    # -- what the adapter adds --------------------------------------------
    def rotate(self, provider: str, api_key: str) -> dict:
        record = self._find(provider)
        if record is None:
            raise KeyError(f"No key stored for provider {provider!r}.")
        rotated = self._store.rotate(record.id, api_key)
        return {"provider": provider, "fingerprint": rotated.fingerprint,
                "fingerprint_scheme": self.fingerprint_scheme, "generation": rotated.generation,
                "protection": self.protection}

    def fingerprint(self, provider: str) -> str:
        record = self._find(provider)
        if record is None:
            raise KeyError(f"No key stored for provider {provider!r}.")
        return record.fingerprint

    def generation(self, provider: str) -> int:
        record = self._find(provider)
        if record is None:
            raise KeyError(f"No key stored for provider {provider!r}.")
        return record.generation

    # -- internals ---------------------------------------------------------
    def _find(self, provider: str):
        wanted = _label(provider).lower()
        for record in self._store.list():
            if record.label.lower() == wanted:
                return record
        return None


def _label(provider: str) -> str:
    return _LABEL_PREFIX + str(provider)


def _provider_of(record) -> str:
    return str((record.metadata or {}).get("provider") or record.label[len(_LABEL_PREFIX):])


def build_keyring(root: Path, *, key_source=None, store_id: str | None = None) -> TokenStoreKeyring:
    """Open (or create) the store under `root`. Fails closed when it cannot."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    try:
        source = key_source or KeyringKeySource(service="continuum")
        backend = EncryptedFileBackend(str(root / "tokens.bin"), source,
                                       store_id=store_id or f"continuum:{root.resolve()}")
        return TokenStoreKeyring(TokenStore(backend))
    except TokensError as exc:
        raise KeyringError(str(exc)) from exc
    except Exception as exc:             # no credential store on this machine
        raise KeyringError(f"the key store is unavailable: {type(exc).__name__}") from exc
