# Metro front end: state of the mel check

Reference package: melcheck (MEL_CHECK.md, SETTINGS.md, five clips, mel_ref/*.npy).

## What matches

Frame counts, exactly, on all five clips: 150, 1610, 1468, 710, 1018.
MEL_CHECK.md sets the gate at "if your frame counts differ by more than 1, the
front end is wrong (window, hop or padding)". They do not differ at all, so the
framing is right: 16 kHz, win 400, hop 160, n_fft 512, center=true with 256
samples of reflect padding, frames = 1 + samples // 160. Nothing downstream of
the STFT is off by a frame.

## What does not match

The feature values. Max absolute difference 0.76 to 1.28 per clip, mean 0.07 to
0.09, p99 about 0.40, against the 0.001 bar. Both sides are normalised (mean 0,
std 1.0) and the values are the same shape and scale, so this is not a units or
normalisation error. It is a difference inside the spectrogram.

Ruled out: the window. Periodic Hann and symmetric Hann, each centred in the 512
frame, and left-aligned, all leave the same order of difference.

## What this blocks

No accuracy number, and no whisper removal, until the five clips pass at 1e-3.
The reference generator (mel_reference.py) imports `MetroASREngine` and calls
`eng.feature_extractor(x)`; the class is not in the archive, so the mel bank and
input scaling it builds cannot be read from the package. The next pass needs
that source rather than a fitted constant.

Independent of this and already green: the CTC decoder self-test in
native/metro and the pinned onnxruntime fetch in the Windows build.
