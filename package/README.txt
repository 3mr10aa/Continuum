Continuum

Double-click Continuum.bat.

It starts the local platform, waits until it answers, then opens the app.
If something goes wrong it says why in that window and waits for a key instead of closing.

Voice: the speech model is a one-time 874 MB download. The launcher asks first (Y/N,
default N after ten seconds). Say no and the app still opens; Transcribe stays off until
models\ggml-large-v3-turbo-q8_0.bin is there. To fetch it without the question, run the
launcher from a console with CONTINUUM_MODEL_DOWNLOAD=1. To never ask, set CONTINUUM_NO_MODEL=1.

Everything Continuum writes stays inside this folder: data\ (session, keys, logs),
workspace\ (the files it makes for you), models\.

shell\ holds the app plus two DLLs it needs (libstdc++-6.dll and libgcc_s_seh-1.dll).
They are the MinGW C++ runtime; Windows does not ship it, so it travels with the app.
Do not move the exe out of shell\ on its own: it will not start without them.

The exe is an unsigned MinGW build, so Windows SmartScreen may show "Windows protected
your PC" the first time. Choose "More info", then "Run anyway".
