"""Provider API keys on the user's machine, encrypted with the OS user identity.

Windows: DPAPI (CryptProtectData) under the current user - the ciphertext is
useless to another account or another machine. Other platforms: only an explicit
plaintext fallback, and only when CONTINUUM_ALLOW_PLAINTEXT_KEYS=1; otherwise the
store refuses rather than silently writing a key in the clear.
"""
from __future__ import annotations
import base64, json, os, sys
from pathlib import Path

class KeyStoreError(RuntimeError): pass

class _DpapiProtector:
    name = "dpapi"
    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self._ctypes = ctypes
        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
        self._BLOB = DATA_BLOB
    def _blob(self, data):
        buf = self._ctypes.create_string_buffer(data, len(data))
        return self._BLOB(len(data), self._ctypes.cast(buf, self._ctypes.POINTER(self._ctypes.c_char)))
    def protect(self, data):
        out = self._BLOB()
        ok = self._ctypes.windll.crypt32.CryptProtectData(self._ctypes.byref(self._blob(data)), None, None, None, None, 0, self._ctypes.byref(out))
        if not ok: raise KeyStoreError("DPAPI encryption failed.")
        return self._ctypes.string_at(out.pbData, out.cbData)
    def unprotect(self, data):
        out = self._BLOB()
        ok = self._ctypes.windll.crypt32.CryptUnprotectData(self._ctypes.byref(self._blob(data)), None, None, None, None, 0, self._ctypes.byref(out))
        if not ok: raise KeyStoreError("DPAPI decryption failed.")
        return self._ctypes.string_at(out.pbData, out.cbData)

class _PlaintextProtector:
    name = "plaintext-fallback"
    def protect(self, data): return data
    def unprotect(self, data): return data

class ProviderKeyStore:
    """One encrypted file per machine; provider -> ciphertext, never plaintext."""

    # The fingerprint the interface may show: the first eight hex characters of a
    # SHA-256 over the stored key. Non-reversible and not part of the key itself.
    fingerprint_scheme = "sha256-8"

    @classmethod
    def fingerprint_of(cls, api_key: str) -> str:
        import hashlib
        return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:8]

    def __init__(self, directory: Path, *, allow_plaintext: bool = False,
                 data_dir: Path | None = None):
        self.dir = Path(directory)
        # Where the app's data folder is, when the caller knows it: the copy of the file a save
        # replaces belongs beside the app's own backups, not beside the store. A store built
        # without one keeps its copies under itself, which is still a place a write cannot take
        # the only copy away from.
        self.data_dir = Path(data_dir) if data_dir is not None else None
        self.path = self.dir / "provider_keys.bin"
        if sys.platform.startswith("win"):
            self._protector = _DpapiProtector()
        elif allow_plaintext:
            self._protector = _PlaintextProtector()
        else:
            raise KeyStoreError("No protected key store on this platform: Windows DPAPI is the only protected backend, so on Linux or macOS set CONTINUUM_ALLOW_PLAINTEXT_KEYS=1 to keep keys in a 0600 file with a warning, or run this on Windows.")
        # No directory is made here on purpose. Constructing a store is what a read path does -
        # the providers screen, a health check, a test - and a read must not create a directory
        # on a machine where nobody has saved a key yet. The directory is made by _write().

    def __repr__(self) -> str:
        return f"ProviderKeyStore(protection={self._protector.name!r}, providers={len(self._read())})"

    def _read(self) -> dict:
        # A store that cannot be read is an error, never an empty store. Returning
        # {} here let the next save() write a file holding one key and lose every
        # other one without a word: the person's keys were gone and nothing said so.
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise KeyStoreError(
                f"The key store at {self.path} cannot be read ({exc}). It is left "
                "untouched: move it aside or delete it to start a new store, then "
                "save the keys again. Nothing is written until you do."
            ) from exc
        if not isinstance(data, dict):
            raise KeyStoreError(
                f"The key store at {self.path} does not hold a provider map. It is "
                "left untouched: move it aside or delete it, then save the keys again."
            )
        return data

    def _write(self, data: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        text = json.dumps(data)
        # A save that writes the content already on disk replaces nothing, so it keeps nothing:
        # the copy exists for the version a write takes away, and this write takes none away.
        if self.path.is_file() and self.path.read_text(encoding="utf-8") == text:
            return
        # The keys on disk are the only copy of the keys, so the file a save replaces is copied
        # before it is replaced. A copy that cannot be made stops the save: the old file is worth
        # more than the new one, and a save that quietly took the only copy with it is the loss
        # this whole module exists to prevent.
        from ..backup import copy_before_write
        copy_before_write(self.path, self.data_dir or self.dir)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, self.path)
        try: os.chmod(self.path, 0o600)
        except OSError: pass

    @staticmethod
    def _entry(raw) -> tuple:
        """The ciphertext and the fingerprint of one provider, in either stored shape.

        A save records both, so the interface can show a fingerprint without the key ever being
        decrypted. The older shape was the bare ciphertext; it has no fingerprint to read and is
        decrypted once by `fingerprint()` when one is asked for.
        """
        if isinstance(raw, dict):
            return str(raw.get("k") or ""), str(raw.get("fp") or "")
        return str(raw or ""), ""

    def save(self, provider: str, api_key: str) -> dict:
        if not provider or not api_key: raise KeyStoreError("provider and api_key are required.")
        from .redaction import register_secret
        register_secret(api_key)
        data = self._read()
        data[provider] = {"k": base64.b64encode(self._protector.protect(api_key.encode("utf-8"))).decode("ascii"),
                          "fp": self.fingerprint_of(api_key)}
        self._write(data)
        return {"provider": provider, "protection": self._protector.name, "stored": True,
                "fingerprint": self.fingerprint_of(api_key),
                "fingerprint_scheme": self.fingerprint_scheme}

    def load(self, provider: str) -> str:
        raw = self._read().get(provider)
        if not raw: raise KeyStoreError(f"No key stored for provider {provider!r}.")
        cipher, _fingerprint = self._entry(raw)
        if not cipher: raise KeyStoreError(f"No key stored for provider {provider!r}.")
        key = self._protector.unprotect(base64.b64decode(cipher)).decode("utf-8")
        # A key loaded into a fresh process is a key the patterns may not know: _KNOWN is in
        # memory and starts empty on every start, so a key saved by an earlier process rode out
        # in a provider's echo untouched. It is registered on the way out of the store.
        from .redaction import register_secret
        register_secret(key)
        return key

    def fingerprint(self, provider: str) -> str:
        """The eight characters the interface may show. Not a read of the key.

        The fingerprint is recorded when the key is saved, so a screen that lists providers does
        not decrypt every stored key to draw a row. A key saved before the fingerprint was
        recorded is decrypted here, once, and nothing is written back: a read does not write.
        """
        raw = self._read().get(provider)
        if not raw: raise KeyStoreError(f"No key stored for provider {provider!r}.")
        _cipher, recorded = self._entry(raw)
        if recorded: return recorded
        return self.fingerprint_of(self.load(provider))

    def delete(self, provider: str) -> bool:
        data = self._read()
        if provider not in data: return False
        del data[provider]; self._write(data); return True

    def describe(self) -> dict:
        return {"protection": self._protector.name, "providers": sorted(self._read()),
                "fingerprint_scheme": self.fingerprint_scheme}
