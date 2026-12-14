"""The voice contract, owned by the engine and not by any screen.

The window records audio; the engine turns it into text. Which model does that is
a ladder - a small Egyptian-Arabic engine first, a tiny English fallback second,
and a language check that decides which of the two answers. None of that depends
on how the window is drawn, so it lives here and a screen only ever asks for text.

The registry is `<data>/voice_models.json`, a list of entries:

    {"id": "ar-small", "backend": "whisper-ggml", "file": "models/x.bin",
     "bytes": 145500000, "sha256": "...", "languages": ["ar"], "note": ""}

A missing or empty registry is the honest "nothing installed yet": the endpoint
answers with a code the window can show, never with a guess and never with a
silent download. Nothing here is called by a model: no key, no network.
"""
from __future__ import annotations

import base64, json, os, struct
from pathlib import Path


class VoiceError(Exception):
    """A voice request that cannot be served, with a code the window can show."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def registry_path(settings) -> Path:
    return Path(getattr(settings, "voice_registry_path", Path("./data/voice_models.json")))


def registry(settings) -> list[dict]:
    """The installed voice models, or an empty list. A broken file is not a model."""
    path = registry_path(settings)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(data, dict):
        data = data.get("models") or []
    return [m for m in data if isinstance(m, dict) and m.get("id")]


def _present(entry: dict, base: Path) -> bool:
    """A model counts only when the file it names is on the machine at its size.

    A relative path is read beside the registry file, so the pair moves together.
    """
    f = entry.get("file")
    if not f:
        return False
    p = Path(f)
    if not p.is_absolute():
        p = base / p
    try:
        size = p.stat().st_size
    except OSError:
        return False
    want = entry.get("bytes")
    return not (isinstance(want, int) and want > 0 and size != want)


def pick(entries: list[dict], language: str, settings) -> dict | None:
    """Which model answers this clip.

    A named language wins over a model that merely lists it: the small Arabic
    engine is preferred for Arabic and the tiny English one for English. "auto"
    takes the first installed model that claims Arabic, because that is the
    language the app is for.
    """
    base = registry_path(settings).parent
    live = [e for e in entries if _present(e, base)]
    if not live:
        return None
    lang = (language or "auto").lower()
    if lang != "auto":
        for e in live:
            langs = [str(x).lower() for x in (e.get("languages") or [])]
            if lang in langs:
                return e
    for e in live:
        langs = [str(x).lower() for x in (e.get("languages") or [])]
        if "ar" in langs:
            return e
    return live[0]


def wav_facts(audio: bytes) -> dict:
    """Reads a WAV header. Anything else is refused with the reason."""
    if len(audio) < 44 or audio[0:4] != b"RIFF" or audio[8:12] != b"WAVE":
        raise VoiceError("bad_audio", "The recording is not a WAV file.")
    i, rate, channels, bits, data_len = 12, 0, 0, 0, 0
    while i + 8 <= len(audio):
        cid = audio[i:i + 4]
        size = struct.unpack("<I", audio[i + 4:i + 8])[0]
        body = i + 8
        if cid == b"fmt " and body + 16 <= len(audio):
            channels = struct.unpack("<H", audio[body + 2:body + 4])[0]
            rate = struct.unpack("<I", audio[body + 4:body + 8])[0]
            bits = struct.unpack("<H", audio[body + 14:body + 16])[0]
        elif cid == b"data":
            data_len = min(size, len(audio) - body)
            break
        i = body + size + (size & 1)
    if not rate or not data_len:
        raise VoiceError("bad_audio", "The recording has no sound data in it.")
    seconds = data_len / (rate * max(1, channels) * max(1, bits // 8))
    return {"rate": rate, "channels": channels, "bits": bits,
            "seconds": round(seconds, 2), "bytes": len(audio)}


def transcribe(audio_b64: str, language: str, settings) -> dict:
    """Base64 WAV in, text out. Raises VoiceError with a code the window can show."""
    if not audio_b64:
        raise VoiceError("no_audio", "No recording was sent.")
    try:
        audio = base64.b64decode(audio_b64, validate=True)
    except Exception:
        raise VoiceError("bad_audio", "The recording was not readable.")
    facts = wav_facts(audio)
    if facts["seconds"] > 600:
        raise VoiceError("too_long", "That recording is longer than ten minutes.")
    entries = registry(settings)
    entry = pick(entries, language, settings)
    if entry is None:
        raise VoiceError(
            "no_voice_model",
            "No voice model is installed on this machine yet.",
            status=503)
    # The backend is chosen by the entry, not by this module: the ladder is a
    # registry, and adding a model is adding a line to it.
    backend = entry.get("backend") or ""
    if backend != "whisper-ggml":
        raise VoiceError(
            "no_backend",
            f"The installed model {entry.get('id')!r} uses a backend this engine does not have ({backend!r}).",
            status=503)
    raise VoiceError(
        "backend_not_built",
        "The whisper backend is installed but not wired into this build yet.",
        status=503)


def describe(settings) -> dict:
    """What the window may say about voice without asking a model anything."""
    entries = registry(settings)
    base = registry_path(settings).parent
    live = [e for e in entries if _present(e, base)]
    return {
        "installed": [{"id": e.get("id"), "languages": e.get("languages") or [],
                       "bytes": e.get("bytes"), "backend": e.get("backend")} for e in live],
        "registry": str(registry_path(settings)),
        "ready": bool(live),
    }
