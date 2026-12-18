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


DETECTOR_ROLE = "detector"


def detector_entry(entries: list[dict], settings) -> dict | None:
    """The entry that only decides the language, if this machine has one."""
    base = registry_path(settings).parent
    for e in entries:
        if (e.get("role") or "") == DETECTOR_ROLE and _present(e, base):
            return e
    return None


def declared_detector(entries: list[dict]) -> dict | None:
    """The detector entry this build says it has, whether or not its file is on the machine.

    The distinction is the point: no entry means no detection was intended, and that is a
    choice. An entry whose file is missing is a broken install, and the two must not answer
    the same way - a truncated model file must not quietly turn every request into Arabic.
    """
    for e in entries:
        if (e.get("role") or "") == DETECTOR_ROLE:
            return e
    return None


def _first_seconds_wav(audio: bytes, seconds: float = 5.0) -> bytes:
    """The head of a WAV, header corrected, so the detector hears five seconds and not ten.

    Five and not two, measured: on two seconds of one of his own clips the detector said
    Turkish at p = 0.36, and at eight seconds it said Arabic. The first two seconds of a
    sentence are often not enough of it.
    """
    rate = struct.unpack("<I", audio[24:28])[0]
    channels = struct.unpack("<H", audio[22:24])[0]
    bits = struct.unpack("<H", audio[34:36])[0]
    block = max(1, channels) * max(1, bits // 8)
    keep = int(rate * seconds) * block
    i = 12
    while i + 8 <= len(audio):
        cid = audio[i:i + 4]
        size = struct.unpack("<I", audio[i + 4:i + 8])[0]
        if cid == b"data":
            head = bytearray(audio[: i + 8])
            body = audio[i + 8: i + 8 + min(size, keep)]
            head[4:8] = struct.pack("<I", len(head) - 8 + len(body))
            head[i + 4:i + 8] = struct.pack("<I", len(body))
            return bytes(head) + body
        i += 8 + size + (size & 1)
    return audio


def detect_language(audio: bytes, entries: list[dict], settings, seconds: float) -> str:
    """The language of the clip, from its first two seconds.

    Arabic unless the detector says otherwise. A clip under three seconds, or no detector on
    the machine, or a detector that cannot answer, is Arabic - that is the language this app
    is for, and a router that guesses wrong must fail towards the person using it.
    """
    det = detector_entry(entries, settings)
    if det is None or seconds < 3.0:
        return "ar"
    base = registry_path(settings).parent
    model = (base / str(det.get("file") or "")).resolve()
    binary = binary_path(settings)
    if not model.exists() or not binary.exists():
        return "ar"
    with tempfile.TemporaryDirectory(prefix="continuum-detect-") as tmp:
        wav = Path(tmp) / "head.wav"
        wav.write_bytes(_first_seconds_wav(audio))
        # -dl is whisper.cpp's detect-only mode: it prints "auto-detected language: ar (p = ...)"
        # and transcribes nothing, which is exactly the question being asked here.
        cmd = [str(binary), "-m", str(model), "-f", str(wav), "-dl"]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=120)
        except subprocess.TimeoutExpired:
            return "ar"
        said = (proc.stderr or b"").decode("utf-8", "replace")
    for line in said.splitlines():
        if "auto-detected language:" not in line:
            continue
        tail = line.split("auto-detected language:")[1].strip()
        lang = tail.split()[0].strip(".,()") if tail else ""
        prob = 0.0
        if "p =" in tail:
            try:
                prob = float(tail.split("p =")[1].strip().split(")")[0])
            except ValueError:
                prob = 0.0
        # Under six in ten the detector is guessing, and a guess here costs the person their
        # language: Arabic is the answer it falls back to, which is the language this app is for.
        if lang and prob >= 0.60:
            return lang
        return "ar"
    return "ar"


def pick(entries: list[dict], language: str, settings, audio: bytes | None = None,
         seconds: float = 0.0) -> dict | None:
    """Which model answers this clip, and why.

    One engine per language: Metro for Arabic, the English model for English, and the detector
    in front deciding which. The detector is never a model that transcribes, so it is never
    picked as one.
    """
    base = registry_path(settings).parent
    live = [e for e in entries
            if _present(e, base) and (e.get("role") or "") != DETECTOR_ROLE]
    if not live:
        return None
    lang = (language or "auto").lower()
    if lang == "auto":
        lang = detect_language(audio or b"", entries, settings, seconds) if audio else "ar"
    # "ar-EG", "en-US", "ar_EG": the primary subtag is the language. A tag that names a
    # language this build has no model for is not a match, and it is not a reason to answer
    # with the Arabic model either - that would be a transcription pretending to be French.
    primary = lang.replace("_", "-").split("-")[0]
    for e in live:
        langs = [str(x).lower() for x in (e.get("languages") or [])]
        if lang in langs or primary in langs:
            return e
    return None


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


