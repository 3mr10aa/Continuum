Continuum

Double-click Continuum.bat.

It starts the local platform, waits until it answers, then opens the app.
If something goes wrong it says why in that window and waits for a key instead of closing.

Voice: the speech model is a one-time 574 MB download. The launcher asks first (Y/N,
default N after ten seconds). Say no and the app still opens; Transcribe stays off until
models\ggml-large-v3-turbo-q5_0.bin is there. To fetch it without the question, run the
launcher from a console with CONTINUUM_MODEL_DOWNLOAD=1. To never ask, set CONTINUUM_NO_MODEL=1.

Everything Continuum writes stays inside this folder: data\ (session, keys, logs),
workspace\ (the files it makes for you), models\.

shell\ holds the app. It is an MSVC build, so it needs the Microsoft Visual C++
2015-2022 x64 runtime (MSVCP140.dll and VCRUNTIME140.dll). Windows usually has it; the
installer installs it if not. Nothing else has to sit beside the exe.

The exe is unsigned, so Windows SmartScreen may show "Windows protected
your PC" the first time. Choose "More info", then "Run anyway".
