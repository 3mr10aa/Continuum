"""One clip through the voice backend, end to end, on a real machine.

This is the proof that a bundled model is a bundled model *that is used*: it registers
the model file the installer will carry, starts the engine, posts a WAV to the same
endpoint the window posts to, and fails unless the transcript comes back with the words
that are in the clip.

Usage: python3 voice_smoke.py <model.bin> <clip.wav> <expected-substring> [binary]
"""
import base64, json, os, re, subprocess, sys, tempfile, time, urllib.error, urllib.request
from pathlib import Path

def main() -> int:
    if len(sys.argv) < 4:
        print("usage: voice_smoke.py <model.bin> <clip.wav> <expected> [binary]")
        return 2
    model, clip, expected = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    binary = Path(sys.argv[4]) if len(sys.argv) > 4 else None
    for p in (model, clip):
        if not p.exists():
            print(f"MISSING {p}")
            return 1
    # A floor for "this is not a stub", not for "this is the model we shipped": the shipped
    # identity is the sha256 the build pins, and a size floor of 100 MB silently said the
    # 25 MB English model was too small to be a model. It is not; it is the model.
    if model.stat().st_size < 1_000_000:
        print(f"MODEL TOO SMALL: {model} is {model.stat().st_size} bytes")
        return 1
    data = Path(tempfile.mkdtemp(prefix="voice-smoke-"))
    (data / "voice").mkdir(parents=True, exist_ok=True)
    target = data / "voice" / model.name
    if not target.exists():
        import shutil
        shutil.copyfile(model, target)
    # The language is declared and sent, because "auto" is a decision now and not a detection:
    # with no detector in the build the engine answers Arabic for "auto", and an entry that
    # declares no languages is an entry no language can pick. This clip is English and the model
    # is the English one, so both say so.
    (data / "voice_models.json").write_text(json.dumps({
        "selected": "smoke",
        "models": [{"id": "smoke", "label": "smoke", "backend": "whisper-ggml",
                    "file": f"voice/{model.name}", "languages": ["en"],
                    "size_bytes": target.stat().st_size}]}))
    env = dict(os.environ)
    # The engine is imported from the tree this script sits in, not from the working
    # directory: the packaged app keeps it somewhere the hosted interpreter does not
    # search, and "No module named continuum_mcp" is a failed test, not a failed model.
    env["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent) + os.pathsep + env.get("PYTHONPATH", "")
    env.update({"CONTINUUM_DATA_DIR": str(data),
                "CONTINUUM_API_SESSION_PATH": str(data / "session.json"),
                "CONTINUUM_KEY_STORE_DIR": str(data / "secrets"),
                "CONTINUUM_ALLOW_PLAINTEXT_KEYS": "1"})
    if binary is not None:
        env["CONTINUUM_VOICE_BINARY_PATH"] = str(binary)
    # The interpreter that runs the engine: the packaged one when the caller names it,
    # because the engine's dependencies travel inside the app, not inside the runner's
    # Python.
    interpreter = env.get("CONTINUUM_PY") or sys.executable
    proc = subprocess.Popen([interpreter, "-m", "continuum_mcp", "--api-only"],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        session = data / "session.json"
        for _ in range(60):
            if session.exists():
                break
            time.sleep(1)
        if not session.exists():
            print("ENGINE DID NOT START"); print((proc.stdout.read() or b"")[-2000:].decode("utf-8", "replace")); return 1
        info = json.loads(session.read_text())
        # The same body the window sends: the clip base64 inside JSON, not raw bytes.
        # A raw WAV gets "Request body is not valid JSON", which looks like a model fault
        # and is not one.
        payload = json.dumps({"audio_b64": base64.b64encode(clip.read_bytes()).decode(),
                              "language": "en"}).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{info['port']}/v1/audio/transcribe",
            data=payload,
            headers={"Authorization": f"Bearer {info['token']}",
                     "Content-Type": "application/json"})
        started = time.time()
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                body = json.loads(r.read())
        except urllib.error.HTTPError as exc:
            print(f"HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')[:600]}")
            raise
        text = body.get("text") or ""
        print(f"TRANSCRIPT ({time.time() - started:.1f}s): {text!r}")
        print(f"MODEL {body.get('model')} BACKEND {body.get('backend')} LANG {body.get('language')}")
        # Words, not punctuation. The recogniser punctuates differently once it is given an
        # initial prompt - 0.4.10 came back with "ask, not, what your country can do for you" -
        # and a check that fails on a comma is checking the decoder's style rather than whether
        # it heard the words. The words are the thing the clip is for.
        def words(value: str) -> list[str]:
            return re.findall(r"[a-z0-9']+", value.lower())

        haystack, needle = " ".join(words(text)), " ".join(words(expected))
        ok = needle in haystack
        if not ok:
            print(f"  words heard: {haystack!r}")
            print(f"  words wanted: {needle!r}")
        print("VOICE OK" if ok else f"VOICE FAIL: expected {expected!r} in the transcript")
        return 0 if ok else 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()

if __name__ == "__main__":
    sys.exit(main())
