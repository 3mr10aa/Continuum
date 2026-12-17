# Metro front end: the spec passes, the port does not exist yet

Two different claims live here and they must not be mixed up.

**The numpy spec passes the reference check.** `native/metro/mel.py` reproduces the features
`metro_asr/data/features.py` produced with torchaudio 2.11.0 on all five clips, under the
check's 1e-3 bar. Rerun it with one command:

    python3 native/metro/references/check_mel.py

**The C++ port does not exist.** Nothing in a build computes mel yet: `native/metro/main.cpp`
still prints that the mel front end is not in this build, nothing is decoded and no accuracy
is claimed, and `build-windows.yml` says the same. `check_mel.py --got <dir>` is how the port
gets checked once it exists, against the port's own output. Until that has happened, no
accuracy number and no "the front end works" claim is true of anything shipped.

## The result, as printed

| clip | frames | max_abs_diff | mean_abs_diff | p99 |
| --- | --- | --- | --- | --- |
| audio-6e3f509d | 150 | 0.000111 | 0.000032 | 0.000098 |
| audio-77c36208 | 1610 | 0.000130 | 0.000003 | 0.000010 |
| audio-08315570 | 1468 | 0.000074 | 0.000004 | 0.000011 |
| audio-874e8f97 | 1018 | 0.000077 | 0.000005 | 0.000015 |
| audio-7ee809aa | 710 | 0.000089 | 0.000007 | 0.000020 |

Stage by stage on audio-08315570, against the package's own intermediates: power 5.3e-5,
log-mel 3.6e-4, normalised 7.8e-5. The filterbank matches the package fingerprint: 257x80,
element sum 2.5582608, DC row all zeros.

The clips and the reference arrays are committed in `native/metro/references/`, so the check
does not depend on a Drive link, a sign-in, or a package that came through a chat.

## What the difference was

Not the filterbank, not the normalisation, not power-vs-magnitude. The window was applied to
the wrong 400 samples. torch takes the frame as 512 samples of the reflect-padded signal and
pads the 400-sample window to the middle of the 512, so the window covers offsets 56..456 of
the frame and the data it weights is `padded[start+56 : start+456]`. The earlier version took
`padded[start : start+400]` and laid the window over those, which analyses the audio 56
samples (3.5 ms) early. On the near-silent first frame of audio-08315570 that alone changes
the first mel bin by 41%; after normalisation over a clip it is the mean 0.09, max 1.0.

Why it was found at all: the package shipped the three intermediates, so stage 1 could be
compared with stage 1. With only the final array and a 0.001 bar there were two window
variants and no way to tell which part was wrong, which is how a fitting exercise starts.
