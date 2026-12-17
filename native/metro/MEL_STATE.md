# Metro front end: the mel check passes

Reference package: melcheck (MEL_CHECK.md, SETTINGS.md, five clips, mel_ref/*.npy) and the
metro_asr package source, which contains the class that generated the references:
`metro_asr/data/features.py`, `LogMelFeatureExtractor`.

## Result

All five clips pass at the check's 1e-3 bar (`mel_compare.py`, float32, per clip):

| clip | frames | max_abs_diff | mean_abs_diff | p99 |
| --- | --- | --- | --- | --- |
| audio-6e3f509d | 150 | 0.000111 | 0.000032 | 0.000098 |
| audio-77c36208 | 1610 | 0.000130 | 0.000003 | 0.000010 |
| audio-08315570 | 1468 | 0.000074 | 0.000004 | 0.000011 |
| audio-874e8f97 | 1018 | 0.000077 | 0.000005 | 0.000015 |
| audio-7ee809aa | 710 | 0.000089 | 0.000007 | 0.000020 |

Stage-by-stage on audio-08315570, against the package's own intermediates: power 5.3e-5,
log-mel 3.6e-4, normalised 7.8e-5. The bank matches the fingerprint: 257x80, element sum
2.5582608, DC row all zeros.

## What the difference was

Not the filterbank, not the normalisation, not power-vs-magnitude. The window was applied to
the wrong 400 samples. torch takes the frame as 512 samples from the reflect-padded signal and
pads the 400-sample window to 512 in the middle, so the window covers offsets 56..456 of the
frame and the data it weights is `padded[start+56 : start+456]`. The earlier version took
`padded[start : start+400]` and put the window over those, which shifts the analysed data 56
samples (3.5 ms) early. On frame 0 of audio-08315570, which is near-silence, that alone changes
the first mel bin by 41%; across a clip it shows up as mean 0.09 and max 1.0 after normalisation.

`native/metro/mel.py` is the passing implementation, numpy only, and is the spec the C++ port
follows. Rebuild the references with `mel_compare.py` from the package to re-verify.
