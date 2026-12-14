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

    def fingerprint(self, provider: str) -> str:
        return self.fingerprint_of(self.load(provider))

    def __init__(self, directory: Path, *, allow_plaintext: bool = False):
        self.dir = Path(directory)
        self.path = self.dir / "provider_keys.bin"
        if sys.platform.startswith("win"):
            self._protector = _DpapiProtector()
        elif allow_plaintext:
            self._protector = _PlaintextProtector()
        else:
            raise KeyStoreError("No protected key store on this platform: Windows DPAPI is the only protected backend, so on Linux or macOS set CONTINUUM_ALLOW_PLAINTEXT_KEYS=1 to keep keys in a 0600 file with a warning, or run this on Windows.")
        self.dir.mkdir(parents=True, exist_ok=True)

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
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, self.path)
        try: os.chmod(self.path, 0o600)
        except OSError: pass

    def save(self, provider: str, api_key: str) -> dict:
        if not provider or not api_key: raise KeyStoreError("provider and api_key are required.")
        from .redaction import register_secret
        register_secret(api_key)
        data = self._read()
        data[provider] = base64.b64encode(self._protector.protect(api_key.encode("utf-8"))).decode("ascii")
        self._write(data)
        return {"provider": provider, "protection": self._protector.name, "stored": True,
                "fingerprint": self.fingerprint_of(api_key),
                "fingerprint_scheme": self.fingerprint_scheme}

    def load(self, provider: str) -> str:
        raw = self._read().get(provider)
        if not raw: raise KeyStoreError(f"No key stored for provider {provider!r}.")
        return self._protector.unprotect(base64.b64decode(raw)).decode("utf-8")

    def delete(self, provider: str) -> bool:
        data = self._read()
        if provider not in data: return False
        del data[provider]; self._write(data); return True

    def describe(self) -> dict:
        return {"protection": self._protector.name, "providers": sorted(self._read()),
                "fingerprint_scheme": self.fingerprint_scheme}
