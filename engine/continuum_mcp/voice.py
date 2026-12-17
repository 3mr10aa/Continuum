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

import base64, json, os, struct, subprocess, tempfile
from pathlib import Path


class VoiceError(Exception):
    """A voice request that cannot be served, with a code the window can show."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def registry_path(settings) -> Path:
    """Where the installed models are listed.

    Resolved against the data directory and not against the process's working
    directory: a shortcut decides its own working directory, and a registry that
    follows it would make a bundled model invisible on the machine that has it.
    """
    explicit = getattr(settings, "voice_registry_path", None)
    if explicit:
        return Path(explicit)
    return Path(getattr(settings, "data_dir", Path("./data"))) / "voice_models.json"


def binary_path(settings) -> Path:
    """The whisper executable, resolved the same way: beside the app, never by CWD."""
    p = Path(getattr(settings, "voice_binary_path", Path("./voice/whisper-cli.exe")))
    if p.is_absolute():
        return p
    return Path(getattr(settings, "data_dir", Path("./data"))).parent / p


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
    # Which engine answers is a choice, not a discovery: whisper unless the machine was told
    # otherwise, because a trial of a new engine must never be able to cost a person the voice
    # that already works. CONTINUUM_VOICE_BACKEND=metro moves it; nothing else does.
    prefer = str(getattr(settings, "voice_backend_preference", "")
                 or os.environ.get("CONTINUUM_VOICE_BACKEND", "") or "whisper").strip().lower()
    wanted = {"whisper": "whisper-ggml", "metro": "metro-onnx"}.get(prefer)
    if wanted:
        live = [e for e in live if (e.get("backend") or "") == wanted]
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
            f"No voice model is installed on this machine yet (registry: {registry_path(settings)}).",
            status=503)
    # The backend is chosen by the entry, not by this module: the ladder is a
    # registry, and adding a model is adding a line to it.
    backend = entry.get("backend") or ""
    if backend == "whisper-ggml":
        text = _whisper_ggml(audio, entry, language, settings)
    elif backend == "metro-onnx":
        text = _metro_onnx(audio, entry, language, settings)
    else:
        raise VoiceError(
            "no_backend",
            f"The installed model {entry.get('id')!r} uses a backend this engine does not have ({backend!r}).",
            status=503)
    return {"text": text, "model": entry.get("id"), "backend": backend,
            "seconds": facts["seconds"], "language": language}


def _whisper_ggml(audio: bytes, entry: dict, language: str, settings) -> str:
    """Run the model through whisper.cpp and hand back its text.

    whisper.cpp is a separate executable that takes a WAV and writes text; that is the
    whole contract, so this is a process call and nothing more. Every way it can fail is
    a code the window can show: no binary in this build, no model file, or the binary's
    own exit and its last words.
    """
    base = registry_path(settings).parent
    model = (base / str(entry.get("file") or "")).resolve()
    if not model.exists():
        raise VoiceError("model_missing",
                         f"The voice model file is not where the registry says it is: expected {model}.",
                         status=503)
    binary = binary_path(settings)
    if not binary.exists():
        raise VoiceError(
            "backend_not_built",
            f"The whisper binary is not in this build: expected {binary}.",
            status=503)
    lang = (language or "auto").strip() or "auto"
    with tempfile.TemporaryDirectory(prefix="continuum-voice-") as tmp:
        wav = Path(tmp) / "in.wav"
        wav.write_bytes(audio)
        out = Path(tmp) / "out"
        cmd = [str(binary), "-m", str(model), "-f", str(wav),
               "-l", lang, "-otxt", "-of", str(out), "-nt", "-np"]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=300)
        except subprocess.TimeoutExpired:
            raise VoiceError("backend_timeout", "The voice model did not finish in five minutes.", status=504)
        if proc.returncode != 0:
            tail = (proc.stderr or b"").decode("utf-8", "replace").strip().splitlines()[-3:]
            raise VoiceError("backend_failed",
                             "The voice model failed: " + (" / ".join(tail) or f"exit {proc.returncode}"),
                             status=503)
        text_path = out.with_suffix(".txt")
        if not text_path.exists():
            raise VoiceError("backend_failed", "The voice model wrote no text.", status=503)
        text = text_path.read_text(encoding="utf-8", errors="replace")
    # whisper.cpp pads its lines with spaces and drops a blank first line.
    return " ".join(line.strip() for line in text.splitlines() if line.strip()).strip()


def _metro_onnx(audio: bytes, entry: dict, language: str, settings) -> str:
    """Run the model through metro.exe and hand back its text.

    metro is the local engine: one binary, the exported model beside it, and the piece
    vocabulary it decodes with. It prints the transcript on stdout and everything else on
    stderr, so a caller that gets an exit code of 0 and no text is told exactly that.
    """
    base = registry_path(settings).parent
    model = (base / str(entry.get("file") or "")).resolve()
    if not model.exists():
        raise VoiceError("model_missing",
                         f"The voice model file is not where the registry says it is: expected {model}.",
                         status=503)
    root = Path(getattr(settings, "voice_metro_path", Path("./voice/metro")))
    if not root.is_absolute():
        root = Path(getattr(settings, "data_dir", Path("./data"))).parent / root
    binary = root / "metro.exe"
    if not binary.exists():
        raise VoiceError(
            "backend_not_built",
            f"The Metro binary is not in this build: expected {binary}.",
            status=503)
    pieces = root / "vocab_id_to_piece.tsv"
    vocab = root / "bpe.vocab"
    for need in (pieces, vocab):
        if not need.exists():
            raise VoiceError("backend_not_built",
                             f"The Metro vocabulary is not in this build: expected {need}.",
                             status=503)
    with tempfile.TemporaryDirectory(prefix="continuum-metro-") as tmp:
        wav = Path(tmp) / "in.wav"
        wav.write_bytes(audio)
        cmd = [str(binary), "--model", str(model), "--vocab", str(vocab),
               "--pieces", str(pieces), "--audio", str(wav), "--text"]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=300)
        except subprocess.TimeoutExpired:
            raise VoiceError("backend_timeout", "The voice model did not finish in five minutes.", status=504)
        if proc.returncode != 0:
            tail = (proc.stderr or b"").decode("utf-8", "replace").strip().splitlines()[-3:]
            raise VoiceError("backend_failed",
                             "The voice model failed: " + (" / ".join(tail) or f"exit {proc.returncode}"),
                             status=503)
        text = (proc.stdout or b"").decode("utf-8", "replace").strip()
    if not text:
        raise VoiceError("backend_failed", "The voice model wrote no text.", status=503)
    return text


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
