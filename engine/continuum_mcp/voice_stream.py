"""Live transcription: the same engine, decoded while the person is still speaking.

The window is what makes this possible with this model. Metro is a Conformer: it emits one
distribution per 40 ms frame, but every frame is computed with attention over the whole input
it is given, so there is no state to carry from one call to the next. The way to get text
before the press ends is therefore to decode the last few seconds again every hop and keep only
the part that can no longer change - which is what `metro --serve` does, one process per press.

What this module owns is the process: one `metro.exe --serve` per press, fed the audio as it
arrives, and its last line handed back. It is additive on purpose. The whole-clip route
(`voice.transcribe`, POST /v1/audio/transcribe) stays the only thing that decides the final
text, so a live line that misbehaves can be switched off without touching what already works -
and if this module cannot start at all, the window still records and transcribes exactly as it
did before.

Nothing here is called by a model: no key, no network.
"""
from __future__ import annotations

import base64, json, os, secrets, subprocess, threading, time
from pathlib import Path

from . import voice

#: A press that ends without a close leaves a process holding the model on disk and a core of
#: the machine, and the next press would open a second one. Nothing legitimately waits this long
#: between two chunks of one press.
SESSION_TTL_SECONDS = 120.0

#: The same ceiling the recorder has. Audio past it is dropped rather than buffered: the model
#: refuses a clip longer than ten minutes anyway, and a live buffer that grows without a limit
#: is a memory leak with a microphone attached.
MAX_BUFFER_BYTES = 16_000 * 2 * 60


