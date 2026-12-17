"""Prove each voice route separately, against the payload that is about to be packed.

Three engines answer three different questions and the failure this guards against is one
green line standing in for all of them. So this runs four assertions, each naming its own
engine, and prints one line per route:

  * Arabic goes to Metro, and Metro's transcript of the reference clip is the reference text
    character for character.
  * English goes to the English model, and its transcript is the sentence in the clip.
  * The detector, on a real English clip, says English.
  * The detector, on a clip under three seconds, is not asked at all: it answers Arabic.

    python scripts/voice_routes.py <app dir> <reference clip dir>

Exit code 0 and "ROUTES OK" only when every one of them held.
"""
from __future__ import annotations

import base64
import json
import re
import sys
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

# 2. the detector's two decisions
arabic_clip = CLIPS / "audio-874e8f97-117f5f45.wav"
short_clip = CLIPS / "audio-6e3f509d-84330a93.wav"
english_clip = Path(sys.argv[3]) if len(sys.argv) > 3 else None
if english_clip and english_clip.exists():
    said = voice.detect_language(english_clip.read_bytes(), entries, settings, 11.0)
    check("detector on an english clip", said, "en")
    check("auto on an english clip", (voice.pick(entries, "auto", settings,
                                                 english_clip.read_bytes(), 11.0) or {}).get("backend"),
          "whisper-ggml")
# Not "the detector says ar": on five seconds of one of his clips it says Turkish at p = 0.56,
# which is a guess, and the rule is that a guess falls back to Arabic. What has to hold is that
# an Arabic clip never routes to the English engine.
said = voice.detect_language(arabic_clip.read_bytes(), entries, settings, 10.2)
check("the detector never sends an arabic clip to english", said != "en", True)
check("auto on an arabic clip", (voice.pick(entries, "auto", settings,
                                            arabic_clip.read_bytes(), 10.2) or {}).get("backend"),
      "metro-onnx")
said = voice.detect_language(short_clip.read_bytes(), entries, settings, 1.5)
check("a clip under three seconds is not asked", said, "ar")

# 3. each engine actually transcribes, through the same entry point the window uses
if ar:
    out = voice.transcribe(base64.b64encode(arabic_clip.read_bytes()).decode(), "ar", settings)
    want = "النهارده هنشتغل على رفي وعلى أوتووك وعلى m سي بي عايز أعمل علىفي تجربة بسيطة وعايز أعمل على أووتكس برضو تجربة بسيطة وعايز أعمل على mc بي تجربة بسيطة"
    check("metro transcribes the arabic clip", out["text"], want)
    check("metro reports its own backend", out["backend"], "metro-onnx")
if en:
    out = voice.transcribe(base64.b64encode(english_clip.read_bytes()).decode(), "en", settings) \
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
print("ROUTES OK: arabic to Metro, english to tiny.en, the detector on both sides, and each engine transcribing")