#: Characters of the vocabulary sent as whisper's initial prompt. A tiny.en text context is
#: 448 tokens and the decoder takes half of it, so this is well inside the budget: about 60
#: terms, which is more than the built-in list and a person's usual additions.
TERMS_PROMPT_LIMIT = 600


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
    resolved = (language or "auto").strip() or "auto"
    if resolved.lower() == "auto":
        declared = declared_detector(entries)
        if declared is None:
            # No detector in this build: that is a decision, and Arabic is the answer it
            # stands behind. Nothing is guessed and nothing is spent detecting.
            resolved = "ar"
        else:
            if detector_entry(entries, settings) is None:
                raise VoiceError(
                    "model_missing",
                    "The language detector is listed in the registry but its file is missing "
                    "or not the size it should be, so auto cannot decide the language. "
                    "Reinstall the voice models, or send a language.",
                    status=503)
            if not binary_path(settings).exists():
                raise VoiceError(
                    "backend_not_built",
                    f"The language detector needs the whisper binary, and it is not in this "
                    f"build: expected {binary_path(settings)}.",
                    status=503)
            resolved = detect_language(audio, entries, settings, facts["seconds"])
    entry = pick(entries, resolved, settings)
    if entry is not None:
        # The language the response reports is the one the engine answered in, taken from the
        # entry that answered - never the string the caller sent. "ar-EG" is Arabic, and the
        # whisper backend would not understand the tag itself.
        langs = [str(x).lower() for x in (entry.get("languages") or [])]
        primary = resolved.replace("_", "-").split("-")[0].lower()
        if primary in langs:
            resolved = primary
        elif langs:
            resolved = langs[0]
    if entry is None:
        installed = sorted({str(x).lower() for e in entries
                            for x in (e.get("languages") or [])})
        raise VoiceError(
            "no_model_for_language",
            f"No voice model is installed for {resolved!r}. Installed languages: "
            f"{', '.join(installed) if installed else 'none'}.",
            status=400)
    # The backend is chosen by the entry, not by this module: the ladder is a
    # registry, and adding a model is adding a line to it.
    backend = entry.get("backend") or ""
    if backend == "whisper-ggml":
        text = _whisper_ggml(audio, entry, resolved, settings)
    elif backend == "metro-onnx":
        text = _metro_onnx(audio, entry, resolved, settings)
    else:
        raise VoiceError(
            "no_backend",
            f"The installed model {entry.get('id')!r} uses a backend this engine does not have ({backend!r}).",
            status=503)
    # The glossary, applied to what the recogniser produced. One switch, so a run can be
    # measured with it on and off; a failure here must never cost the transcript.
    substitutions: list = []
    if terms_correction_enabled(settings):
        try:
            from . import terms_correct
            text, substitutions = terms_correct.correct_transcript(text)
        except Exception:  # noqa: BLE001 - the glossary must not break transcription
            substitutions = []
    result = {"text": text, "model": entry.get("id"), "backend": backend,
              "seconds": facts["seconds"], "language": resolved}
    if substitutions:
        result["terms_corrected"] = substitutions
    return result


def terms_correction_enabled(settings) -> bool:
    """Whether the glossary is applied after the recogniser.

    The setting is the default and the environment overrides it, because the measurement that
    decides this needs both runs from one build: CONTINUUM_TERMS_CORRECT=0 turns it off.
    """
    override = os.environ.get("CONTINUUM_TERMS_CORRECT")
    if override is not None:
        return override.strip().lower() not in ("0", "false", "no", "off")
    return bool(getattr(settings, "voice_terms_correct", True))


def terms_prompt() -> str:
    """The vocabulary as a decoder prompt: the same list every model and every transcription gets.

    whisper.cpp reads it as its initial prompt and biases the decode toward those spellings.
    It is capped because the decoder takes at most half its text context, and a person's own
    list must not crowd out the audio's own context; the cap cuts at a comma so a term is
    never half a term.
    """
    try:
        from . import terms
        text = terms.transcription_prompt()
    except Exception:  # noqa: BLE001 - a missing vocabulary must not break transcription
        return ""
    text = (text or "").strip()
    if len(text) <= TERMS_PROMPT_LIMIT:
        return text
    cut = text.rfind(",", 0, TERMS_PROMPT_LIMIT)
    return text[: cut if cut > 0 else TERMS_PROMPT_LIMIT].rstrip(" ,")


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
        # The person's engineering vocabulary, as whisper's initial prompt. Without this the
        # list the Settings screen edits never reaches the recogniser, and adding a term
        # changes nothing but a count on the page.
        prompt = terms_prompt()
        if prompt:
            cmd += ["--prompt", prompt]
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