class StreamError(Exception):
    """A live request that cannot be served, with a code the window can show."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class StreamSession:
    """One `metro.exe --serve` process and the line it has produced so far."""

    def __init__(self, sid: str, entry: dict, settings):
        self.sid = sid
        self.started = time.monotonic()
        self.received = 0
        self.steps = 0
        self._text = ""
        self._lock = threading.Lock()
        self._write = threading.Lock()
        self._closed = False
        self._error = ""
        self._proc = self._spawn(entry, settings)
        self._reader = threading.Thread(target=self._read, name=f"voice-stream-{sid}", daemon=True)
        self._reader.start()

    # -- process -------------------------------------------------------------------------
    def _spawn(self, entry: dict, settings) -> subprocess.Popen:
        root = Path(getattr(settings, "voice_metro_path", Path("./voice/metro")))
        if not root.is_absolute():
            root = Path(getattr(settings, "data_dir", Path("./data"))).parent / root
        binary = root / "metro.exe"
        pieces = root / "vocab_id_to_piece.tsv"
        base = voice.registry_path(settings).parent
        model = (base / str(entry.get("file") or "")).resolve()
        for need in (binary, pieces, model):
            if not need.exists():
                raise StreamError("backend_not_built",
                                  f"Live transcription needs {need}, and it is not in this build.",
                                  status=503)
        vocab = root / "bpe.vocab"
        if not vocab.exists():
            raise StreamError("backend_not_built",
                              f"Live transcription needs the vocabulary at {vocab}.", status=503)
        cmd = [str(binary), "--serve",
               "--model", str(model), "--vocab", str(vocab), "--pieces", str(pieces),
               "--window-ms", str(int(getattr(settings, "voice_stream_window_ms", 8000))),
               "--hop-ms", str(int(getattr(settings, "voice_stream_hop_ms", 800))),
               "--margin-ms", str(int(getattr(settings, "voice_stream_margin_ms", 800))),
               "--threads", str(int(getattr(settings, "voice_stream_threads", 1))),
               "--min-prob", str(float(getattr(settings, "voice_stream_min_confidence", 0.0)))]
        flags = 0
        if os.name == "nt":
            # A console program started from the engine would otherwise put a black window on
            # his screen for every press, which is the app breaking its own silence.
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        try:
            return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, creationflags=flags)
        except OSError as exc:
            raise StreamError("backend_not_built",
                              f"Live transcription could not start the engine: {exc}", status=503)

    def _read(self) -> None:
        """Every line the process prints is the whole line so far, so the last one wins."""
        out = self._proc.stdout
        if out is None:
            return
        for raw in out:
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            try:
                said = json.loads(line)
            except ValueError:
                continue
            with self._lock:
                if isinstance(said.get("text"), str):
                    self._text = said["text"]
                if isinstance(said.get("step"), int):
                    self.steps = said["step"]

    # -- audio in ------------------------------------------------------------------------
    def feed(self, pcm: bytes) -> dict:
        with self._write:
            if self._closed or self._proc.poll() is not None:
                raise StreamError("stream_closed", "The live transcription has already ended.",
                                  status=409)
            room = MAX_BUFFER_BYTES - self.received
            if room <= 0:
                return self.state()
            chunk = pcm[:room]
            try:
                self._proc.stdin.write(chunk)
                self._proc.stdin.flush()
            except (BrokenPipeError, ValueError) as exc:
                raise StreamError("stream_closed", f"The live transcription stopped: {exc}",
                                  status=409)
            self.received += len(chunk)
        return self.state()

    def state(self) -> dict:
        with self._lock:
            return {"session": self.sid, "text": self._text, "steps": self.steps,
                    "seconds": round(self.received / 32000.0, 2), "done": self._closed}

    def close(self) -> dict:
        if self._closed:
            return self.state()
        self._closed = True
        try:
            if self._proc.stdin is not None:
                self._proc.stdin.close()
        except OSError:
            pass
        try:
            self._proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._proc.kill()
        self._reader.join(timeout=2)
        return self.state()

    def kill(self) -> None:
        self._closed = True
        try:
            self._proc.kill()
        except OSError:
            pass


_SESSIONS: dict[str, StreamSession] = {}
_LOCK = threading.Lock()


def _live_entry(settings, language: str) -> dict:
    """The Arabic engine, and only when it is the Metro one: whisper has no live form here."""
    entries = voice.registry(settings)
    if not entries:
        raise StreamError("no_model_for_language",
                          "No voice model is installed, so there is nothing to transcribe with.",
                          status=400)
    entry = voice.pick(entries, language or "ar", settings)
    if entry is None:
        raise StreamError("no_model_for_language",
                          f"No voice model is installed for {language!r}.", status=400)
    if (entry.get("backend") or "") != "metro-onnx":
        # Not a failure to report in the middle of a sentence: the window keeps the recording
        # and the whole-clip route answers it, exactly as it did before this existed.
        raise StreamError("no_live_engine",
                          "Live transcription needs the Metro engine, and this language uses "
                          f"{entry.get('backend')!r}.", status=501)
    return entry


def sweep() -> None:
    """Kill sessions whose press ended without a close."""
    now = time.monotonic()
    with _LOCK:
        for sid in [s for s, sess in _SESSIONS.items() if now - sess.started > SESSION_TTL_SECONDS]:
            _SESSIONS.pop(sid).kill()


def open_session(settings, language: str) -> dict:
    if not bool(getattr(settings, "voice_stream_enabled", True)):
        raise StreamError("stream_off", "Live transcription is switched off.", status=501)
    entry = _live_entry(settings, language)
    sweep()
    sid = secrets.token_urlsafe(9)
    session = StreamSession(sid, entry, settings)
    with _LOCK:
        # One press at a time: a second microphone press while the first is still open is a
        # press that was not meant to happen, and two processes would decode the same audio.
        for other in list(_SESSIONS.values()):
            other.kill()
        _SESSIONS[sid] = session
    return {"session": sid, "model": entry.get("id"),
            "window_ms": int(getattr(settings, "voice_stream_window_ms", 8000)),
            "hop_ms": int(getattr(settings, "voice_stream_hop_ms", 800))}


def _session(sid: str) -> StreamSession:
    with _LOCK:
        session = _SESSIONS.get(sid)
    if session is None:
        raise StreamError("no_stream", "That live transcription is not open.", status=404)
    return session


def feed_session(settings, sid: str, pcm_b64: str) -> dict:
    if not pcm_b64:
        return _session(sid).state()
    try:
        pcm = base64.b64decode(pcm_b64, validate=True)
    except Exception:
        raise StreamError("bad_audio", "That audio was not readable.")
    return _session(sid).feed(pcm)


def close_session(settings, sid: str) -> dict:
    session = _session(sid)
    out = session.close()
    with _LOCK:
        _SESSIONS.pop(sid, None)
    return out
