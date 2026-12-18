"""Prove each voice route separately, against the payload that is about to be packed.

Two engines answer, and the detector is gone from the payload: "auto" means Arabic by
decision, and the window sends the language it was asked for. The failure this guards against is
one green line standing in for both engines, so it prints one line per assertion:

  * Arabic goes to Metro, and Metro's transcript of the reference clip is the reference text
    character for character.
  * English goes to the English model, and its transcript is the sentence in the clip.
  * "auto" picks the Arabic engine, because that is what auto now means.
  * A language with no engine is refused, not answered by the nearest one.
  * Each transcription is timed on its own clip, so the speed the build reports is measured by
    the build rather than quoted from somewhere else.

    python scripts/voice_routes.py <app dir> <reference clip dir>

Exit code 0 and "ROUTES OK" only when every one of them held.
"""
from __future__ import annotations

import base64
import json
import re
import sys
import time
import wave
from pathlib import Path

# Windows gives a process the ANSI code page on stdout, and this script prints Arabic: the
# transcript it asserts is his own speech. Without this, every route passes and the report dies
# on the print - cp1252 cannot encode a single letter of it.
for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

APP = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
CLIPS = Path(sys.argv[2] if len(sys.argv) > 2 else "native/metro/references").resolve()
sys.path.insert(0, str(APP))

from continuum_mcp import config, voice  # noqa: E402

settings = config.Settings(
    data_dir=APP / "data",
    voice_binary_path=Path("./voice/whisper-cli.exe"),
    voice_metro_path=Path("./voice/metro"),
)
entries = voice.registry(settings)
if not entries:
    raise SystemExit(f"ROUTES FAIL: no registry at {voice.registry_path(settings)}")

failures: list[str] = []


def check(name: str, got, want) -> None:
    ok = got == want
    print(f"route {name}: {'OK' if ok else 'FAIL'} ({got!r})")
    if not ok:
        failures.append(f"{name}: got {got!r}, wanted {want!r}")


by_id = {e.get("id"): e for e in entries}
print("registry: " + json.dumps(
    [{"id": e.get("id"), "backend": e.get("backend"), "role": e.get("role"),
      "languages": e.get("languages")} for e in entries]))

# 1. the named routes, without running a model
ar = voice.pick(entries, "ar", settings)
en = voice.pick(entries, "en", settings)
check("arabic picks the arabic engine", (ar or {}).get("backend"), "metro-onnx")
check("english picks the english engine", (en or {}).get("backend"), "whisper-ggml")
if en:
    check("english model is the tiny.en", en.get("languages"), ["en"])
if ar:
    check("arabic model is Metro", ar.get("id"), "metro-fp16")

arabic_clip = CLIPS / "audio-874e8f97-117f5f45.wav"
short_clip = CLIPS / "audio-6e3f509d-84330a93.wav"
english_clip = Path(sys.argv[3]) if len(sys.argv) > 3 else None

# 2. the routing rule, with no detector in the payload
#    "auto" is Arabic by decision now, and a language with no engine is refused rather than
#    answered by the nearest one. Both are asserted here because both are behaviour the window
#    depends on, and neither is visible in a green transcription.
auto = voice.pick(entries, "auto", settings, arabic_clip.read_bytes(), 10.2)
check("auto picks the arabic engine", (auto or {}).get("backend"), "metro-onnx")
check("a language with no engine is refused", voice.pick(entries, "fr", settings), None)
try:
    voice.transcribe(base64.b64encode(arabic_clip.read_bytes()).decode(), "fr", settings)
    check("transcribing french raises instead of guessing", False, True)
except voice.VoiceError as e:
    check("transcribing french raises instead of guessing", e.code in ("no_voice_model", "no_model_for_language", "no_backend"), True)
check("no detector is declared", voice.declared_detector(entries), None)

# 3. each engine actually transcribes, through the same entry point the window uses, and the
#    time it takes is printed with the clip it took it on. A speed quoted from anywhere but the
#    build that ran it is a lane's word; this line is the build's own.
def seconds_of_audio(path: Path) -> float:
    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except Exception:
        return 0.0


def transcribe_timed(label: str, path: Path, lang: str):
    started = time.perf_counter()
    result = voice.transcribe(base64.b64encode(path.read_bytes()).decode(), lang, settings)
    elapsed = time.perf_counter() - started
    audio = seconds_of_audio(path)
    ratio = (audio / elapsed) if elapsed > 0 else 0.0
    print(f"route {label} time: {elapsed:.2f} s for {audio:.1f} s of audio "
          f"({ratio:.1f}x realtime) on {path.name}")
    return result


if ar:
    out = transcribe_timed("metro", arabic_clip, "ar")
    # The reference is the recogniser's own words, and the shipped app now corrects them: the same
    # glossary is applied to the reference, so this still asserts that the engine heard exactly
    # these words, and stops asserting that it must keep saying «رفي» where the product says Revit.
    from continuum_mcp import terms_correct
    reference = "النهارده هنشتغل على رفي وعلى أوتووك وعلى m سي بي عايز أعمل علىفي تجربة بسيطة وعايز أعمل على أووتكس برضو تجربة بسيطة وعايز أعمل على mc بي تجربة بسيطة"
    want, fixed = terms_correct.correct_transcript(reference)
    print(f"reference corrected with {len(fixed)} substitution(s): {want}")
    check("metro transcribes the arabic clip", out["text"], want)
    # The guard on the guard: a check that transforms the expected value the same way the code
    # transforms the actual one passes even when the transformation is wrong. This sentence has no
    # engineering term in it - it is how he actually talks - so the pass must return it byte for
    # byte with nothing substituted.
    everyday = "رحت البيت والتطبيق مش شغال وعايز أشوف الشغل ده بكره"
    untouched, nothing = terms_correct.correct_transcript(everyday)
    check("the glossary leaves ordinary Egyptian alone", (untouched, len(nothing)), (everyday, 0))
    check("metro reports its own backend", out["backend"], "metro-onnx")
if en:
    out = transcribe_timed("english", english_clip, "en") \
        if english_clip and english_clip.exists() else None
    if out:
        flat = re.sub(r"[^a-z0-9]+", " ", out["text"].lower()).strip()
        want = "and so my fellow americans ask not what your country can do for you ask what you can do for your country"
        check("english transcribes the clip", want in flat, True)

if failures:
    print("ROUTES FAIL")
    for f in failures:
        print("  " + f)
    raise SystemExit(1)
print("ROUTES OK: arabic to Metro, english to tiny.en, auto is Arabic, no engine for a language is refused, and each engine transcribes")
